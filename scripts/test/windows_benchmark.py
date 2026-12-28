"""Exercise Windows benchmark receipts and rejection cases with synthetic data only."""
from contextlib import redirect_stdout
from copy import deepcopy
from importlib.util import module_from_spec, spec_from_file_location
import io
import json
from pathlib import Path
import struct
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]


def load(name):
    path = ROOT / "tests/integration" / ("windows-" + name + ".py")
    spec = spec_from_file_location(name, path)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


bench, report = load("benchmark"), load("compare")
import gpu_trial
TEXT, IMAGE = bench.TEXT, bench.IMAGE
sys.path.insert(0, str(ROOT / "docker/gpu"))
import policy


def rows(gpu):
    data = []
    selection = {TEXT: report.CPU, IMAGE: report.CPU}
    if gpu:
        selection[IMAGE] = {"processor": "cuda", "location": "external", "device": "GPU-" + str(uuid4())}
    for case in report.CASES:
        for _ in range(3):
            run = uuid4().hex
            for ordinal, phase in enumerate(report.PHASES, 1):
                ident = dict(run=run, ordinal=ordinal, prompt_id=str(uuid4()), request=str(uuid4()))
                image = {"size": [512, 512], "totalS": 12 if gpu else 64,
                         "sha256": "a" * 64, "storedSha256": "a" * 64}
                proof = {**ident, "state": "saved", "outputSha256": image["sha256"],
                         "workflow": case if case != "combined" else "generate",
                         "cudaMs": 12.5, "cudaConvolutions": 32}
                if case in ("edit", "recolor"):
                    proof["inputSha256"] = "b" * 64
                row = {**ident, "selection": selection, "control": "b" * 64, "case": case, "phase": phase,
                       "lab": "7" * 64, "installation": "c" * 64, "release": "d" * 64, "inputs": "e" * 64,
                       "timing": {IMAGE: image}, "receipt": proof if gpu else None,
                       "startupS": 123 if ordinal == 1 else None}
                if case == "combined":
                    row["timing"][TEXT] = {"totalS": 8, "tokens": 40, "endToEndTokensPerS": 5, "firstTokenS": 1}
                    row["requestOverlapS"] = 4
                data.append(row)
    return data


