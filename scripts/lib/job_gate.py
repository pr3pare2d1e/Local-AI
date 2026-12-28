"""Local image admission. WebUI holds a shared directory lock until the final save."""
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
import re
import stat
import tempfile
from uuid import UUID

from core import Problem, pairs, require, save
from worker_client import RUN

STAGES = {"preparing", "uploading", "uploaded", "submitting", "accepted", "saving", "saved"}
PENDING = "pending.json"


def prepare(project):
    directory = project.state / "image-jobs"
    directory.mkdir(mode=0o700, exist_ok=True)
    info = directory.lstat()
    require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.geteuid() and not info.st_mode & 0o077,
            "Check the image admission directory and permissions")
    chat = directory / "chat"
    chat.mkdir(mode=0o700, exist_ok=True)
    info = chat.lstat()
    require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.geteuid() and not info.st_mode & 0o077,
            "Check chat admission directory")
    return directory


def _read(path):
    # WebUI can write this directory. Never follow a link or wait on a FIFO.
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    try:
        info = os.fstat(fd)
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_uid == os.geteuid()
                and not info.st_mode & 0o077 and 0 < info.st_size <= 1024, "Invalid image record")
        return os.read(fd, 1025).decode("ascii").strip()
    finally:
        os.close(fd)


def assignment(project):
    value = _read(project.state / "image-jobs" / "assignment")
    require(value in (None, "closed", "remote") or RUN.fullmatch(value), "Invalid image worker assignment")
    return value


