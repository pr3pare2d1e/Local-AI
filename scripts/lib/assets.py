"""Download only the model set explicitly pinned by this release."""
import hashlib
import json
from pathlib import Path
import re
import subprocess

MODELS = Path("/var/lib/localai/models")
SPECS = json.loads((Path(__file__).resolve().parents[2] / "models/manifest.json").read_text())
SPECS["alternative"] = json.loads((Path(__file__).resolve().parents[2] / "models/alternative.json").read_text())


def model_path(kind):
    folder = "text" if kind == "alternative" else kind
    return MODELS / folder / SPECS[kind]["revision"]


def verify(path, size, sha256):
    if path.is_symlink() or not path.is_file() or path.stat().st_size != size:
        raise ValueError(f"Missing or wrong size: {path.name}")
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != sha256:
            raise ValueError(f"Checksum mismatch: {path.name}")


def prepare(kind, download):
    spec = SPECS[kind]
    repo, rev = spec["repo"], spec["revision"]
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", repo) or not re.fullmatch("[0-9a-f]{40}", rev):
        raise ValueError("Use a pinned model repository and revision")
    for name, (size, digest) in spec["files"].items():
        if not re.fullmatch(r"[\w.-]+(/[\w.-]+)*", name) or ".." in Path(name).parts:
            raise ValueError("Invalid asset name")
        dest = model_path(kind) / name
        if not dest.exists() and download:
            for path in (MODELS, model_path(kind).parent, model_path(kind), dest.parent):
                path.mkdir(exist_ok=True)
                path.chmod(0o755)
            temp = dest.with_name(dest.name + ".part")
            print("Preparing", name, flush=True)
            if not temp.exists() or temp.stat().st_size < size:
                subprocess.run(["curl", "--disable", "-fsSL", "--proto", "=https",
                                "--proto-redir", "=https", "--retry", "5", "--retry-all-errors",
                                "--connect-timeout", "25", "--speed-limit", "2048", "--speed-time", "120",
                                "-C", "-", "-o", str(temp),
                                f"https://huggingface.co/{repo}/resolve/{rev}/{name}"],
                               check=True, timeout=10800)
            verify(temp, size, digest)
            temp.chmod(0o644)
            temp.rename(dest)
        else:
            verify(dest, size, digest)
