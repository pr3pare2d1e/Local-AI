"""Keep upstream callables and permission checks. Describe only supported arguments."""
import base64
from contextvars import ContextVar
from functools import wraps
from io import BytesIO
import json
from pathlib import Path
import re

# On the SSE-only reference VM the original six schemas took 439 seconds to
# prefill. Native memory recall already runs in the context of the active folder.
TOOLS = {
    "get_current_timestamp": ("Return the current Unix time.", ()),
    "update_memory": ("Save one new user preference as a concise fact.", ("operations",)),
    "search_web": ("Search the public web. Keep private details out of the query.", ("query",)),
    "fetch_url": ("Read a public web page.", ("url",)),
    "generate_image": ("Create one image from a detailed prompt.", ("prompt",)),
}

# Read the current user's prompt before retrieval or tool results are inserted.
# Only a direct owner request should give the model an opportunity to save
# something. The built-in memory management screens remain available.
SAVE_REQUEST = re.compile(
    r"^\s*(?:(?:could|can|would|will)\s+you\s+)?(?:please\s+)?"
    r"(?:remember\s+(?!when\b|what\b|which\b|how\b|who\b|where\b|why\b|if\b|that\s+time\b)|"
    r"(?:save|add|store)\s+(?:(?:this|that|the following)\s+)?(?:in|to|as)\s+(?:(?:my|a|your)\s+)?memory\b)",
    re.IGNORECASE,
)
TIME_REQUEST = re.compile(r"\b(?:date|(?<!that )time|timestamp|today|tomorrow|yesterday|weekday|get_current_timestamp)\b",
                          re.IGNORECASE)
SEARCH_REQUEST = re.compile(
    r"^\s*(?:(?:could|can|would|will)\s+you\s+)?(?:please\s+)?"
    r"(?:use\s+(?:search_web|(?:the\s+)?web search)|search_web|"
    r"search\s+(?:(?:the\s+)?(?:web|internet)|online|for)|look up)\b", re.I
)
READ_REQUEST = re.compile(
    r"(?:[.!?\n,]\s*|\band\s+)(?:then\s+)?(?:please\s+)?"
    r"(?:read|open|fetch|visit|use fetch_url)\b", re.I
)

# A small model can mistake an automatically appended preference for the
# answer to a question about the transcript. Limit this to explicit requests.
CHAT_ONLY = re.compile(
    r"\b(?:(?:only|just)\s+(?:(?:from|in|using|on)\s+)?(?:this|the current)\s+"
    r"(?:conversation|chat|thread)|(?:this|the current)\s+(?:conversation|chat|thread)\s+only)\b", re.I
)
MESSAGE_LOOKUP = re.compile(
    r"\b(?:transcripts?|(?:referenced|attached|selected|quoted)\s+(?:chats?|conversations?|threads?))\b|"
    r"\b(?:my|your|our|the)\s+(?:very\s+)?(?:first|last|earlier|previous|original|prior|initial)\s+"
    r"(?:messages?|prompts?|questions?|replies|reply|answers?)\b|"
    r"\b(?:earlier|above|previously|said|wrote|asked|mentioned|discussed|agreed|decided|"
    r"did\s+(?:we|i|you)\s+(?:say|write|ask|mention|discuss|agree|decide))\b"
    r".{0,90}\b(?:this|the current)\s+(?:conversation|chat|thread)\b", re.I | re.S
)


def conversation_lookup(prompt):
    if not isinstance(prompt, str) or direct_save(prompt):
        return False
    if CHAT_ONLY.search(prompt):
        return True
    if re.search(r"\b(?:memor(?:y|ies)|preferences?|profile|saved|remember)\b", prompt, re.I):
        return False
    return bool(MESSAGE_LOOKUP.search(prompt))


