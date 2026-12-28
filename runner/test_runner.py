import importlib.util
import json
import os
from pathlib import Path
import socketserver
import sqlite3
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import uuid

spec = importlib.util.spec_from_file_location("runner", Path(__file__).with_name("runner.py"))
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)


class TestRunner(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / "audit").mkdir()
        self.control = runner.Runner("dev", self.root)
        self.request = {"op": "restart", "service": "searxng", "requestId": str(uuid.uuid4())}

    def test_exact_actions(self):
        with patch.object(self.control, "execute") as execute:
            invalid = [{}, [], None, {"op": "install"}, {"op": "status", "args": []},
                       self.request | {"path": "/tmp/foo"}, self.request | {"requestId": "fake"}]
            for name in ("all", "backend", "traefik", "frontend", "searxng\n", "llama-cpp;id", None, []):
                invalid.append(self.request | {"service": name})
            for item in invalid:
                self.assertEqual(self.control.dispatch(item), runner.DENIED)
            execute.assert_not_called()

    def test_once_even_across_restart(self):
        with patch.object(self.control, "execute", return_value=runner.OK) as execute:
            self.assertEqual(self.control.dispatch(self.request), runner.OK)
            execute.assert_called_once()
        other = runner.Runner("dev", self.root)
        with patch.object(other, "execute") as execute:
            self.assertEqual(other.dispatch(self.request), runner.OK)
            self.assertEqual(other.dispatch(self.request | {"service": "comfyui"}), runner.DENIED)
            execute.assert_not_called()
        with sqlite3.connect(other.db) as db:
            self.assertEqual(db.execute("SELECT op,service,result FROM actions").fetchall(),
                             [("restart", "searxng", "ok")])

    def test_external_restart_denial_and_replay(self):
        request = {**self.request, "service": "comfyui"}
        with patch.object(runner.subprocess, "run") as call:
            call.return_value.returncode = 77
            self.assertEqual(self.control.dispatch(request), runner.DENIED)
            self.assertEqual(self.control.dispatch(request), runner.DENIED)
            call.assert_called_once()
        with sqlite3.connect(self.control.db) as db:
            self.assertEqual(db.execute("SELECT service,result FROM actions").fetchall(), [("comfyui", "denied")])

    def test_conflict(self):
        with self.control.serial:
            self.assertEqual(self.control.dispatch(self.request), runner.BUSY)
            self.assertEqual(self.control.dispatch({"op": "ping"}), runner.OK)

    def selection(self):
        return {"op": "select", "service": "llama-cpp", "destination": "gpu",
                "requestId": str(uuid.uuid4()), "revision": "4" * 64}

    def test_separate_protocols_and_exact_inputs(self):
        selector = runner.Runner("dev", self.root, selector=True)
        choose = self.selection()
        with patch.object(runner.subprocess, "run") as call:
            self.assertEqual(self.control.dispatch(choose), runner.DENIED)
            invalid = [self.request, {"op": "status"}, {"op": "check"}, {"op": "ping"},
                       choose | {"service": "all"}, choose | {"service": "open-webui"},
                       choose | {"destination": "cuda"}, choose | {"destination": ["cpu"]},
                       choose | {"device": "GPU-01"}, choose | {"url": "http://example.test"},
                       choose | {"revision": "f" * 64 + "\n"}, choose | {"requestId": "--help"}]
            for item in invalid:
                self.assertEqual(selector.dispatch(item), runner.DENIED)
            call.assert_not_called()

    def test_selection_uses_trusted_release_and_records_exact_request_once(self):
        selector = runner.Runner("dev", self.root, selector=True)
        choose = self.selection()
        with patch.object(runner.subprocess, "run") as call:
            call.return_value.returncode = 0
            self.assertEqual(selector.dispatch(choose), runner.OK)
            self.assertEqual(call.call_args.args[0],
                             [str(self.root / "release/scripts/maintenance/processor.sh"), "--mode", "dev",
                              "select", "llama-cpp", "gpu", "--revision", choose["revision"]])
            self.assertEqual(call.call_args.kwargs["cwd"], self.root / "release")
            selector = runner.Runner("dev", self.root, selector=True)
            self.assertEqual(selector.dispatch(choose), runner.OK)
            for override in [{"destination": "cpu"}, {"revision": "f" * 64}, {"service": "comfyui"}]:
                self.assertEqual(selector.dispatch(choose | override), runner.DENIED)
            restart = self.request | {"requestId": choose["requestId"], "service": choose["service"]}
            self.assertEqual(self.control.dispatch(restart), runner.DENIED)
            call.assert_called_once()
        with patch.object(self.control, "execute", return_value={"ok": True, "status": {}}):
            events = self.control.dispatch({"op": "status"})["status"]["events"]
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["destination"], "gpu")
        self.assertEqual(events[0]["result"], "ok")
        self.assertNotIn("revision", events[0])
        self.assertNotIn("requestId", events[0])

    def test_status_during_selection_and_no_replay_after_failure(self):
        selector = runner.Runner("dev", self.root, selector=True)
        choose = self.selection() | {"service": "comfyui", "destination": "cpu"}

        def during_selection(*args, **kwargs):
            recovered = runner.Runner("dev", self.root)
            snapshot = recovered.dispatch({"op": "status"})["status"]
            self.assertTrue(snapshot["selecting"])
            self.assertEqual(snapshot["events"][0]["result"], "running")
            self.assertEqual(snapshot["events"][0]["destination"], "cpu")
            self.assertEqual(recovered.dispatch(self.request), runner.BUSY)
            return runner.subprocess.CompletedProcess([], 77)

        with patch.object(runner.subprocess, "run", side_effect=during_selection) as call:
            self.assertEqual(selector.dispatch(choose), runner.DENIED)
            self.assertEqual(selector.dispatch(choose), runner.DENIED)
            call.assert_called_once()
        with patch.object(runner.subprocess, "run") as call:
            call.return_value.returncode = 75
            self.assertEqual(selector.dispatch(self.selection()), runner.BUSY)

    def test_status_preserves_models_availability_and_compute_evidence(self):
        services = []
        for role, model, proven in (("llama-cpp", "Qwen3.5 2B", False), ("comfyui", "SD-Turbo", True)):
            compute = {"processor": "cuda", "location": "external", "model": model,
                       "effective": "cuda" if proven else None, "proven": proven,
                       "device": "GPU-00000000-0000-4000-8000-000000000001",
                       "gpu": None, "issue": None, "cache": "verified", "activity": "idle",
                       "selector": {"revision": "b" * 64, "destinations": ["cpu", "gpu"]}}
            if role == "comfyui":
                compute["pending"] = False
            services.append({"id": role, "state": "ready", "running": True, "ready": True,
                             "route": True, "since": None, "compute": compute})
        snapshot = {"mode": "dev", "healthy": True, "complete": False,
                    "checkedAt": runner.now(), "services": services}
        with patch.object(runner.subprocess, "run") as call:
            call.return_value.returncode = 0
            call.return_value.stdout = json.dumps(snapshot).encode("utf-8")
            actual = self.control.dispatch({"op": "status"})
            self.assertEqual(actual, {"ok": True, "status": snapshot | {"events": []}})
            self.assertEqual(call.call_args.args[0], [str(self.root / "release/scripts/status.sh"),
                                                      "--mode", "dev", "--json"])
        self.assertLess(len(json.dumps(actual)), 32768)

    def test_terminal_audit_exact_results(self):
        class Stale(Exception):
            code = 77
        with runner.terminal_audit(self.root, "comfyui", "cpu", "b" * 64):
            pass
        with self.assertRaises(Stale), runner.terminal_audit(self.root, "llama-cpp", "gpu", "not-a-hash"):
            raise Stale()
        with patch.object(self.control, "execute", return_value={"ok": True, "status": {}}):
            events = self.control.dispatch({"op": "status"})["status"]["events"]
        self.assertEqual([(e["service"], e["destination"], e["result"]) for e in events],
                         [("llama-cpp", "gpu", "denied"), ("comfyui", "cpu", "ok")])
        with sqlite3.connect(self.control.db) as db:
            self.assertEqual(db.execute("SELECT revision FROM selections ORDER BY rowid").fetchall(),
                             [("b" * 64,), (None,)])

    @unittest.skipUnless(os.name == "posix", "installation lock requires Unix flock")
    def test_terminal_selection_lifetime(self):
        import fcntl
        root = self.root / "dev"
        (root / "audit").mkdir(parents=True)
        with (self.root / "localai-dev.lock").open("wb") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            with runner.terminal_audit(root, "comfyui", "cpu", "a" * 64):
                runner.Runner("dev", root, selector=True)
                recovered = runner.Runner("dev", root)
                snapshot = recovered.dispatch({"op": "status"})["status"]
                self.assertTrue(snapshot["selecting"])
                self.assertEqual(recovered.dispatch(self.request), runner.BUSY)
        # Simulate a CLI that lost the project lock before recording completion.
        with sqlite3.connect(recovered.db) as db:
            db.execute("UPDATE actions SET result='running',finished=NULL")
        with patch.object(recovered, "execute", return_value={"ok": True, "status": {}}):
            snapshot = recovered.dispatch({"op": "status"})["status"]
            self.assertEqual(snapshot["events"][0]["result"], "interrupted")
            self.assertNotIn("selecting", snapshot)

    @unittest.skipUnless(sys.platform == "linux" and os.geteuid() == 0, "root Linux socket peer credentials")
    def test_live_unix_protocol_and_release_checks(self):
        path = Path(__file__).resolve().parents[1] / "tests/integration/release.py"
        module = importlib.util.spec_from_file_location("check_release", path)
        audit = importlib.util.module_from_spec(module)
        module.loader.exec_module(audit)
        role = "llama-cpp"
        choice = {"revision": "f" * 64, "destinations": ["cpu", "gpu"]}
        device = "GPU-00000000-0000-4000-8000-000000000001"
        app = SimpleNamespace(cfg={"model": "alternative", "compute": {
            role: audit.compute.choice("cuda", device, "remote")}})
        compute = {"processor": "cuda", "location": "external", "device": device,
                   "model": "Qwen3.5 2B", "issue": None, "activity": "idle", "cache": "verified",
                   "effective": None, "proven": False, "selector": choice}
        row = {"id": role, "state": "ready", "running": True, "ready": True, "route": True, "compute": compute}
        with patch.object(audit.remote, "selector", return_value=choice):
            audit.check_selection(app, role, row)
            with self.assertRaises(AssertionError):
                audit.check_selection(app, role, row | {"compute": compute | {"effective": "cuda"}})
        for selector in (False, True):
            listener = self.root / ("selector.sock" if selector else "runner.sock")
            with socketserver.UnixStreamServer(str(listener), runner.Handler) as server:
                server.runner = runner.Runner("dev", self.root, selector=selector)
                server.timeout = 3
                reply = {"ok": True, "status": {"services": [row]}}
                with patch.object(server.runner, "execute", return_value=reply) as execute:
                    thread = threading.Thread(target=server.handle_request)
                    thread.start()
                    result = audit.control_request(listener, os.getpid())
                    thread.join(timeout=4)
                    self.assertFalse(thread.is_alive())
                    if selector:
                        self.assertEqual(result, runner.DENIED)
                        execute.assert_not_called()
                    else:
                        self.assertEqual(result["status"]["services"], [row])
                        execute.assert_called_once_with({"op": "status"})


if __name__ == "__main__":
    unittest.main()
