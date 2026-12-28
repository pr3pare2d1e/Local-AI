"""One-shot model seeder and read-only S3 cache loader. No application data."""
import contextlib
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import sys
import tempfile
from urllib.parse import urlsplit

PART = 8 * 1024 * 1024
CACHE = Path("/cache")
MANIFESTS = Path("/manifests")
AUTH = Path("/auth")


def bucket_name():
    name = os.environ["MODEL_BUCKET"]
    if not re.fullmatch("[a-z0-9][a-z0-9-]{1,61}[a-z0-9]", name):
        raise ValueError("Use a dedicated lower-case bucket name")
    return name


def endpoint():
    url = os.environ["MODEL_STORAGE_URL"]
    parsed = urlsplit(url)
    if (parsed.scheme != "https" or not parsed.hostname or parsed.port == 0
            or not re.fullmatch(r"https://[a-z0-9][a-z0-9.-]*(?::[0-9]+)?", url)
            or not re.fullmatch("[a-z0-9-]+", os.environ["MODEL_REGION"])):
        raise ValueError("Set a trusted HTTPS model endpoint without path or credentials")
    return url


def client(anonymous=False):
    # Deliberately lazy. A verified cache hit needs neither credentials nor DNS.
    from botocore import UNSIGNED
    from botocore.config import Config
    from botocore.session import Session
    key = json.loads((AUTH / "key.json").read_text())
    return Session().create_client(
        "s3", endpoint_url=endpoint(), region_name=os.environ["MODEL_REGION"],
        aws_access_key_id=key["accessKey"], aws_secret_access_key=key["secretKey"],
        verify=str(AUTH / "ca.pem"),
        config=Config(signature_version=UNSIGNED if anonymous else "s3v4",
                      s3={"addressing_style": "path"},
                      proxies={}, retries={"mode": "standard", "total_max_attempts": 5},
                      connect_timeout=5, read_timeout=90, request_checksum_calculation="when_required"))


def specification(role):
    if role not in ("text", "image"):
        raise ValueError("Unknown role")
    variant = os.environ["MODEL_TEXT_VARIANT"]
    if variant not in ("alternative", "text"):
        raise ValueError("Choose a reviewed text model")
    if role == "text" and variant == "alternative":
        spec = json.loads((MANIFESTS / "alternative.json").read_text())
    else:
        spec = json.loads((MANIFESTS / "manifest.json").read_text())[role]
    if not re.fullmatch("[0-9a-f]{40}", spec["revision"]):
        raise ValueError("Unpinned revision")
    files = spec["files"]
    if role == "text":
        if len(files) != 2 or "mmproj-F16.gguf" not in files or any(
                not key.endswith(".gguf") for key in files):
            raise ValueError("Expected a paired model and projector")
    elif len(files) != 1 or not next(iter(files)).endswith(".safetensors"):
        raise ValueError("Expected one checkpoint")
    for name, (size, digest) in files.items():
        if (not re.fullmatch("[a-zA-Z0-9_-][a-zA-Z0-9._-]*", name)
                or type(size) is not int or not 0 < size <= PART * 10000
                or not re.fullmatch("[0-9a-f]{64}", digest)):
            raise ValueError("Invalid model file record")
    return spec


def verify(path, record):
    size, digest = record
    if path.is_symlink() or not path.is_file() or path.stat().st_size != size:
        return False
    checksum = hashlib.sha256()
    with path.open("rb") as source:
        for data in iter(lambda: source.read(PART), b""):
            checksum.update(data)
    return checksum.hexdigest() == digest


def fetch(s3, bucket, key, record, destination):
    size, expected = record
    reply = s3.get_object(Bucket=bucket, Key=key)
    with contextlib.closing(reply["Body"]) as source:
        if reply["ContentLength"] != size:
            raise ValueError("Unexpected model size")
        checksum = hashlib.sha256()
        remaining = size
        while remaining:
            block = source.read(min(remaining, PART))
            if not block or len(block) > remaining:
                raise ValueError("Interrupted model download")
            checksum.update(block)
            remaining -= len(block)
            destination.write(block)
        if source.read(1) or checksum.hexdigest() != expected:
            raise ValueError("Model digest mismatch")


def upload(s3, bucket, key, path, record):
    target = {"Bucket": bucket, "Key": key}
    attempt = s3.create_multipart_upload(**target)
    target["UploadId"] = attempt["UploadId"]
    parts = []
    checksum = hashlib.sha256()
    sent = 0
    try:
        with path.open("rb") as source:
            for number, data in enumerate(iter(lambda: source.read(PART), b""), 1):
                sent += len(data)
                if sent > record[0]:
                    raise ValueError("Source model grew during seeding")
                checksum.update(data)
                result = s3.upload_part(**target, PartNumber=number, Body=data)
                parts.append({"PartNumber": number, "ETag": result["ETag"]})
        if sent != record[0] or checksum.hexdigest() != record[1]:
            raise ValueError("Source model changed during seeding")
        s3.complete_multipart_upload(**target, MultipartUpload={"Parts": parts})
    except BaseException:
        s3.abort_multipart_upload(**target)
        raise


