"""Trusted ComfyUI graphs and strict request parsing for the inference gateways."""
import copy
import hashlib
import json
import re
from pathlib import Path
from uuid import UUID


def check(condition):
    if not condition:
        raise ValueError("Invalid worker request")


def request_id(value):
    item = UUID(value)
    check(item.version == 4 and str(item) == value)
    return value


def pairs(items):
    fields = dict(items)
    check(len(items) == len(fields))
    return fields


def read_workflows(folder, digests):
    files = {name + ".json" for name in ("generate", "edit", "recolor", "darken",
                                         "generate.nodes", "edit.nodes")}
    check(set(digests) == files)
    result = {}
    for filename in files:
        data = (Path(folder) / filename).read_bytes()
        check(hashlib.sha256(data).hexdigest() == digests[filename])
        result[filename[:-5]] = json.loads(data, object_pairs_hook=pairs)
    return result


def allow_prompt(payload, client, filename, templates):
    """Rebuild trusted graphs from the allowed fields and compare every node."""
    check(set(payload) == {"client_id", "prompt"} and payload["client_id"] == client)
    graph = payload["prompt"]
    kind = "generate" if filename is None else "edit"
    expected = copy.deepcopy(templates[kind])
    seed = graph["3"]["inputs"]["seed"]
    check(type(seed) is int and 0 <= seed < 2 ** 64)
    expected["3"]["inputs"]["seed"] = seed
    visual = graph["6"]["inputs"]["text"]
    check(isinstance(visual, str) and 0 < len(visual.strip()) and len(visual) <= 4096)
    expected["6"]["inputs"]["text"] = visual
    if filename is not None:
        expected["10"]["inputs"]["image"] = filename
        if "12" in graph:
            kind = "recolor"
            expected.update(copy.deepcopy(templates[kind]))
            expected["5"]["inputs"]["pixels"] = ["14", 0]
            for node in ("12", "13"):
                color = graph[node]["inputs"]["color"]
                check(type(color) is int and 0 <= color <= 0xffffff)
                expected[node]["inputs"]["color"] = color
        elif "20" in graph:
            kind = "darken"
            expected.update(templates[kind])
            expected["5"]["inputs"]["pixels"] = ["34", 0]
            expected["3"]["inputs"]["denoise"] = 0.5
    # Avoid Python's bool == int and float == int coercions. Use only this rebuilt graph.
    check(json.dumps(graph, sort_keys=True) == json.dumps(expected, sort_keys=True))
    return kind, {"client_id": client, "prompt": expected}


def filename_for(client, name):
    check(isinstance(name, str) and re.fullmatch(re.escape(client) + r"\.(png|jpe?g|webp)", name))
    return name