def without_recall(messages):
    """Omit hidden recall call/result pairs from this inference request only."""
    def recalled(call):
        return (call.get("function") or {}).get("name") == "recall_memories"

    ids = {c["id"] for m in messages if m.get("role") == "assistant"
           for c in m.get("tool_calls") or [] if c.get("id") and recalled(c)}
    result = []
    for message in messages:
        if message.get("role") == "tool" and message.get("tool_call_id") in ids:
            continue
        if message.get("role") == "assistant" and message.get("tool_calls"):
            calls = [c for c in message["tool_calls"] if not recalled(c)]
            if len(calls) != len(message["tool_calls"]):
                message = dict(message)
                if calls:
                    message["tool_calls"] = calls
                elif message.get("content"):
                    message.pop("tool_calls")
                else:
                    continue
        result.append(message)
    return result


def web_search(fn, state):
    """Maintain one turn's search outcome without exposing transport errors."""
    @wraps(fn, updated=())
    async def guarded(query, **_ignored):
        state["found"] = False
        try:
            result = await fn(query=query)
            rows = json.loads(result)
        except (ValueError, TypeError, OSError):
            rows = None
        if not isinstance(rows, list):
            return '{"error":"Web search is unavailable. Check SearXNG and its search engines, then retry."}'
        state["found"] = bool(rows)
        return result
    return guarded


def request_tool(payload, name):
    """Select only a native function present in the approved, non-deferred list."""
    if any(t.get("function", {}).get("name") == name for t in payload.get("tools", [])):
        payload["tool_choice"] = {"type": "function", "function": {"name": name}}


def first_tool(payload, tools):
    if payload.get("tool_choice") not in (None, "auto"):
        return
    if tools.get("update_memory", {}).get("localai_save"):
        request_tool(payload, "update_memory")
    elif tools.get("search_web", {}).get("localai_search", {}).get("explicit"):
        request_tool(payload, "search_web")
    elif tools.get("get_current_timestamp", {}).get("localai_clock"):
        request_tool(payload, "get_current_timestamp")


def next_round(payload, tools, calls):
    """End expensive one-shot work and never retry a failed or empty search."""
    names = {call.get("name") for call in calls}
    if names & {"generate_image", "update_memory"}:
        return True
    if "get_current_timestamp" in names and tools.get("get_current_timestamp", {}).get("localai_clock"):
        return True
    state = tools.get("search_web", {}).get("localai_search")
    if not state:
        return False
    if state["explicit"]:
        # A new request is reconstructed from the first payload each round.
        # Never carry a forced first search into a subsequent round.
        payload.pop("tool_choice", None)
    if "search_web" in names:
        if not state.get("found"):
            return True
        if state["read"] and "fetch_url" not in names and "fetch_url" in tools:
            request_tool(payload, "fetch_url")
    return "fetch_url" in names and state["read"]


def additions_only(fn):
    used = False

    @wraps(fn, updated=())
    async def guarded(content=None, **_ignored):
        nonlocal used
        if used or not isinstance(content, str) or not content.strip() or len(content) > 2000:
            return '{"error":"Only one new memory can be added per request."}'
        used = True
        return await fn(operations=[{"action": "add", "content": content.strip(), "type": "user"}])
    return guarded


def direct_save(text):
    return bool(text and SAVE_REQUEST.search(text) and not text.rstrip().endswith("?"))


def current_images(messages):
    # Open WebUI has already resolved uploads with the owner's permissions.
    # Never allow the model to invent a URL, filesystem path or older file ID.
    latest = next((m for m in reversed(messages) if m.get("role") == "user"), {})
    parts = latest.get("content")
    if not isinstance(parts, list):
        return []
    urls = []
    for item in parts:
        if isinstance(item, dict) and item.get("type") in ("image_url", "input_image"):
            value = item.get("image_url")
            urls.append(value.get("url") if isinstance(value, dict) else value)
    return urls


_colors = ContextVar("localai_fill", default=None)
_edit_link = ContextVar("localai_edit_link", default=None)


def image_metadata(metadata):
    link = _edit_link.get()
    return {**(metadata or {}), "localai_edit": link} if link else metadata


_fill_request = re.compile(
    r"(?:^|[.!?\n])\s*(?:please\s+)?(?:make|turn|change|recolou?r|paint)\s+"
    r"(?P<object>[\w' -]{1,75}?)\s+(?P<color>#[a-f0-9]{6}|[a-z]+)\s*(?=[.?!\n]|$)", re.I
)


