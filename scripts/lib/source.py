"""Build a reproducible source tar from an explicit inventory. No runtime files."""
import argparse
import hashlib
import io
import os
from pathlib import Path, PurePosixPath
import re
import tarfile

ROOT = Path(__file__).resolve().parents[2]
INVENTORY = "sources.list"
EXCLUDE = {"node_modules", "dist", "coverage", ".git", ".local", "backups",
           "test-results", "secrets", "__pycache__", "uploads", "runtime"}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def entries():
    names = (ROOT / INVENTORY).read_text("utf-8").splitlines()
    if sorted(set(names)) != names or INVENTORY not in names:
        raise ValueError("Source inventory must be sorted, unique and include itself")
    for name in names:
        path = ROOT / name
        rel = PurePosixPath(name)
        if (not re.fullmatch(r"[a-zA-Z0-9._/-]+", name) or rel.as_posix() != name
                or rel.is_absolute() or ".." in rel.parts or EXCLUDE.intersection(rel.parts)
                or name == "SOURCE.sha256" or path.is_symlink() or path.resolve() != path
                or (".env" in name and name != "docker/.env.example")
                or rel.suffix in {".key", ".pem", ".gguf", ".log", ".sqlite", ".age", ".safetensors"}
                or path.stat().st_size > 4 * 1024 * 1024):
            raise ValueError("Unsafe source path " + name)
        data = path.read_bytes()
        data.decode("utf-8")
        if b"\r" in data or b"\0" in data:
            raise ValueError("Expected LF text in " + name)
        yield name, data, 0o755 if name.endswith(".sh") else 0o644


def pack(target):
    lines = []
    with tarfile.open(target, "w", format=tarfile.PAX_FORMAT) as out:
        def add(name, data, mode):
            info = tarfile.TarInfo(name)
            info.size, info.mode = len(data), mode
            out.addfile(info, io.BytesIO(data))
        for name, data, mode in entries():
            add(name, data, mode)
            lines.append(digest(data) + "  " + name + "\n")
        add("SOURCE.sha256", "".join(lines).encode(), 0o644)
    print(digest(Path(target).read_bytes()))


def verify():
    lines = []
    for name, data, mode in entries():
        if os.name == "posix" and (ROOT / name).stat().st_mode & 0o777 != mode:
            raise ValueError("Unexpected Linux mode for " + name)
        lines.append(digest(data) + "  " + name + "\n")
    expected = "".join(lines).encode()
    if (ROOT / "SOURCE.sha256").read_bytes() != expected:
        raise ValueError("Source files do not match the release")
    print("Verified", len(lines), "source files", digest(expected))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--pack", type=Path)
    args = parser.parse_args()
    if args.pack:
        pack(args.pack)
    else:
        verify()