class Benchmark(unittest.TestCase):
    def setUp(self):
        self.cpu, self.gpu = rows(False), rows(True)
        stream = redirect_stdout(io.StringIO())
        stream.__enter__()
        self.addCleanup(stream.__exit__, None, None, None)

    def test_warm_medians_separate_from_startup(self):
        self.assertTrue(report.compare(self.cpu, self.gpu))
        for row in self.gpu:
            if row["phase"] == "cold-process":
                row["timing"][IMAGE]["totalS"] = 900
        self.assertTrue(report.compare(self.cpu, self.gpu))
        for row in self.gpu:
            if row["case"] == "edit" and row["phase"] == "warm":
                row["timing"][IMAGE]["totalS"] = 65
        self.assertFalse(report.compare(self.cpu, self.gpu))

    def test_new_pair_requires_three_separate_wins(self):
        for row in self.gpu:
            row["selection"][IMAGE]["location"] = "remote"
        self.assertTrue(report.compare(self.cpu, self.gpu))
        for case in ("generate", "edit", "recolor"):
            tied = deepcopy(self.gpu)
            for row in tied:
                if row["case"] == case and row["phase"] == "warm":
                    row["timing"][IMAGE]["totalS"] = 64
            self.assertFalse(report.compare(self.cpu, tied))

    def test_progress_requires_two_workers_within_one_overlap(self):
        a = {"begin": 2.0, "end": 2.3, IMAGE: 32, TEXT: 400}
        b = {"begin": 2.6, "end": 2.9, IMAGE: 64, TEXT: 801}
        self.assertEqual(gpu_trial.progress([a,b], 2, 3), {"before":a, "after":b})
        for invalid in ({TEXT:None}, {IMAGE:32}, {TEXT:400}, {"end":3.1}, {"begin":2.2}):
            with self.assertRaises(bench.Problem):
                gpu_trial.progress([a, {**b, **invalid}], 2, 3)

    def test_trial_requires_a_verified_disposable_deploy_target(self):
        app = SimpleNamespace(mode="deploy")
        with patch.object(gpu_trial.lab, "guard", side_effect=bench.Problem("wrong identity")), self.assertRaises(bench.Problem):
            gpu_trial.isolated(app)
        with patch.object(gpu_trial.lab, "guard", return_value="7"*64):
            self.assertEqual(gpu_trial.isolated(app), "7"*64)
            for mode in ("dev", "restore"):
                app.mode = mode
                with self.assertRaises(bench.Problem):
                    gpu_trial.isolated(app)

    def test_reject_incomparable_or_missing_evidence(self):
        for change in ({"lab": None}, {"lab": "e" * 64}, {"inputs": "0" * 64}, {"release": "f" * 64}, {"installation": "f" * 64},
                       {"ordinal": 2}, {"error": "TimeoutError"}, {"startupS": None}):
            with self.assertRaises(ValueError):
                report.compare(self.cpu, [{**self.gpu[0], **change}] + self.gpu[1:])
        for change in ({"request": str(uuid4())}, {"prompt_id": str(uuid4())}, {"run": uuid4().hex},
                       {"cudaConvolutions": 0}, {"cudaMs": float("nan")}, {"state": "downloaded"},
                       {"outputSha256": "f" * 64}, {"workflow": "edit"}):
            changed = deepcopy(self.gpu)
            changed[0]["receipt"].update(change)
            with self.assertRaises(ValueError):
                report.compare(self.cpu, changed)
        for trial in (self.gpu[:-3], self.gpu + self.gpu[:3], self.gpu[:1] + self.gpu[2:]):
            with self.assertRaises(ValueError):
                report.compare(self.cpu, trial)
        self.gpu[-1]["requestOverlapS"] = 0
        with self.assertRaises(ValueError):
            report.compare(self.cpu, self.gpu)

    def test_same_location_comparator_stays_strict(self):
        import compare
        with self.assertRaisesRegex(ValueError, "Invalid worker selection"):
            compare.compare([{**self.cpu[0], "model": "text"}], [{**self.gpu[0], "model": "text"}])

    def test_private_route_and_workflow_contract(self):
        folder = ROOT / "docker/comfyui/workflows"
        templates = policy.read_workflows(folder, {p.name: bench.digest(p.read_bytes()) for p in folder.glob("*.json")})
        output = b"\x89PNG\r\n\x1a\n" + bytes(8) + struct.pack(">II", 512, 512)
        with tempfile.TemporaryDirectory() as tmp:
            project = SimpleNamespace(release=ROOT, state=Path(tmp))
            root = bench.job_gate.prepare(project)
            for case in report.CASES:
                run, prompt = uuid4().hex, str(uuid4())
                with bench.job_gate.hold(project):
                    fd = bench.os.open(root, bench.os.O_DIRECTORY)
                    self.addCleanup(bench.os.close, fd)
                    job = bench.Job(fd, run, root)
                    client = job.request
                    filename = client + ".png" if case in ("edit", "recolor") else None
                    receipt = {"request": client, "run": run, "state": "downloaded", "prompt_id": prompt,
                               "cudaMs": 2, "cudaConvolutions": 32, "ordinal": 1,
                               "outputSha256": bench.digest(output)}
                    submitted = []

                    def handle(method, path, body, headers):
                        self.assertTrue(bench.job_gate.busy(project))
                        self.assertEqual(headers["Host"], "images.ai.test")
                        self.assertEqual(headers["X-LocalAI-Request"], client)
                        self.assertEqual(headers["X-LocalAI-Run"], run)
                        if path == "/api/upload/image":
                            self.assertIn(bench.benchmark.control(), body)
                            receipt["inputSha256"] = bench.digest(bench.benchmark.control())
                            return {"name": filename, "type": "input", "subfolder": ""}
                        if path == "/prompt":
                            payload = json.loads(body)
                            receipt["workflow"], _ = policy.allow_prompt(payload, client, filename, templates)
                            submitted.append(payload)
                            return {"prompt_id": prompt}
                        if path == "/history/" + prompt:
                            item = {"type": "output", "filename": "localai_00001_.png", "subfolder": ""}
                            return {prompt: {"status": {"completed": True, "status_str": "success"},
                                             "outputs": {"9": {"images": [item]}}}}
                        if path.startswith("/view?"):
                            return output
                        if path == "/localai/request/" + client:
                            return receipt
                        self.assertEqual((method, path), ("POST", "/localai/saved/" + client))
                        self.assertEqual(json.loads(job.path.read_bytes())["state"], "saved")
                        return {**receipt, "state": "saved"}

                    class Connection:
                        def request(self, *args):
                            result = handle(*args)
                            self.data = result if isinstance(result, bytes) else json.dumps(result).encode()

                        def getresponse(self):
                            return SimpleNamespace(status=200, read=lambda n: self.data[:n])

                        def close(self):
                            pass

                    with patch.object(bench, "HTTPConnection", return_value=Connection()):
                        result, _, proof = bench.image_job(project, "test", Path(tmp), case, run, 1, job)
                    self.assertEqual(len(submitted), 1)
                    self.assertEqual(proof["receipt"]["state"], "saved")
                    self.assertEqual((Path(tmp) / (result["file"] + ".png")).read_bytes(), output)
                    self.assertFalse(job.path.exists())


if __name__ == "__main__":
    unittest.main()