def flat_fill(counts, corners, area):
    """Recognize an opaque, solid subject on a single uniform background."""
    if not counts or len(counts) < 2 or len(set(corners)) != 1:
        return None
    top = sorted(counts, reverse=True)[:2]
    if any(len(rgb) == 4 and rgb[3] != 255 for _, rgb in counts):
        return None
    if top[1][0] < area * 0.05 or sum(n for n, _ in top) < area * 0.94:
        return None
    background = corners[0]
    if background not in (top[0][1], top[1][1]):
        return None
    return next(rgb[:3] for _, rgb in top if rgb != background)


def requested_fill(text, data):
    # Never accept graph parameters from a tool call. Restrict this guide to
    # unambiguous, explicit requests for a solid foreground color.
    matches = list(_fill_request.finditer(text))
    if len(matches) != 1 or re.search(r"\b(?:background|backdrop|not|don't|without)\b",
                                      matches[0]["object"], re.I):
        return None
    if len(data) > 8 * 1024**2:
        return None
    from PIL import Image, ImageColor
    try:
        target = ImageColor.getrgb(matches[0]["color"])
        if len(target) != 3:
            return None
        raw = base64.b64decode(data.split(",", 1)[1], validate=True)
        with Image.open(BytesIO(raw), formats=("PNG", "JPEG", "WEBP")) as im:
            width, height = im.size
            if (im.mode not in ("RGB", "RGBA") or width * height > 4_000_000
                    or getattr(im, "is_animated", False)):
                return None
            corners = [im.getpixel((x, y)) for x in (0, width - 1) for y in (0, height - 1)]
            source = flat_fill(im.getcolors(4096), corners, width * height)
            if not source or target == source or target == corners[0][:3]:
                return None
            return tuple(int.from_bytes(bytes(rgb), "big") for rgb in (source, target))
    except (ValueError, OSError, IndexError, Image.DecompressionBombError):
        return None


def guide_edit(workflow, folder=Path("/opt/localai/workflows")):
    """Apply a color mask in ComfyUI before encoding. Keep the original file intact."""
    colors = _colors.get()
    darken = (_edit_link.get() or {}).get("guide") == "darken" and colors is None
    if not darken and colors is None:
        return
    nodes = json.loads((folder / ("darken.json" if darken else "recolor.json")).read_text("utf-8"))
    encoder = workflow["5"]
    if (encoder["class_type"] != "VAEEncode" or encoder["inputs"]["pixels"] != ["11", 0]
            or workflow["11"]["class_type"] != "ImageScale" or nodes.keys() & workflow.keys()):
        raise RuntimeError("Review the editing graph before adding the color mask")
    if darken:
        # A warm coat has R > G > B. Suppress isolated pixels, feather the
        # boundary, and retain shading before a gentler diffusion pass.
        for key in ("width", "height"):
            nodes["32"]["inputs"][key] = workflow["11"]["inputs"][key]
        workflow.update(nodes)
        encoder["inputs"]["pixels"] = ["34", 0]
        workflow["3"]["inputs"]["denoise"] = 0.5
        return
    nodes["12"]["inputs"]["color"], nodes["13"]["inputs"]["color"] = colors
    for key in ("width", "height"):
        nodes["13"]["inputs"][key] = workflow["11"]["inputs"][key]
    workflow.update(nodes)
    encoder["inputs"]["pixels"] = ["14", 0]


def local_image(fn, images, text, edit=None):
    # One wrapper per turn. Grab the slot before awaiting the upstream
    # function, including when a model sends two calls in the same batch.
    used = False

    @wraps(fn, updated=())
    async def guarded(prompt, **_ignored):
        nonlocal used
        if used:
            return '{"error":"Only one image can be created in this reply."}'
        used = True
        if edit:
            return await edit.run(fn, image_job)
        if images and (len(images) != 1 or not isinstance(images[0], str)
                       or not images[0].startswith("data:image/") or ";base64," not in images[0][:100]):
            return '{"error":"Attach one local image to edit."}'
        result = await image_job(fn, prompt, images, text)
        try:
            payload = json.loads(result)
        except (ValueError, TypeError):
            return result
        if (isinstance(payload, dict) and payload.get("status") == "success"
                and payload.get("images") and "message" in payload):
            payload["message"] = "The image is displayed. Provide the requested text or a short caption."
            return json.dumps(payload, ensure_ascii=False)
        return result
    return guarded


