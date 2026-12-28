"""Pin a ComfyUI operation to one assignment, from first upload to durable save.

The VM operator takes an exclusive lock on this bind mount before a switch.
Only opaque IDs and progress are persisted here, never user input or file data.
"""
import asyncio
from contextlib import contextmanager
from contextvars import ContextVar
import fcntl
from functools import wraps
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
from uuid import UUID, uuid4

ROOT = Path("/run/localai-jobs")
ORIGIN = "http://images.ai.test:8081"
BUSY = "Image processing is busy or awaiting recovery. Check Operations before retrying."
UNKNOWN = "Image outcome unknown. Check the saved chat and original worker before retrying."
FAILED = "The image worker rejected or failed the request."
_active = ContextVar("localai_image_request", default=None)


class Blocked(Exception):
    pass


def chat_turn(fn):
    """Pin the text route across a full tool turn, including a streamed body."""
    @wraps(fn)
    async def guarded(*args, **kwargs):
        fd = os.open(ROOT / "chat", os.O_DIRECTORY | os.O_NOFOLLOW)
        transferred = False
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                from fastapi import HTTPException
                raise HTTPException(503, "Chat processor is switching. Retry when ready.") from None
            result = await fn(*args, **kwargs)
            body = getattr(result, "body_iterator", None)
            if body is not None:
                # Hold through streaming and release even on cancellation.
                async def stream():
                    try:
                        async for item in body:
                            yield item
                    finally:
                        os.close(fd)

                result.body_iterator = stream()
                transferred = True
            return result
        finally:
            if not transferred:
                os.close(fd)
    return guarded


def _id(value):
    try:
        if isinstance(value, str) and str(UUID(value)) == value and UUID(value).version == 4:
            return value
    except ValueError:
        pass
    raise Blocked(UNKNOWN)


class Job:
    def __init__(self, directory, run, root=None):
        self.directory = directory
        self.path = (root or ROOT) / "pending.json"
        self.request = str(uuid4())
        self.run = run
        self.prompt_id = None
        self.file_id = None
        self.state = None
        if run != "remote":
            self.record("preparing")

    def record(self, state):
        data = {"request": self.request, "run": self.run, "state": state,
                "job": self.prompt_id, "file": self.file_id if state == "saved" else None}
        # Never publish a partial row. Only the first writer can acquire the
        # external slot, even with multiple WebUI processes or simultaneous chats.
        with tempfile.NamedTemporaryFile(mode="w", dir=self.path.parent, delete=False) as stream:
            json.dump(data, stream)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            if self.state is None:
                try:
                    os.link(stream.name, self.path)
                except FileExistsError:
                    raise Blocked(BUSY) from None
            else:
                os.replace(stream.name, self.path)
        finally:
            Path(stream.name).unlink(missing_ok=True)
        os.fsync(self.directory)
        self.state = state

    def clear(self):
        self.path.unlink()
        os.fsync(self.directory)

    async def ready(self):
        # An edit uploads before opening a socket. Prove the route is live while
        # the durable state still proves that no mutating request has left.
        from open_webui.utils.session_pool import get_session
        session = await get_session()
        async with session.get(f"{ORIGIN}/localai/health", allow_redirects=False, timeout=10) as response:
            if response.status != 200:
                raise Blocked(BUSY)
            health = await response.json()
            if self.run == "remote":
                generation = health.get("run")
                if not isinstance(generation, str) or not re.fullmatch("[a-f0-9]{32}", generation):
                    raise Blocked(BUSY)
                # Pin this request to the current process only. A restart can
                # never move an already submitted job to the replacement.
                self.run = generation
                self.record("preparing")
            if (health.get("run") != self.run or health.get("ready") is not True
                    or health.get("processor") != "cuda" or health.get("jobs") != 0):
                raise Blocked(BUSY)

    async def receipt(self, action="request"):
        from open_webui.utils.session_pool import get_session
        session = await get_session()
        send = session.get if action == "request" else session.post
        async with send(f"{ORIGIN}/localai/{action}/{self.request}", headers=headers(),
                        allow_redirects=False, timeout=10) as response:
            if response.status != 200:
                raise Blocked(UNKNOWN)
            status = await response.json()
            if (status.get("run") != self.run or status.get("request") != self.request
                    or self.prompt_id and status.get("prompt_id") != self.prompt_id):
                raise Blocked(UNKNOWN)
            return status

    async def failure(self):
        if self.state in (None, "preparing", "uploaded"):
            return "No image job was submitted. Check the image worker and input."
        try:
            status = await self.receipt()
            if status.get("state") in ("failed", "rejected"):
                self.clear()
                return FAILED
        except Exception:
            pass
        return UNKNOWN

    async def finish(self, saved):
        if self.state == "preparing":
            self.clear()  # No upload or submission started.
            return
        if saved and self.file_id and self.state == "saving":
            self.record("saved")
            action = "saved"
        elif self.state == "uploaded":
            action = "cancel"  # A staged input, never submitted.
        else:
            return  # A lost receipt, interrupted transfer or unconfirmed save.
        try:
            receipt = await self.receipt(action)
            if receipt.get("state") == ("saved" if saved else "rejected"):
                self.clear()
        except Exception:
            # The request remains durable for authenticated terminal reconciliation.
            return


