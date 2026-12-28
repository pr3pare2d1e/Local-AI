"""Ubuntu policy and real signature checks. These do not assert hardware performance."""
import base64
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import compute
import job_gate
import processor
import probes
import windows_worker as worker
import worker_client
from core import ROOT, SERVICES, Problem, render_routes, save
from project import Project

ROLE = "comfyui"
CARD = "GPU-00000000-0000-0000-0000-000000000001"
RUN = "d" * 32


class WindowsTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.enterContext(patch.object(worker_client, "BASE", self.root))
        self.enterContext(patch.object(worker, "INBOX", self.root / "inbox"))
        self.enterContext(patch.object(compute, "CLAIMS", self.root / "native.json"))
        worker.INBOX.mkdir()
        p = self.p = Project("deploy")
        p.release = ROOT
        p.state = self.root / "deploy"
        (p.state / "windows").mkdir(parents=True)
        job_gate.prepare(p)
        self.cpu = dict(mode="deploy", project=p.name, services=list(SERVICES), id="a"*24,
                        ip="10.0.2.15", port=18080, browser=80, source="/home/test/src")
        self.gpu = processor.configured(self.cpu, ROLE, "cuda", CARD, "external")
        p.adopt(self.gpu)
        self.row = dict(installation=p.cfg["id"], run=RUN, device=CARD)
        self.health = dict(self.row, version=1, mode="deploy", role=ROLE, jobs=0, ready=True, processor="cuda",
                           sampleMs=time.time_ns() // 1_000_000,
                           contract=worker.workers.contract(p, ROLE))

    def test_only_images_and_no_guest_cuda(self):
        for cfg, role, processor_type, card in [
                (self.cpu, "llama-cpp", "cuda", CARD), (self.cpu, ROLE, "cpu", None),
                ({**self.cpu, "ip": "127.0.0.1", "browser": 18080}, ROLE, "cuda", CARD)]:
            with self.assertRaises(Problem):
                processor.configured(cfg, role, processor_type, card, "external")
        self.assertEqual(compute.overlays(self.gpu), [])
        self.assertNotIn("IMAGE_GPU", self.p.env)
        self.assertEqual(compute.setting(self.gpu, "llama-cpp"), compute.choice())
        with self.assertRaises(Problem):
            compute.check_definition(self.gpu, ROLE, {"gpus": ["all"]})

    def test_route_and_restart(self):
        with patch.object(worker, "bridge", return_value="172.20.1.1"):
            config = render_routes(self.p.enabled, True)
            worker.route(self.p, config)
        http = config["http"]
        self.assertEqual(http["services"][ROLE]["loadBalancer"]["servers"],
                         [{"url": "https://172.20.1.1:22432"}])
        self.assertEqual(http["serversTransports"]["worker-comfyui"]["serverName"], "worker-comfyui")
        self.assertNotIn("retry", json.dumps(config))
        with patch.object(self.p, "containers") as call:
            for names in ([ROLE], list(SERVICES)):
                with self.assertRaises(Problem):
                    self.p.restart(names)
            call.assert_not_called()

    def test_routed_response_must_match_ready_assignment(self):
        worker.claim(self.p, self.row)
        job_gate.assign(self.p, RUN)
        with patch.object(probes, "HTTPConnection") as http:
            response = http.return_value.getresponse.return_value
            response.status = 200
            for changes in ({}, {"ready": False}, {"run": "e"*32}, {"mode": "dev"}, {"contract": "wrong"}):
                response.read.return_value = json.dumps({**self.health, **changes}).encode()
                self.assertEqual(probes.worker_route(self.p, "172.20.1.2", "images.ai.test"), not changes)
            response.read.return_value = b"not-json"
            self.assertFalse(probes.worker_route(self.p, "172.20.1.2", "images.ai.test"))

    def test_identity_busy_and_safe_health(self):
        with patch.object(worker, "request", return_value=self.health):
            self.assertEqual(worker.preflight(self.p), self.row)
            self.assertFalse(worker.details(self.p)[0])
            worker.claim(self.p, self.row)
            job_gate.assign(self.p, RUN)
            self.health.update(jobs=1, prompt="private info", gpu={"driver": "invalid\n"})
            ok, safe = worker.details(self.p)
            self.assertTrue(ok)
            self.assertEqual(safe["activity"], "busy")
            self.assertIsNone(safe["gpu"])
            self.assertNotIn("private info", json.dumps(safe))
            with self.assertRaises(Problem):
                worker.preflight(self.p)
            self.health["jobs"] = 0
            for key, value in dict(installation="b"*24, device=CARD[:-1]+"2", run="e"*32, version=2, mode="dev", role="llama-cpp",
                                   processor="cpu", ready=False, contract="invalid", jobs=-1, sampleMs=0).items():
                with patch.dict(self.health, {key: value}), self.assertRaises(Problem):
                    worker.preflight(self.p)

    def test_offline_local_switch_preserves_reservation(self):
        worker.claim(self.p, self.row)
        job_gate.assign(self.p, RUN)
        with patch.object(worker, "request", side_effect=TimeoutError):
            self.assertEqual(worker.details(self.p)[1]["issue"], "route_failed")
            local = processor.configured(self.gpu, ROLE, "cpu", None, "local")
            self.assertEqual(local, processor.configured(self.gpu, ROLE, "cpu", None, None))
            txn = dict(before=self.gpu, after=local, role=ROLE, phase="publishing")
            self.assertEqual(processor.recovery_target(txn, "deploy", True), local)
            self.assertEqual(compute.allocation({}, self.gpu, local, ROLE), {})
            self.p.adopt(local)
            with job_gate.hold(self.p):
                job_gate.assign(self.p, None)
        self.assertEqual(list(worker_client.paired_reservations()), [self.row])
        for role in compute.ROLES:
            target = processor.configured(self.cpu, role, "cuda", CARD, "local")
            with self.assertRaises(Problem):
                compute.allocation({}, self.cpu, target, role, worker_client.paired_reservations())
        (self.p.state / "windows/ownership.json").unlink()
        with self.assertRaises(Problem):
            list(worker_client.paired_reservations())

    def test_drain_while_cpu_or_selected_and_lost_reply(self):
        with patch.object(worker, "request", return_value={"run": RUN, "state": "assigned"}):
            worker.assign(self.p, self.row)
        self.assertEqual(job_gate.assignment(self.p), RUN)
        with patch.object(worker, "request", side_effect=TimeoutError), self.assertRaises(TimeoutError):
            worker.drain(self.p)
        self.assertEqual(job_gate.assignment(self.p), "closed")
        self.assertEqual(list(worker_client.paired_reservations()), [self.row])
        self.p.adopt(self.cpu)
        job_gate.assign(self.p, None)
        with patch.object(worker, "request", return_value={"run": RUN, "state": "draining"}):
            worker.drain(self.p)
        self.assertIsNone(job_gate.assignment(self.p))

    def test_verify_exact_signed_stop_and_no_replay(self):
        key = self.root / "key"
        subprocess.run(["openssl", "genrsa", "-out", key, "2048"], check=True)
        pub = subprocess.check_output(["openssl", "rsa", "-in", key, "-pubout"], stderr=subprocess.PIPE)
        save(self.p.state / "windows/signer.pub", pub.decode())
        worker.claim(self.p, self.row)
        job_gate.assign(self.p, RUN)

        def send(row, corrupt=False):
            payload = json.dumps(dict(row, version=1, mode="deploy", role=ROLE, stopped=True)).encode()
            sig = subprocess.check_output(["openssl", "dgst", "-sha256", "-sign", key], input=payload)
            body = json.dumps(dict(payload=base64.b64encode(payload).decode(),
                                   signature=base64.b64encode(b"x" if corrupt else sig).decode()))
            save(worker.INBOX / ("release-" + hashlib.sha256(body.encode()).hexdigest() + ".json"), body)

        send(dict(self.row, run="f"*32))
        send(self.row, True)
        self.assertFalse(worker.accept_stop(self.p))
        send(self.row)
        pending = self.p.state / "image-jobs/pending.json"
        save(pending, "{}")
        with self.assertRaises(Problem):
            worker.accept_stop(self.p)
        pending.unlink()
        self.assertTrue(worker.accept_stop(self.p))
        self.assertEqual(job_gate.assignment(self.p), "closed")
        self.assertFalse(worker.accept_stop(self.p))
        with self.assertRaises(Problem):
            worker.claim(self.p, self.row)
        worker.claim(self.p, dict(self.row, run="b"*32))
        self.assertFalse(worker.accept_stop(self.p))


if __name__ == "__main__":
    unittest.main()
