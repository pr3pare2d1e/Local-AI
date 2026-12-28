"""One saved chat turn. Never use a global last image or a model-supplied locator."""
from dataclasses import dataclass
import json
import logging
import re

log = logging.getLogger(__name__)
IMAGE = "generate_image"
MISSING = ("I couldn't load that saved image. Choose another picture in this chat "
           "or attach a local image and try again.")
ASK = "Which picture should I edit? Say, for example, “Edit the first image” or “Edit the latest image”."
DISABLED = "Image editing is unavailable for this chat. Check image permissions and the selected model."
FAILED = "I couldn't edit the image. Check ComfyUI in Operations before trying again."
UNKNOWN = "I couldn't confirm the image was saved. Check the chat and ComfyUI before retrying."
UUID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
RASTER = {"image/png", "image/jpeg", "image/webp"}
PICTURE = r"(?:image|photo|picture|illustration|drawing|painting|portrait|graphic|artwork|pic)"
ORDER = {"first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5}
# Restrict automatic jobs to direct instructions in the last saved user message.
COMMAND = re.compile(
    r"^(?:(?:can|could|would|will)\s+you\s+|please\s+|i(?:'d like| want) you to\s+)*"
    r"(?P<verb>edit|modify|adjust|recolou?r|repaint|paint|change|make|turn|transform|"
    r"add|remove|replace|swap|put|give|move|crop|resize|brighten|darken|flip|rotate|"
    r"erase|update|redo|fix|dress|apply|use)\s+(?P<object>.+)", re.I | re.S)
WRITING = re.compile(
    r"\b(?:caption|description|copy|pitch|bio|blurb|ad|advert|slogan|story|poem|paragraph|"
    r"tagline|write-up|sentence|headline|title|name|summary|text|flyer|advertisement)\b", re.I)
VISUAL = re.compile(
    r"\b(?:background|foreground|sky|colour|color|fur|coat|eyes?|hair|ears?|tail|bow\s*tie|collar|"
    r"hat|scarf|sunglasses|shirt|dress|smile|beard|wings?|crown|lighting|contrast|style|cartoon|"
    r"photorealistic|watercolou?r|happier|sadder|fluffier|smiling|sharper|blurred|blurry|"
    r"brighter|darker|lighter|smaller|larger|bigger|taller|transparent|monochrome|"
    r"black|white|red|green|blue|yellow|orange|pink|purple|brown|gr[ae]y|gold(?:en)?|"
    r"silver|teal|turquoise|violet|beige|rainbow)\b|#[a-f0-9]{6}\b", re.I)
TEXT_OBJECT = re.compile(
    r"\b(?:description|caption|bio|blurb|pitch|ad|answer|response|reply|code|file|"
    r"prompt|story|poem|paragraph|wording|title|text|name|email|message|sentence|list|"
    r"document|article|script|summary|instructions?|memory|settings?|plan)\b", re.I)
COLOUR = (r"(?:black|white|red|green|blue|yellow|orange|pink|purple|brown|gr[ae]y|"
          r"gold(?:en)?|silver|teal|turquoise|violet|beige|tan|cream)")
ANIMAL = r"(?:dog|puppy|retriever|labrador|cat|kitten|rabbit|bunny|horse|pony|fox|bear|wolf)"


def coat_colour(change, context):
    # The saved prompt describes the *old* version. Retain the animal, pose and
    # scenery but replace conflicting colour words for a direct coat change.
    target = re.search(r"\b(" + ANIMAL + r"|coat|fur|him|her|it)\b(?:\s+(?:to|a|solid|bright|dark|jet|pure))*\s+("
                       + COLOUR + r")\b", change, re.I)
    if not target or re.search(r"\b(?:not|don't|without|except|keep|leave|give|put|add)\b",
                               change[:target.start()], re.I):
        return None
    if re.search(r"\b" + ANIMAL + r"\b", change + " " + context, re.I):
        return target[2].lower()
    return None


def visual_prompt(change, context):
    """Describe the requested result, avoiding two competing colours for the same subject."""
    colour = coat_colour(change, context)
    if colour:
        subject = re.search(r"\b" + ANIMAL + r"\b", change + " " + context, re.I)[0].lower()
        scene = re.sub(r"\b" + COLOUR + r"(?=\s+(?:" + ANIMAL + r"|fur|coat)\b)", colour, context, flags=re.I)
        return f"({colour} {subject}:1.35), (solid {colour} fur:1.45), " + scene[:340]
    return (change + (", same scene: " + context[:340] if context else ""))[:1200]


def intent(text, has_source):
    """Return the visual instruction and any separate writing request."""
    if not isinstance(text, str) or not text.strip():
        return None
    command = re.sub(r"^(?:please )?use generate_image (?:once )?to ", "", text.strip(), flags=re.I)
    prefix = re.match(r"^(?:in|on) (?:the |this |that )?(?:(original|previous|latest) )?"
                      + PICTURE + r"[,: ]+", command, re.I)
    if prefix and COMMAND.match(command[prefix.end():]):
        command = "edit the " + (prefix[1] or "latest") + " image and " + command[prefix.end():]
    command = re.sub(r"^you did(?:n't| not) edit (?:the |that )?image[.,! ]+", "", command, flags=re.I)
    match = COMMAND.match(command)
    if not match:
        return None
    verb = match["verb"].lower()
    obj = match["object"]
    if re.match(r"(?:not|no|never)\b", obj, re.I) or re.search(
            r"\b(?:do not|don't|without)\s+(?:edit|chang|generat|modif)\w*", obj, re.I):
        return None
    if re.match(r"(?:me |us )?(?:(?:a |an )?(?:new|different|fresh)|another)\b", obj, re.I) and verb in ("give", "make"):
        return None
    # A text request after a visual request belongs to the final answer only.
    copy = ""
    for sep in re.finditer(r"\s+(?:and|then|also|plus)\s+|[.!?,;\n]+\s*", obj, re.I):
        tail = obj[sep.end():]
        if WRITING.search(tail) and re.match(
                r"(?:(?:then|also|below|please|and|underneath)\s+)*(?:give|writ|provid|includ|add|"
                r"creat|tell|caption|describ|a |an |put|name|say|draft|suggest|generat)", tail, re.I):
            obj, copy = obj[:sep.start()], tail
            break
    if WRITING.search(obj) and not re.search(r"\b(?:onto|on|inside|in) (?:the |this )?" + PICTURE + r"\b", obj, re.I):
        return None
    if TEXT_OBJECT.search(obj.split(".")[0]) and not re.search(r"\b(?:on|inside) the " + PICTURE, obj, re.I):
        return None
    if re.match(r"(?:me |us )?(?:a |an )?" + PICTURE + r"\b", obj, re.I) and verb in ("make", "give"):
        return None
    explicit = re.search(r"\b" + PICTURE + r"\b", obj, re.I)
    reference = re.search(r"\b(?:original|previous|earlier|first|second|third|latest|last)\b", obj, re.I)
    if verb == "use" and not (reference and re.search(r"\b(?:add|remove|edit|change|make|give|put|replace)\b", obj, re.I)):
        return None
    if not explicit and not has_source and not (reference and verb == "edit"):
        return None
    if not explicit and verb in ("give", "make") and re.match(r"(?:me |us )?(?:a|an)\s", obj, re.I):
        return None
    if not (explicit or VISUAL.search(obj) or (has_source and (
            verb in ("edit", "recolor", "recolour", "crop", "rotate", "flip", "brighten", "darken")
            or verb in ("change", "replace", "swap", "transform", "remove", "dress")
            and re.search(r"\b(?:it|him|her|them|his|its|" + ANIMAL + r")\b", obj, re.I)
            or re.search(r"\b(?:to|on|from|in|behind|next to) (?:him|her|it|the original)\b", obj, re.I)))):
        return None
    return (verb + " " + obj.strip(" .?!"), copy.strip())


def file_id(item):
    if not isinstance(item, dict):
        return None
    ident = item.get("id")
    url = item.get("url")
    # WebUI stores a fresh upload's UUID in both id and url. That value
    # never goes to a URL fetcher. The file still needs the owner's DB row.
    upload = item.get("type") == "file" and item.get("content_type") in RASTER and url == ident
    if url is not None and not upload:
        if not isinstance(url, str):
            return None
        match = re.fullmatch(r"/api/v1/files/([^/]+)/content/?", url)
        if not match or ident and ident != match[1]:
            return None
        ident = match[1]
    return ident if isinstance(ident, str) and UUID.fullmatch(ident) else None


def pictures(message):
    return [file_id(f) for f in message.get("files") or []
            if isinstance(f, dict) and (f.get("type") == "image" or f.get("content_type") in RASTER)]


def generated(message):
    """Accept only assistant attachments. Cross-check the native receipt when present."""
    refs = pictures(message)
    if not refs:
        return []
    output = [o for o in message.get("output") or [] if isinstance(o, dict)]
    calls = {o.get("call_id") for o in output if o.get("type") == "function_call" and o.get("name") == IMAGE}
    if not calls:
        return refs  # Older messages can predate structured tool history.
    ids = set()
    for result in output:
        if result.get("type") != "function_call_output" or result.get("call_id") not in calls:
            continue
        for part in result.get("output") or []:
            try:
                data = json.loads(part["text"])
                if data.get("status") == "success":
                    ids.update(file_id(img) for img in data["images"])
            except (KeyError, TypeError, ValueError, AttributeError):
                continue
    return [ref if ref in ids else None for ref in refs]


@dataclass
class Source:
    id: str
    root: str
    prompt: str


async def owned(ident, user):
    from open_webui.models.files import Files
    if not ident:
        return None
    file = await Files.get_file_by_id_and_user_id(ident, user.id)
    if not file or (file.meta or {}).get("content_type") not in RASTER:
        return None
    data = file.meta.get("data") or {}
    data = data if isinstance(data, dict) else {}
    link = data.get("localai_edit")
    link = link if isinstance(link, dict) else {}
    # Existing Comfy edits have a temporary input filename, not a stable parent.
    root = link.get("original") if link else (None if data.get("image") else ident)
    return Source(ident, root, str(data.get("prompt") or "")[:600])


def choose(text, versions, visible):
    """Positions include unavailable files. Never fall back to a different version."""
    text = text.lower()
    if not versions:
        return None, MISSING
    picks = re.findall(r"\b(first|second|third|fourth|fifth)\s+(?:one|version|" + PICTURE + r")\b|"
                       r"\b(?:version|" + PICTURE + r")\s*(?:number\s*|#)?(\d+)\b", text)
    if len(picks) > 1:
        return None, ASK
    if picks:
        word, number = picks[0]
        n = ORDER[word] if word else int(number[:8])
        return (versions[n-1], None) if 0 < n <= len(versions) and versions[n-1] else (None, MISSING)
    selected = versions[-1]
    if re.search(r"\b(?:earlier|older|original|previous|first)\b", text):
        # Match a named subject against saved prompts, never model-suggested IDs.
        tokens = set(re.findall(r"[a-z]{3,}", text)) - set(
            "the and with from him her its this that original first previous earlier older edit make "
            "change add give put image photo picture version one black white blue red green yellow".split())
        matches = [v for v in versions if v and tokens.intersection(re.findall(r"[a-z]{3,}", v.prompt.lower()))]
        if re.search(r"\boriginal\b", text):
            if not matches and any(v is None for v in versions):
                return None, MISSING
            roots = {v.root for v in matches or versions if v}
            if len(roots) != 1 or None in roots:
                return None, ASK
            root = next(iter(roots))
            return (visible[root], None) if visible.get(root) else (None, MISSING)
        if re.search(r"\bfirst\b", text):
            selected = (matches or versions)[0]
        elif len(matches) == 1:
            selected = matches[0]
        elif len(versions) == 2 and re.search(r"\b(?:older|earlier)\b", text):
            selected = versions[0]
        elif len(versions) > 1:
            return None, ASK
    return (selected, None) if selected else (None, MISSING)


def prepare(messages, user_message_id):
    if not messages or messages[-1].get("id") != user_message_id or messages[-1].get("role") != "user":
        return None
    last = messages[-1]
    uploads = pictures(last)
    history = [m for m in messages[:-1] if m.get("role") == "assistant" and pictures(m)]
    action = intent(last.get("content"), bool(uploads or history))
    if not action:
        return None
    refs = [ref for msg in history for ref in generated(msg)]
    attached = {ref for m in messages if m.get("role") == "user" for ref in pictures(m) if ref}
    return Edit(*action, uploads, refs, attached, bool(history and len(pictures(history[-1])) > 1))


@dataclass
class Edit:
    visual: str
    copy: str
    uploads: list
    refs: list
    attached: set
    multiple: bool = False
    source: Source = None
    error: str = None
    done: bool = False
    started: bool = False
    user: object = None
    chat_id: str = None
    message_id: str = None

    async def bind(self, user, metadata, allowed):
        self.user = user
        self.chat_id = metadata["chat_id"]
        self.message_id = metadata["message_id"]
        if not allowed:
            self.error = DISABLED
            return
        try:
            await self.select(user)
        except Exception as exc:
            log.warning("Image selection failed (%s)", type(exc).__name__)
            self.error = MISSING

    async def run(self, fn, job):
        from open_webui.models.chats import Chats
        from open_webui.utils.files import get_image_base64_from_file_id

        async def saved(ident):
            msg = await Chats.get_message_by_id_and_message_id(self.chat_id, self.message_id)
            return msg and ident in pictures(msg) and await owned(ident, self.user)

        return await self.execute(fn, job, get_image_base64_from_file_id, saved)

    async def execute(self, fn, job, load, saved):
        if self.started or self.error or not self.source:
            return json.dumps({"error": self.error or UNKNOWN})
        self.started = True
        self.error = MISSING
        try:
            data = await load(self.source.id, self.user)
            if not isinstance(data, str) or not re.match(r"^data:image/(png|jpeg|webp);base64,", data):
                return json.dumps({"error": self.error})
            self.error = UNKNOWN
            link = {"source": self.source.id, "original": self.source.root}
            if coat_colour(self.visual, self.source.prompt) == "black" and re.search(
                    r"\b(?:gold(?:en)?|tan|ginger|brown|orange|blond|cream)\s+(?:" + ANIMAL + r"|fur|coat)\b",
                    self.source.prompt, re.I):
                link["guide"] = "darken"
            result = await job(fn, self.prompt(), [data], self.visual, link)
            payload = json.loads(result)
            images = payload.get("images")
            if payload.get("status") == "success" and isinstance(images, list) and len(images) == 1:
                new_id = file_id(images[0])
                if new_id and new_id != self.source.id and await saved(new_id):
                    self.done, self.error = True, None
                    return result
            elif "error" in payload and not re.search(r"timed? ?out|timeout|unknown", result, re.I):
                self.error = FAILED
        except Exception as exc:
            # A transport error can contain a private prompt, path or URL.
            log.warning("Image edit unconfirmed (%s)", type(exc).__name__)
        return json.dumps({"error": self.error})

    async def select(self, user, lookup=owned):
        if self.uploads:
            if len(self.uploads) != 1:
                self.error = ASK
                return
            self.source = await lookup(self.uploads[0], user)
        elif self.refs:
            target = self.visual.lower()
            if re.search(r"\b(?:another|other|different|previous) (?:chat|conversation|thread)\b", target):
                self.error = MISSING
                return
            if self.multiple and not re.search(r"\b(?:first|second|third|fourth|fifth|original)\b|#\d", target):
                self.error = ASK
                return
            if not re.search(r"\b(?:first|second|third|fourth|fifth|earlier|older|original|previous|number)"
                             r"\b|#\d|\b(?:version|" + PICTURE + r")\s*\d", target):
                self.source = await lookup(self.refs[-1], user)
            else:
                visible = {ref: await lookup(ref, user) for ref in dict.fromkeys(self.refs) if ref}
                for item in list(visible.values()):
                    if item and item.root in self.attached:
                        visible[item.root] = await lookup(item.root, user)
                self.source, self.error = choose(target, [visible.get(ref) for ref in self.refs], visible)
        if not self.source and not self.error:
            self.error = MISSING

    def prompt(self):
        return visual_prompt(self.visual, self.source.prompt)

    def call(self, call_id):
        return {"id": call_id, "type": "function", "function": {
            "name": IMAGE, "arguments": json.dumps({"prompt": self.prompt()})}}

    async def reply(self, request, user, model, complete):
        status = "" if self.done else self.error or UNKNOWN
        if status == ASK or not self.copy:
            return status or "The edited image is saved above."
        # Keep image status outside the model. A failed tool or a previous answer
        # must never supply an invented URL or a statement that the job succeeded.
        context = self.prompt() if self.source else ""
        payload = {"model": model, "stream": False, "temperature": 0, "max_tokens": 180, "messages": [
            {"role": "system", "content": "Write only the requested copy. No introduction, links, "
             "image instructions or statements about an edit. Use one or two short sentences unless asked otherwise."},
            {"role": "user", "content": f"Subject: {context[:320]}\nIntended change: {self.visual}\nWriting request: {self.copy}"}
        ]}
        try:
            result = await complete(request, payload, user, bypass_system_prompt=True)
            draft = result["choices"][0]["message"]["content"].strip()
            # The local model often wraps valid copy in "Here is a caption: ...".
            # Strip just that introduction, then apply the normal claim and URL checks.
            draft = re.sub(r"^(?:\*\*)?here(?: (?:is|are)|['’]s) [^:\n]{1,140}:(?!//)\s*(?:\*\*)?\s*",
                           "", draft, count=1, flags=re.I).strip()
            if len(draft) >= 2 and (draft[0], draft[-1]) in (('"', '"'), ('“', '”')):
                draft = draft[1:-1].strip()
            if not draft or re.search(r"!\[|https?://|/api/v1/|\b(?:here(?: (?:is|are)|['’]s)|edited image|"
                                      r"image (?:is|was|has been) (?:ready|edited|updated)|I (?:have )?(?:edited|updated))\b",
                                      draft, re.I):
                raise ValueError("Unexpected image claim or URL")
        except Exception:
            return (status or "The edited image was saved.") + "\n\nThe requested text is unavailable. Try asking for it separately."
        return f"{status}\n\n**Draft**\n\n{draft}" if status else draft