def seed(bucket, root):
    from botocore.exceptions import ClientError
    inputs = {}
    for role in ("text", "image"):
        spec = specification(role)
        for name, record in spec["files"].items():
            key = role + "/" + spec["revision"] + "/" + name
            path = root / key
            if path.resolve() != path or not verify(path, record):
                raise ValueError("Missing or incorrect source model")
            inputs[key] = (path, record)
    s3 = client()
    try:
        s3.head_bucket(Bucket=bucket)
    except ClientError as exc:
        if exc.response["ResponseMetadata"]["HTTPStatusCode"] != 404:
            raise
        s3.create_bucket(Bucket=bucket)
    for key, (path, record) in inputs.items():
        print("Seeding", key)
        upload(s3, bucket, key, path, record)
        with open(os.devnull, "wb") as sink:
            fetch(s3, bucket, key, record, sink)


def audit(bucket, role):
    """Exercise auth against a freshly seeded lab. Never change a model key."""
    from botocore.exceptions import ClientError

    def key(kind):
        spec = specification(kind)
        return kind + "/" + spec["revision"] + "/" + next(iter(spec["files"]))

    if role not in ("text", "image"):
        raise ValueError("Unknown role")
    s3 = client()
    expected = key(role)
    other = key("text" if role == "image" else "image")
    s3.head_object(Bucket=bucket, Key=expected)
    probe = role + "/test-" + secrets.token_hex(16)
    for action, target in ((client(anonymous=True).head_object, expected),
                           (s3.head_object, other), (s3.create_multipart_upload, probe)):
        try:
            outcome = action(Bucket=bucket, Key=target)
        except ClientError as exc:
            if exc.response["ResponseMetadata"]["HTTPStatusCode"] != 403:
                raise
        else:
            if target == probe:
                s3.abort_multipart_upload(Bucket=bucket, Key=probe, UploadId=outcome["UploadId"])
            raise ValueError("Model storage access policy test failed")
    print(role, "read access confirmed, anonymous access, other role and write denied")


def manifest_files(spec):
    return {"manifest.json": json.dumps(spec, sort_keys=True) + "\n",
            "SHA256SUMS": "".join(f"{digest}  {name}\n"
                                  for name, (_, digest) in sorted(spec["files"].items()))}


def valid(directory, spec):
    metadata = manifest_files(spec)
    if ({entry.name for entry in directory.iterdir()} != set(metadata) | set(spec["files"])
            or any((directory / name).is_symlink() or not (directory / name).is_file()
                   or (directory / name).read_bytes() != body.encode()
                   for name, body in metadata.items())):
        return False
    return all(verify(directory / name, record) for name, record in spec["files"].items())


def current(root):
    pointer = root / "current"
    if not pointer.is_symlink() and not pointer.exists():
        return None
    target = os.readlink(pointer)
    if not re.fullmatch("set-[0-9a-f]{32}", target):
        raise ValueError("Unexpected cache link")
    directory = root / target
    if directory.is_symlink() or not directory.is_dir():
        raise ValueError("Missing or invalid active directory")
    return directory


def sync_dir(directory):
    if os.name == "posix":
        fd = os.open(directory, os.O_DIRECTORY | os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def activate(root, role, spec, bucket, approve=False):
    # Dedicated volume, one writer. The engine has a read-only mount.
    old = current(root)
    if old is not None and valid(old, spec):
        if approve:
            for entry in root.iterdir():
                if (entry != old and re.fullmatch("set-[a-f0-9]{32}", entry.name)
                        and entry.is_dir() and not entry.is_symlink()):
                    shutil.rmtree(entry)
        print(role, "verified cache")
        return
    if approve:
        raise ValueError("Cannot approve an unverified cache")
    s3 = None
    stage = Path(tempfile.mkdtemp(dir=root, prefix=".stage-"))
    try:
        for name, record in spec["files"].items():
            path = stage / name
            if old is not None and verify(old / name, record):
                os.link(old / name, path)
            else:
                if s3 is None:
                    s3 = client()
                with path.open("xb") as destination:
                    fetch(s3, bucket, role + "/" + spec["revision"] + "/" + name,
                          record, destination)
                    destination.flush()
                    os.fsync(destination.fileno())
                path.chmod(0o444)
        for name, content in manifest_files(spec).items():
            with (stage / name).open("xb") as file:
                file.write(content.encode())
                file.flush()
                os.fsync(file.fileno())
        if not valid(stage, spec):
            raise ValueError("Staged model verification failed")
        stage.chmod(0o755)
        sync_dir(stage)
        target = root / ("set-" + secrets.token_hex(16))
        stage.rename(target)
        sync_dir(root)
        pointer = root / (".next-" + secrets.token_hex(16))
        pointer.symlink_to(target.name, target_is_directory=True)
        os.replace(pointer, root / "current")
        sync_dir(root)
        print(role, "activated verified model", spec["revision"])
    finally:
        if stage.exists():
            shutil.rmtree(stage)


def main(args):
    bucket = bucket_name()
    endpoint()
    if args == ["seed"]:
        seed(bucket, Path("/seed"))
    elif len(args) == 2 and args[0] == "audit":
        audit(bucket, args[1])
    elif len(args) == 2 and args[0] in ("load", "approve"):
        import fcntl
        spec = specification(args[1])
        with (CACHE / ".lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            activate(CACHE, args[1], spec, bucket, approve=args[0] == "approve")
    else:
        raise ValueError("Specify seed, audit ROLE, load ROLE or approve ROLE")


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except Exception as exc:
        # SDK exceptions can contain request details. Keep logs free of secrets.
        reason = str(exc) if type(exc) is ValueError else type(exc).__name__
        sys.exit("Model storage operation failed: " + reason)