def _remove(path):
    path.unlink(missing_ok=True)
    fd = os.open(path.parent, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def assign(project, run):
    """Within hold(), record the exact generation before opening its private route."""
    path = project.state / "image-jobs" / "assignment"
    if run is None:
        _remove(path)
    else:
        require(run in ("closed", "remote") or RUN.fullmatch(run), "Invalid image worker assignment")
        save(path, run + "\n")


@contextmanager
def _exclusive(directory):
    fd = os.open(directory, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Problem("A request, transfer or switch is in progress.", 75) from None
        yield
    finally:
        os.close(fd)


def activity(project):
    """A durable request with no live lock requires reconciliation, even if the queue is empty."""
    directory = project.state / "image-jobs"
    try:
        with _exclusive(directory):
            return "unknown" if os.path.lexists(directory / PENDING) else "idle"
    except FileNotFoundError:
        return "idle"  # Older CPU installation.
    except Problem:
        return "busy"
    except OSError:
        return "unknown"


def busy(project):
    return activity(project) != "idle"


def guard(project, role):
    return hold(project) if role == "comfyui" else _exclusive(prepare(project) / "chat")


@contextmanager
def hold(project):
    """Hold across route, backup or assignment changes, including any rollback."""
    directory = prepare(project)
    with _exclusive(directory):
        require(not os.path.lexists(directory / PENDING),
                "Unresolved image request. Reconcile it on the original worker first.")
        yield


def _read_record(path):
    try:
        data = json.loads(_read(path), object_pairs_hook=pairs)
        require(isinstance(data, dict) and set(data) == {"request", "run", "job", "state", "file"}
                and data["state"] in STAGES and RUN.fullmatch(data["run"]), "Invalid image job")
        for name in ["request", "job", "file"]:
            value = data[name]
            if name == "request" or value is not None:
                require(str(UUID(value)) == value and UUID(value).version == 4, "Invalid image identifier")
        require((data["file"] is not None) == (data["state"] == "saved")
                and (data["job"] is not None) == (data["state"] in {"accepted", "saving", "saved"}),
                "Invalid image job state")
        return data
    except (ValueError, TypeError, KeyError, AttributeError):
        raise Problem("Missing or invalid image job record") from None


def retrieve(request, run, ident, prompt_id):
    """Read a single known result through a callback pinned to run and ident."""
    require(RUN.fullmatch(run) and str(UUID(ident)) == ident and str(UUID(prompt_id)) == prompt_id,
            "Invalid recovery request")
    item = request("/history/" + prompt_id).get(prompt_id)
    require(item and item["status"]["completed"] is True and item["status"]["status_str"] == "success",
            "No completed image available on the original worker")
    images = item["outputs"]["9"]["images"]
    require(len(images) == 1 and images[0]["type"] == "output" and images[0]["subfolder"] == ""
            and re.fullmatch(r"localai_[0-9]+_\.png", images[0]["filename"]), "Unexpected image result")
    return request("/view?filename=" + images[0]["filename"] + "&type=output", raw=True)


def recovered(project, ident, content, digest):
    """Never write to a chat or overwrite an earlier recovery. Verify the durable copy."""
    require(isinstance(content, bytes) and 45 <= len(content) <= 16 * 1024 * 1024
            and content.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR" + (512).to_bytes(4, "big") * 2)
            and content.endswith(b"\x00\x00\x00\x00IEND\xaeB\x60\x82")
            and hashlib.sha256(content).hexdigest() == digest, "Unverified recovered image")
    root = project.state / "recovered-images"
    root.mkdir(mode=0o700, exist_ok=True)
    info = root.lstat()
    require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.geteuid() and not info.st_mode & 0o077
            and str(UUID(ident)) == ident, "Invalid recovery directory or file identifier")
    path = root / (ident + ".png")
    with tempfile.NamedTemporaryFile(dir=root) as stream:
        stream.write(content)
        stream.flush()
        os.fsync(stream.fileno())
        try:
            os.link(stream.name, path)
        except FileExistsError:
            pass  # An interrupted recovery must match the original exactly.
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW), "rb") as stream:
        info = os.fstat(stream.fileno())
        require(stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid() and not info.st_mode & 0o077
                and info.st_size == len(content) and stream.read(len(content)) == content,
                "Check the recovered image before retrying")
    for folder in (root, project.state):
        fd = os.open(folder, os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def reconcile_worker(project, transport):
    """Bind lookups, retrieval and acknowledgements to the recorded worker run."""
    def send(generation, ident, action="request"):
        return transport(project, path="/localai/" + action + "/" + ident, generation=generation, ident=ident,
                         method="GET" if action == "request" else "POST")

    def recover(generation, ident, prompt_id):
        def fetch(path, raw=False):
            return transport(project, path=path, generation=generation, ident=ident, raw=raw)
        return retrieve(fetch, generation, ident, prompt_id)
    return reconcile(project, send, send, recover)


def reconcile(project, lookup, confirm=None, recover=None):
    """Called under the installation lock. Only use a pinned, authenticated lookup.

    A failed lookup, a changed worker or an unconfirmed output retains the record.
    Recovery can fetch an existing image but can never submit another prompt.
    """
    directory = prepare(project)
    with _exclusive(directory):
        path = directory / PENDING
        data = _read_record(path)
        run, request = data["run"], data["request"]
        require(assignment(project) in (run, "remote"), "Recover the original image worker assignment first")
        if data["state"] == "preparing":
            # No upload or prompt could have left WebUI before the next durable state.
            _remove(path)
            return "No request reached the provider."

        def status():
            result = lookup(run, request)
            require(isinstance(result, dict) and result.get("run") == run
                    and result.get("request") == request
                    and (data["job"] is None or result.get("prompt_id") == data["job"]),
                    "Could not verify the original image request")
            return result

        result = status()
        if (recover and confirm and data["state"] in {"submitting", "accepted", "saving"}
                and result.get("state") in {"submitted", "downloaded"}):
            prompt_id = result.get("prompt_id")
            require(isinstance(prompt_id, str) and str(UUID(prompt_id)) == prompt_id and UUID(prompt_id).version == 4,
                    "No verified image job identity")
            data["job"] = prompt_id
            content = recover(run, request, prompt_id)
            result = status()
            require(result.get("state") == "downloaded", "Worker did not confirm the download")
            recovered(project, request, content, result.get("outputSha256"))
            data.update(state="saved", file=request)
            save(path, json.dumps(data))
        # An absent request is not proof of failure. A late request could
        # still be in flight. The matching gateway must first retire its UUID.
        if (confirm and result.get("state") in {"uploaded", "absent"}
                and data["state"] in {"uploading", "uploaded", "submitting"} and result.get("prompt_id") is None):
            confirm(run, request, "cancel")
            result = status()
        if confirm and result.get("state") == "downloaded" and data["state"] == "saved":
            confirm(run, request, "saved")
            result = status()
        failed = result.get("state") in {"failed", "rejected"} and data["state"] != "saved"
        saved = result.get("state") == "saved" and data["state"] == "saved"
        require(failed or saved, "Image outcome remains unconfirmed. Preserve the original worker and job.")
        _remove(path)
        if saved and data["file"] == request:
            return "Recovered the completed image in the private recovered-images directory. Chat unchanged."
        return "Confirmed image save." if saved else "Confirmed unsuccessful request."