async def image_job(fn, prompt, images, text, link=None):
    token = _colors.set(requested_fill(text, images[0]) if images else None)
    parent = _edit_link.set(link)
    try:
        return await fn(prompt=prompt, size="512x512", image_urls=images or None)
    finally:
        _edit_link.reset(parent)
        _colors.reset(token)


def for_turn(tools, prompt, messages=(), edit=None):
    """Restrict request-scoped tools without modifying the cached descriptions."""
    text = prompt if isinstance(prompt, str) else ""
    result = dict(tools)
    if "search_web" in result:
        item = result["search_web"]
        explicit = bool(SEARCH_REQUEST.search(text))
        state = {"explicit": explicit, "read": explicit and bool(READ_REQUEST.search(text))}
        result["search_web"] = {**item, "localai_search": state,
                                "callable": web_search(item["callable"], state)}
    if not TIME_REQUEST.search(text):
        result.pop("get_current_timestamp", None)
    elif "get_current_timestamp" in result and re.match(
            r"^\s*(?:please\s+)?(?:call|use)\s+get_current_timestamp\b", text, re.I):
        result["get_current_timestamp"] = {**result["get_current_timestamp"], "localai_clock": True}
    if not direct_save(text):
        result.pop("update_memory", None)
    elif "update_memory" in result:
        item = result["update_memory"]
        # The model can supply only the new fact. Upstream still determines
        # owner, active folder and access. There is no ID or action parameter.
        spec = {**item["spec"], "parameters": {"type": "object", "properties": {
            "content": {"type": "string"}}, "required": ["content"]}}
        result["update_memory"] = {**item, "spec": spec, "localai_save": True,
                                   "callable": additions_only(item["callable"])}
    # The composer can retain Image from the preceding generation. A question
    # about it or a rewrite of its caption must not launch another job.
    if not edit and re.match(
            r"^\s*(?:(?:what|which|why|where|when|who|how|describe|explain|is|does|did)\b|"
            r"(?:(?:can|could|would) you )?(?:please )?(?:don't|do not|never)\s+(?:edit|generate|draw)|"
            r"(?:(?:can|could|would) you )?(?:please )?(?:rewrite|shorten|edit|change|make|improve|update)\s+"
            r"(?:(?:the|his|her|this|its|that|my|your|previous|last|image)\s+){0,3}"
            r"(?:caption|description|pitch|copy|story|text|answer|reply|response|prompt|name)\b)", text, re.I):
        result.pop("generate_image", None)
    if "generate_image" in result:
        item = result["generate_image"]
        images = current_images(messages)
        spec = dict(item["spec"])
        if images or edit:
            spec["description"] = "Edit the current image. Describe the desired result in prompt."
        result["generate_image"] = {**item, "spec": spec, "callable": local_image(item["callable"], images, text, edit)}
    return result


def compact_tools(tools):
    """Only narrow the tools Open WebUI already authorized for this request."""
    enabled = {}
    for name, (description, keys) in TOOLS.items():
        if name not in tools:
            continue
        entry = tools[name]
        spec = entry["spec"]
        parameters = spec["parameters"]
        properties = parameters.get("properties", {})
        allowed = {key: {k: v for k, v in properties[key].items() if k not in ("description", "title")}
                   for key in keys if key in properties}
        if not set(parameters.get("required", ())).issubset(allowed):
            raise ValueError(f"Review the required parameters of {name} after an upstream change")
        enabled[name] = {
            **entry,
            "spec": {**spec, "description": description, "parameters": {**parameters, "properties": allowed}},
        }
    return enabled
