"""Test encrypted streaming and safe extraction with disposable data, not a live installation."""
from io import BytesIO
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import core
import maintenance
from core import Problem
from maintenance import FILES, compatible_release, encrypted_archive, unpack
import source


class Data:
    def __init__(self, root):
        self.cfg = {}
        self.state = root / "settings"
        self.release = root / "release"
        self.release.mkdir()
        self.state.mkdir()
        for name in FILES:
            path = self.state / name
            path.parent.mkdir(exist_ok=True)
            path.write_text("synthetic-private-value")
        (self.release / "source").write_text("release")
        self.webui = root / "data"
        self.webui.mkdir()
        (self.webui / "webui.db").write_text("fixture")

    def volume(self):
        return self.webui


class ArchiveTest(unittest.TestCase):
    def test_backup_refuses_busy_local_images_before_closing_routes(self):
        p = Mock(enabled=core.SERVICES, name="lab")
        p.name, p.cfg = "lab", {}
        p.containers.return_value = {n: {"State": {"Running": True}} for n in core.SERVICES}
        with tempfile.TemporaryDirectory() as tmp, patch.object(maintenance, "BACKUPS", Path(tmp)), \
                patch.object(maintenance, "check_backups_folder"), patch.object(maintenance, "run") as run, \
                patch.object(maintenance.processor, "read_worker", return_value={
                    "queue_running": ["still running"], "queue_pending": []}) as probe:
            with self.assertRaisesRegex(Problem, "Wait for image jobs"):
                maintenance.backup(p, "age1" + "a" * 58)
            probe.assert_called_once_with(p.containers.return_value["comfyui"], 8188, "/api/queue")
            p.private_routes.assert_not_called()
            run.assert_not_called()

    def test_external_backup_never_requires_the_windows_queue(self):
        p = Mock(enabled=core.SERVICES)
        p.name, p.cfg = "lab", {"compute": {"comfyui": {"location": "external"}}}
        p.containers.return_value = {n: {"State": {"Running": True}, "Id": "local-" + n}
                                     for n in core.SERVICES if n != "comfyui"}
        with tempfile.TemporaryDirectory() as tmp, patch.object(maintenance, "BACKUPS", Path(tmp)), \
                patch.object(maintenance, "check_backups_folder"), patch.object(maintenance, "run") as run, \
                patch.object(maintenance.processor, "idle") as idle, patch.object(maintenance, "wait_for"), \
                patch.object(maintenance, "direct_ready", return_value=False), \
                patch.object(maintenance, "encrypted_archive", side_effect=lambda p, key, path: path.touch()), \
                patch.object(maintenance, "save"), patch("builtins.print"):
            maintenance.backup(p, "age1" + "a" * 58)
            idle.assert_not_called()
            self.assertEqual([call.args for call in run.call_args_list if call.args[0] == "docker"],
                             [("docker", action, "local-open-webui") for action in ("stop", "start")])
            p.private_routes.assert_called_with(True)

    def test_trusted_release_and_workflows(self):
        with tempfile.TemporaryDirectory() as temp:
            dest = Path(temp)
            info = {"release": core.snapshot(core.ROOT, dest),
                    "workflows": {f.name: source.digest(f.read_bytes()) for f in
                                  (dest / "docker/comfyui/workflows").glob("*.json")}}
            compatible_release(dest, info)
            with self.assertRaises(Problem):
                compatible_release(dest, {**info, "workflows": {}})
            with self.assertRaises(Problem):
                compatible_release(dest, {**info, "release": "0" * 64})
            (dest / "docker/open-webui/localai_tools.py").write_text("altered")
            with self.assertRaises(Problem):
                compatible_release(dest, info)

    def test_encryption(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            key = folder / "identity"
            blob = folder / "backup"
            subprocess.run(["age-keygen", "-o", key], capture_output=True, check=True)
            recipient = subprocess.check_output(["age-keygen", "-y", key], text=True).strip()
            self.assertRegex(recipient, "^age1[0-9a-z]{58}$")
            encrypted_archive(Data(folder), recipient, blob)
            self.assertNotIn(b"synthetic-private-value", blob.read_bytes())
            plain = subprocess.check_output(["age", "-d", "-i", key, blob])
            dest = folder / "result"
            dest.mkdir()
            unpack(BytesIO(plain), dest, 1024 * 1024)
            self.assertEqual((dest / "settings/chat/key").read_text(), "synthetic-private-value")
            self.assertEqual((dest / "webui/webui.db").read_text(), "fixture")
            bad = bytearray(blob.read_bytes())
            bad[-1] ^= 1
            job = subprocess.run(["age", "-d", "-i", key], input=bytes(bad), capture_output=True)
            self.assertNotEqual(job.returncode, 0)

    def test_external_state_does_not_transfer(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            p = Data(path)
            p.cfg = {"compute": {"comfyui": {"location": "remote"}, "llama-cpp": {"location": "remote"}}}
            (p.state / "applied.json").write_text(
                '{"services":{"comfyui":{"contract":"fixture","external":{"run":"private-run"}},'
                '"llama-cpp":{"contract":"text","external":{"run":"private-run"}}}}')
            for name in ("windows/ownership.json", "windows/relay/server.key", "image-jobs/assignment",
                         "remote.json", "selector.id", "routes/clients/remote-example/client.key",
                         "routes/clients/windows-images/client.key", "recovered-images/fixture.png"):
                f = p.state / name
                f.parent.mkdir(exist_ok=True, parents=True)
                f.write_text("private-state")
            key = path / "key"
            blob = path / "backup"
            subprocess.run(["age-keygen", "-o", key], capture_output=True, check=True)
            recipient = subprocess.check_output(["age-keygen", "-y", key], text=True).strip()
            encrypted_archive(p, recipient, blob)
            data = subprocess.check_output(["age", "-d", "-i", key, blob])
            dest = path / "result"
            dest.mkdir()
            unpack(BytesIO(data), dest, 1024 * 1024)
            self.assertEqual(core.read_json(dest / "settings/applied.json")["services"]["comfyui"],
                             {"contract": "fixture"})
            self.assertEqual(core.read_json(dest / "settings/applied.json")["services"]["llama-cpp"],
                             {"contract": "text"})
            self.assertIn("private-run", (p.state / "applied.json").read_text())
            self.assertFalse(any(b"private-state" in f.read_bytes() for f in dest.rglob("*") if f.is_file()))

    def test_bad_names_and_links(self):
        for name, kind in [("../bad", tarfile.REGTYPE), ("/etc/passwd", tarfile.REGTYPE),
                           ("webui/../bad", tarfile.REGTYPE), ("webui/link", tarfile.SYMTYPE),
                           ("settings/link", tarfile.LNKTYPE)]:
            with tempfile.TemporaryDirectory() as temp:
                b = BytesIO()
                with tarfile.open(fileobj=b, mode="w:gz") as tar:
                    member = tarfile.TarInfo(name)
                    member.type = kind
                    tar.addfile(member)
                b.seek(0)
                self.assertRaises(Problem, unpack, b, Path(temp), 1024)


if __name__ == "__main__":
    os.umask(0o077)
    unittest.main()