@contextmanager
def admitted():
    try:
        directory = os.open(ROOT, os.O_DIRECTORY | os.O_NOFOLLOW)
    except FileNotFoundError:
        # Older, local-only installations have no admission directory.
        yield None
        return
    try:
        try:
            fcntl.flock(directory, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Blocked(BUSY) from None
        if os.path.lexists(ROOT / "pending.json"):
            raise Blocked(BUSY)
        try:
            run = (ROOT / "assignment").read_text(encoding="ascii").strip()
        except FileNotFoundError:
            yield None
            return
        if run != "remote" and not re.fullmatch(r"[a-f0-9]{32}", run):
            raise Blocked(BUSY)
        job = Job(directory, run)
        token = _active.set(job)
        try:
            yield job
        finally:
            _active.reset(token)
    finally:
        os.close(directory)


def track(*, tool=False):
    """The chat tool wraps the underlying router through attachment confirmation.

    Direct image API users take the same lock at the router boundary.
    """
    def decorate(fn):
        @wraps(fn)
        async def guarded(*args, **kwargs):
            if _active.get() is not None:
                return await fn(*args, **kwargs)
            try:
                with admitted() as job:
                    if not job:
                        return await fn(*args, **kwargs)
                    saved = False
                    try:
                        try:
                            await job.ready()
                            result = await fn(*args, **kwargs)
                        except Exception:
                            raise Blocked(await job.failure()) from None
                        payload = json.loads(result) if tool else None
                        images = payload.get("images") if tool and isinstance(payload, dict) else result
                        saved = bool(job.file_id and isinstance(images, list) and len(images) == 1
                                     and isinstance(images[0], dict) and images[0].get("id") == job.file_id
                                     and (not tool or payload.get("status") == "success"))
                        if not saved:
                            raise Blocked(await job.failure())
                        return result
                    finally:
                        await job.finish(saved)
            except Blocked as exc:
                if tool:
                    return json.dumps({"error": str(exc)})
                from fastapi import HTTPException
                raise HTTPException(status_code=503, detail=str(exc)) from None
        return guarded
    return decorate


def check_connection(connection):
    if _active.get() and (connection.get("type") != "comfyui" or connection.get("url") != ORIGIN):
        raise Blocked("Check the paired image worker configuration.")


def headers(existing=None):
    job = _active.get()
    if not job:
        return existing
    return {"X-LocalAI-Request": job.request, "X-LocalAI-Run": job.run}


def client_id(default):
    job = _active.get()
    return job.request if job else default


def upload_name(filename):
    job = _active.get()
    if not job:
        return filename
    suffix = Path(filename).suffix.lower()
    if job.state != "preparing" or suffix not in {".png", ".jpg", ".jpeg", ".webp"}:
        raise Blocked("Attach one PNG, JPEG or WebP image.")
    job.record("uploading")
    return job.request + suffix


def uploaded(response):
    job = _active.get()
    if job:
        job.record("uploaded")
        if response.get("name") not in {job.request + ext for ext in (".png", ".jpg", ".jpeg", ".webp")}:
            raise Blocked(UNKNOWN)
    return response


def submitting():
    job = _active.get()
    if job:
        if job.state not in {"preparing", "uploaded"}:
            raise Blocked(UNKNOWN)
        job.record("submitting")


def accepted(prompt_id):
    job = _active.get()
    if job:
        job.prompt_id = _id(prompt_id)
        job.record("accepted")


def active():
    return _active.get() is not None


async def run_prompt(ws, workflow, submit, history):
    """Submit once. If the reply or event stream is lost, read only this job."""
    job = _active.get()
    try:
        result = await submit(workflow, job.request, ORIGIN, "")
    except Exception:
        # Only the paired gateway can identify the prompt accepted for this UUID.
        result = await job.receipt()
        if result.get("state") != "submitted":
            raise Blocked(UNKNOWN) from None
    accepted(result.get("prompt_id"))

    async def wait_event():
        async for event in ws:
            if getattr(event.type, "name", "") != "TEXT":
                continue
            item = event.json()
            data = item.get("data", {})
            if data.get("prompt_id") != job.prompt_id:
                continue
            if item.get("type") == "execution_error" or (item.get("type") == "executing"
                                                          and data.get("node") is None):
                return

    try:
        await asyncio.wait_for(wait_event(), timeout=120)
    except Exception:
        pass  # A closed socket doesn't prove that the worker stopped computing.
    for _ in range(120):
        result = (await history(job.prompt_id, ORIGIN, "")).get(job.prompt_id)
        if result:
            status = result.get("status", {})
            if status.get("completed") is True and status.get("status_str") == "success":
                return result
            break
        await asyncio.sleep(1)
    raise Blocked(UNKNOWN)


def download(url, existing):
    job = _active.get()
    if job:
        if job.state != "accepted" or not url.startswith(ORIGIN + "/view?"):
            raise Blocked(UNKNOWN)
        job.record("saving")
    return headers(existing)


async def stored(file_item, user):
    job = _active.get()
    if job:
        from open_webui.models.files import Files
        from open_webui.storage.provider import Storage
        ident = _id(file_item.id)
        owned = await Files.get_file_by_id_and_user_id(ident, user.id)
        if job.state != "saving" or not owned or owned.id != ident:
            raise Blocked(UNKNOWN)

        def readback():
            with open(Storage.get_file(owned.path), "rb") as stream:
                content = stream.read(16 * 1024 * 1024 + 1)
                if len(content) > 16 * 1024 * 1024 or not content.startswith(b"\x89PNG\r\n\x1a\n"):
                    raise Blocked(UNKNOWN)
                os.fsync(stream.fileno())
                return hashlib.sha256(content).hexdigest()

        digest = await asyncio.to_thread(readback)
        receipt = await job.receipt()
        if (receipt.get("state") != "downloaded" or receipt.get("outputSha256") != digest
                or (owned.meta or {}).get("file_hash") != digest):
            raise Blocked(UNKNOWN)
        job.file_id = ident


def attached(files):
    job = _active.get()
    if job and not any(item.get("id") == job.file_id for item in files or []):
        raise Blocked(UNKNOWN)
