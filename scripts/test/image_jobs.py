"""Synthetic Linux process locks, WebUI receipts and interrupted-job recovery."""
import asyncio
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "scripts/lib"), str(ROOT / "docker/open-webui")]
import job_gate as gate
import localai_jobs as jobs
from core import Problem

RUN = "a" * 32


class ImageJobs(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.project = SimpleNamespace(state=Path(tmp.name))
        self.folder = gate.prepare(self.project)
        self.pending = self.folder / "pending.json"
        self.user = SimpleNamespace(id=str(uuid4()))
        contents = b"\x89PNG\r\n\x1a\nsynthetic"
        path = self.project.state / "image.png"
        path.write_bytes(contents)
        self.digest = hashlib.sha256(contents).hexdigest()
        self.file = SimpleNamespace(id=str(uuid4()), meta={"file_hash": self.digest}, path=path)
        self.prompt = str(uuid4())
        self.session = MagicMock()
        self.health = MagicMock()
        self.health.__aenter__.return_value = SimpleNamespace(status=200, json=AsyncMock(
            return_value={"run": RUN, "ready": True, "processor": "cuda", "jobs": 0}))
        self.session.get.side_effect = lambda url, **kw: (self.health if url == jobs.ORIGIN + "/localai/health"
                                                          else self.session.get.return_value)
        self.owner = AsyncMock(return_value=self.file)
        for mock in (patch.object(jobs, "ROOT", self.folder), patch.dict(sys.modules, {
                "open_webui.utils.session_pool": SimpleNamespace(get_session=AsyncMock(return_value=self.session)),
                "open_webui.storage.provider": SimpleNamespace(Storage=SimpleNamespace(get_file=lambda path: path)),
                "open_webui.models.files": SimpleNamespace(Files=SimpleNamespace(
                    get_file_by_id_and_user_id=self.owner))})):
            mock.start()
            self.addCleanup(mock.stop)
        self.assign(RUN)
        self.reply("downloaded")

    def assign(self, run):
        with gate.hold(self.project):
            gate.assign(self.project, run)
        self.assertEqual(gate.assignment(self.project), run)

    def blocked(self):
        self.assertTrue(gate.busy(self.project))
        with self.assertRaises(Problem):
            self.assign(None)
        with self.assertRaises(jobs.Blocked):
            with jobs.admitted():
                self.fail("Second admission")

    def reply(self, state, code=200, run=RUN):
        def body():
            record = self.record()
            status = "downloaded" if state == "submitted" and record["state"] == "saving" else state
            return {"run": run, "request": record["request"], "state": status,
                    "prompt_id": self.prompt, "outputSha256": self.digest}

        response = SimpleNamespace(status=code, json=AsyncMock(side_effect=body))
        send = self.session.post if state == "saved" else self.session.get
        send.return_value.__aenter__.return_value = response

    def record(self):
        record = json.loads(self.pending.read_bytes())
        self.assertEqual(set(record), {"run", "state", "request", "job", "file"})
        self.assertEqual(record["run"], RUN)
        self.assertEqual(self.pending.stat().st_mode & 0o777, 0o600)
        return record

    async def save(self):
        jobs.submitting()
        jobs.accepted(self.prompt)
        self.assertEqual(jobs.download(jobs.ORIGIN + "/view?filename=test.png", None), jobs.headers())
        self.blocked()
        self.assertEqual(self.record()["state"], "saving")
        await jobs.stored(self.file, self.user)
        return [{"id": self.file.id}]

    async def test_legacy_and_local_cpu(self):
        self.assign(None)
        with jobs.admitted() as job:
            self.assertIsNone(job)
            self.assertEqual(jobs.headers({"legacy": 1}), {"legacy": 1})
            self.assertEqual(jobs.upload_name("input.png"), "input.png")
            self.assertEqual(jobs.client_id("cpu"), "cpu")
            self.assertFalse(self.pending.exists())
            with self.assertRaises(Problem):
                self.assign(RUN)
        (self.folder / "chat").rmdir()
        self.folder.rmdir()
        self.assertFalse(gate.busy(self.project))
        with jobs.admitted() as job:
            self.assertIsNone(job)

    async def test_remote_admission_pins_each_run_before_upload(self):
        self.assign("remote")
        for generation in (RUN, "e" * 32):
            with jobs.admitted() as job:
                self.assertFalse(self.pending.exists())
                self.health.__aenter__.return_value.json.return_value.update(run=generation)
                await job.ready()
                self.assertEqual(json.loads(self.pending.read_text())["run"], generation)
                self.assertEqual(jobs.headers()["X-LocalAI-Run"], generation)
                await job.finish(False)
            self.assertFalse(self.pending.exists())

    async def test_admission_closed_during_switch_and_recovery(self):
        with gate.hold(self.project):
            self.blocked()
        self.assign("closed")
        with self.assertRaises(jobs.Blocked):
            with jobs.admitted():
                self.fail()
        self.assign(None)

    async def test_offline_or_wrong_run_before_edit_does_not_strand_cpu_fallback(self):
        @jobs.track(tool=True)
        async def tool():
            jobs.upload_name("input.png")
            self.fail("Must not attempt an upload")

        self.health.__aenter__.return_value.json.return_value.update(run="b" * 32)
        self.assertIn("error", json.loads(await tool()))
        self.health.__aenter__.side_effect = TimeoutError()
        self.assertIn("error", json.loads(await tool()))
        self.session.post.assert_not_called()
        self.assertEqual(gate.activity(self.project), "idle")
        self.assign(None)

    async def test_tool_holds_until_saved_and_attached(self):
        for edit in (False, True):
            self.reply("saved")

            @jobs.track()
            async def router():
                request = self.record()["request"]
                self.assertEqual(jobs.headers({"Authorization": "private"}),
                                 {"X-LocalAI-Request": request, "X-LocalAI-Run": RUN})
                self.assertEqual(jobs.client_id("unused"), request)
                self.blocked()
                if edit:
                    filename = jobs.upload_name("confidential.png")
                    self.assertEqual(filename, request + ".png")
                    self.assertEqual(self.record()["state"], "uploading")
                    self.blocked()
                    jobs.uploaded({"name": filename})
                    self.blocked()
                return await self.save()

            @jobs.track(tool=True)
            async def tool():
                images = await router()
                self.blocked()
                jobs.attached(images)
                return json.dumps({"status": "success", "images": images})

            self.assertEqual(json.loads(await tool())["status"], "success")
            self.owner.assert_called_with(self.file.id, self.user.id)
            self.assertFalse(gate.busy(self.project))
            self.assertIsNone(jobs.headers())
            args, kwargs = self.session.post.call_args
            self.assertEqual(args[0], jobs.ORIGIN + "/localai/saved/" + kwargs["headers"]["X-LocalAI-Request"])
            self.assertFalse(kwargs["allow_redirects"])

    async def test_missing_attachment_is_not_a_save(self):
        @jobs.track(tool=True)
        async def tool():
            await self.save()
            jobs.attached([{"id": str(uuid4())}])

        self.assertIn("error", json.loads(await tool()))
        self.session.post.assert_not_called()
        self.assertEqual(self.record()["state"], "saving")
        self.blocked()

    async def test_wrong_local_copy_cannot_acknowledge_save(self):
        self.file.path.write_bytes(b"\x89PNG\r\n\x1a\nchanged")
        result = await jobs.track(tool=True)(self.save)()
        self.assertEqual(json.loads(result)["error"], jobs.UNKNOWN)
        self.session.post.assert_not_called()
        self.blocked()

    async def test_proven_failure_is_distinct_from_unknown_outcome(self):
        self.reply("failed")

        @jobs.track(tool=True)
        async def failed():
            jobs.submitting()
            jobs.accepted(self.prompt)
            raise ConnectionError("internal details")

        self.assertEqual(json.loads(await failed())["error"], jobs.FAILED)
        self.assign(None)

    async def test_lost_submission_reply_reuses_only_existing_job(self):
        self.reply("submitted")
        self.reply("saved")

        async def submit(*args):
            jobs.submitting()
            raise ConnectionError("acknowledgement lost")

        async def closed():
            raise ConnectionError("closed")
            yield

        send = AsyncMock(side_effect=submit)
        read = AsyncMock(return_value={self.prompt: {"status": {"completed": True, "status_str": "success"}}})

        @jobs.track()
        async def router():
            await jobs.run_prompt(closed(), {}, send, read)
            self.assertEqual(self.record()["job"], self.prompt)
            jobs.download(jobs.ORIGIN + "/view?filename=test.png", None)
            await jobs.stored(self.file, self.user)
            return [{"id": self.file.id}]

        await router()
        send.assert_awaited_once()
        read.assert_awaited_once_with(self.prompt, jobs.ORIGIN, "")
        self.assertFalse(gate.busy(self.project))

    async def test_unknown_submission_never_replayed(self):
        @jobs.track(tool=True)
        async def tool():
            jobs.submitting()
            raise asyncio.CancelledError()

        with self.assertRaises(asyncio.CancelledError):
            await tool()
        self.assertEqual(self.record()["state"], "submitting")
        self.assertIn("error", json.loads(await tool()))
        for state in ("submitted", "unknown", "downloaded", "saved"):
            with self.assertRaises(Problem):
                gate.reconcile(self.project, lambda run, ident: {"run": RUN, "request": ident, "state": state})
            self.blocked()
        gate.reconcile(self.project, lambda run, ident: {"run": RUN, "request": ident, "state": "failed"})
        self.assign(None)

    async def test_save_acknowledgement_requires_original_worker_and_id(self):
        self.reply("saved", run="b" * 32)
        await jobs.track()(self.save)()
        self.blocked()
        record = self.record()
        self.assertEqual(record["file"], self.file.id)
        for bad in [{"run": "b" * 32}, {"prompt_id": str(uuid4())}, {"request": str(uuid4())},
                    {"state": "failed"}]:
            with self.assertRaises(Problem):
                gate.reconcile(self.project, lambda *a: {"run": RUN, "request": record["request"], "prompt_id": self.prompt,
                                                        "state": "saved", **bad})
        receipt = {"run": RUN, "request": record["request"], "prompt_id": self.prompt, "state": "downloaded"}

        def confirm(run, request, action):
            self.assertEqual((run, request, action), (RUN, record["request"], "saved"))
            receipt.update(state="saved")

        gate.reconcile(self.project, lambda *a: receipt, confirm)
        self.assign(None)

    async def test_shared_recovery_never_replays_a_saved_image(self):
        self.reply("saved", run="b" * 32)
        await jobs.track()(self.save)()
        record = self.record()
        ident = record["request"]
        receipt = dict(run=RUN, request=ident, prompt_id=self.prompt, state="downloaded")
        calls = []

        def transport(project, *, path, generation, ident, method):
            self.assertIs(project, self.project)
            self.assertEqual((generation, ident), (RUN, record["request"]))
            calls.append((method, path))
            if method == "POST":
                self.assertEqual(path, "/localai/saved/" + ident)
                receipt.update(state="saved")
                raise TimeoutError("lost acknowledgement")
            self.assertEqual(path, "/localai/request/" + ident)
            return receipt

        with self.assertRaises(TimeoutError):
            gate.reconcile_worker(self.project, transport)
        self.blocked()
        gate.reconcile_worker(self.project, transport)
        self.assertEqual([method for method, _ in calls], ["GET", "POST", "GET"])
        self.assertFalse(self.pending.exists())

    async def test_crash_in_preparation_or_upload(self):
        with jobs.admitted():
            pass
        gate.reconcile(self.project, lambda *a: self.fail())
        with jobs.admitted():
            jobs.upload_name("input.png")
        self.blocked()
        receipt = {"run": RUN, "request": self.record()["request"], "state": "uploaded"}

        def cancel(run, request, action):
            self.assertEqual(action, "cancel")
            receipt.update(state="rejected")

        gate.reconcile(self.project, lambda *a: receipt, cancel)
        self.assign(None)

    async def test_absent_request_requires_a_verified_tombstone(self):
        with jobs.admitted() as job:
            jobs.submitting()
            self.assertEqual(gate.activity(self.project), "busy")
        self.assertEqual(gate.activity(self.project), "unknown")
        receipt = {"run": RUN, "request": job.request, "state": "absent", "prompt_id": None}
        with self.assertRaises(Problem):
            gate.reconcile(self.project, lambda *a: receipt, lambda *a: None)
        self.blocked()

        def cancel(run, ident, action):
            self.assertEqual((run, ident, action), (RUN, job.request, "cancel"))
            receipt.update(state="rejected")

        gate.reconcile(self.project, lambda *a: receipt, cancel)
        self.assign(None)

    async def test_recover_confirmed_result_after_crash_without_job_id(self):
        with jobs.admitted() as job:
            jobs.submitting()
        image = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR" + (512).to_bytes(4, "big") * 2
                 + b"synthetic" + b"\x00\x00\x00\x00IEND\xaeB\x60\x82")
        receipt = {"run": RUN, "request": job.request, "prompt_id": self.prompt, "state": "submitted"}

        def get(path, raw=False):
            if raw:
                self.assertEqual(path, "/view?filename=localai_00001_.png&type=output")
                receipt["state"] = "downloaded"
                return image
            self.assertEqual(path, "/history/" + self.prompt)
            output = {"filename": "localai_00001_.png", "type": "output", "subfolder": ""}
            return {self.prompt: {"status": {"completed": True, "status_str": "success"},
                                  "outputs": {"9": {"images": [output]}}}}

        def recover(run, request, prompt):
            self.assertEqual((run, request, prompt), (RUN, job.request, self.prompt))
            return gate.retrieve(get, run, request, prompt)

        def confirm(run, request, action):
            self.assertEqual(action, "saved")
            copy = self.project.state / "recovered-images" / (request + ".png")
            self.assertEqual(copy.read_bytes(), image)
            self.assertEqual(copy.stat().st_mode & 0o777, 0o600)
            receipt.update(state="saved")

        with self.assertRaises(Problem):
            gate.reconcile(self.project, lambda *a: receipt, confirm, recover)
        self.blocked()
        receipt["outputSha256"] = hashlib.sha256(image).hexdigest()
        gate.reconcile(self.project, lambda *a: receipt, confirm, recover)
        self.assign(None)

    async def test_corrupt_or_linked_journal_denied(self):
        for create in (lambda: self.pending.write_bytes(b"{}"), lambda: os.mkfifo(self.pending),
                       lambda: self.pending.symlink_to("assignment")):
            create()
            self.blocked()
            with self.assertRaises((OSError, Problem)):
                gate.reconcile(self.project, lambda *a: self.fail())
            self.pending.unlink()


if __name__ == "__main__":
    unittest.main()
