"""Check every shipped Python file, JSON configuration and local documentation link."""
import json
from pathlib import Path
import re
import sys
from urllib.parse import unquote, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
from source import ROOT, entries
from core import pairs


def verify():
    files = {ROOT / name: data for name, data, _ in entries()}
    scripts = config = links = 0
    for path, body in files.items():
        if path.suffix == ".py":
            compile(body, str(path), "exec")
            scripts += 1
        if path.suffix == ".json":
            json.loads(body, object_pairs_hook=pairs)
            config += 1
        if path.suffix == ".md":
            for target in re.findall(r"\[[^\]\n]+\]\(([^)\n]+)\)", body.decode()):
                url = urlsplit(target)
                if url.scheme or not url.path:
                    continue
                dest = (path.parent / unquote(url.path)).resolve()
                if (not dest.is_relative_to(ROOT) or
                        (dest not in files and not any(item.is_relative_to(dest) for item in files))):
                    raise ValueError(f"Broken or unpackaged link in {path.name} to {url.path}")
                links += 1
    print(f"Validated {scripts} Python files, {config} JSON files and {links} packaged links")


if __name__ == "__main__":
    verify()
