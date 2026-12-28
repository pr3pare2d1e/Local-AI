"""Offline CPU compatibility, GPU allocation, boot and switch failure tests."""
from contextlib import nullcontext, redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tests/integration"))
import boot
import benchmark
import compare
import compute
from core import SERVICES, Problem, dotenv, environment, render_routes, validate
import processor
from project import Project
import workers

TEXT, IMAGE = compute.ROLES
CARDS = [f"GPU-12345678-90ab-cdef-1234-{i:012x}" for i in range(3)]
A, B, C = CARDS
LINE = A + ", NVIDIA Test device, 580.65.06, 8192, 4096, 4096, 12, 49"
CUDA = ["--device", "CUDA0", "--mmproj-device", "CUDA0", "--mmproj-offload", "--fit", "off",
        "--n-gpu-layers", "999", "--split-mode", "none"]


def base(mode="deploy"):
    return dict(id="1"*24, mode=mode, project="localai-" + mode, source="/home/test/src",
                services=list(SERVICES), model="alternative", ip="127.0.0.1", port=18080, browser=18080)


def gpu(role=TEXT, card=A, cfg=None):
    return processor.configured(cfg or base(), role, "cuda", card, "local")


def provider(card=A):
    requests = [{"Driver": "nvidia", "DeviceIDs": [card], "Capabilities": [["gpu"]]}] if card else []
    return {"Id": "1"*64, "Image": "sha256:abc", "State": {"Running": True, "StartedAt": "t", "Pid": 45},
            "HostConfig": {"DeviceRequests": requests}, "Config": {"Cmd": CUDA if card else ["--n-gpu-layers", "0"]}}


class Selection(unittest.TestCase):
    def test_legacy_no_cuda_dependency(self):
        old = base()
        old.pop("model")
        new = processor.configured(old, TEXT, "cpu", None, "local")
        self.assertEqual(dotenv(environment(old)), dotenv(environment(new)))
        self.assertEqual(compute.overlays(old), [])
        self.assertEqual(compute.setting(old, IMAGE), compute.choice())
        self.assertNotIn("GPU", dotenv(environment(new)))
        self.assertIn("0.8B", environment(old)["TEXT_FILE"])
        with patch.object(compute, "run", side_effect=AssertionError):
            self.assertEqual(compute.details(old, TEXT, provider(None), True)["effective"], "cpu")

    def test_only_explicit_physical_devices(self):
        for value in (None, "GPU-dead", "all", 1, [], "CUDA0", "0", A + "," + B, "MIG-" + A,
                      A.upper(), A + "\n", A + " "):
            with self.subTest(value=value), self.assertRaises(Problem):
                gpu(card=value)
        with self.assertRaises(Problem):
            processor.configured(base(), TEXT, "cpu", A, "local")
        for item in ({"processor": "cuda"}, {**compute.choice(), "url": "http://example.invalid"},
                     compute.choice(location="aws"), compute.choice("auto")):
            with self.assertRaises(Problem):
                validate({**base(), "compute": {IMAGE: item}}, "deploy")
        with self.assertRaises(Problem):
            processor.configured(base(), "open-webui", "cuda", A, "worker")

    def test_model_changes_keep_both_devices_and_locations(self):
        before = processor.configured(gpu(IMAGE, B), TEXT, "cuda", A, "worker")
        changed = {**before, "model": "text"}
        self.assertTrue(processor.single_change(before, changed, TEXT))
        self.assertFalse(processor.single_change(before, changed, IMAGE))
        for invalid in (gpu(TEXT, C, changed), {**changed, "browser": 18081}, {**changed, "compute": {}}):
            self.assertFalse(processor.single_change(before, invalid, TEXT))
        self.assertFalse(processor.single_change(before, gpu(IMAGE, C, before), TEXT))

    def test_preserves_other_role(self):
        both = gpu(IMAGE, B, gpu())
        self.assertEqual(environment(both)["TEXT_GPU"], A)
        self.assertEqual(environment(both)["IMAGE_GPU"], B)
        self.assertEqual(len(compute.overlays(both)), 2)
        after = processor.configured(both, TEXT, "cpu", None, "worker")
        self.assertEqual(compute.setting(after, IMAGE), compute.setting(both, IMAGE))
        self.assertNotIn("TEXT_GPU", environment(after))
        self.assertEqual(after["model"], both["model"])
        with self.assertRaises(Problem):
            gpu(IMAGE, A, gpu())

    def test_host_wide_and_manual_transfer(self):
        rows = compute.allocation({}, base(), gpu(), TEXT)
        dev = base("dev")
        for role, card in ((TEXT, B), (IMAGE, A)):
            with self.assertRaises(Problem):
                compute.allocation(rows, dev, gpu(role, card, dev), role)
        both = compute.allocation(rows, dev, gpu(IMAGE, B, dev), IMAGE)
        restore = base("restore")
        for role in (IMAGE, TEXT):
            with self.assertRaises(Problem):
                compute.allocation(both, restore, gpu(role, C, restore), role)
        with self.assertRaises(Problem):
            compute.allocation({}, gpu(), base(), TEXT)
        freed = compute.allocation(rows, gpu(), base(), TEXT)
        self.assertEqual(compute.allocation(freed, dev, gpu(IMAGE, A, dev), IMAGE)[IMAGE]["device"], A)

    def test_missing_or_corrupt_registry_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(compute, "BASE", Path(tmp)), \
                patch.object(compute, "CLAIMS", Path(tmp) / "claims"), patch.object(compute, "check_secret"):
            path = Path(tmp) / "deploy" / "installation.json"
            path.parent.mkdir()
            path.write_text(json.dumps(gpu()))
            with self.assertRaises(Problem):
                compute.reconciled()
            rows = compute.allocation({}, base(), gpu(), TEXT)
            compute.store_claims(rows)
            self.assertEqual(compute.reconciled(), rows)
            for value in ({"bad": {}}, {TEXT: {**rows[TEXT], "device": 1}}, {TEXT: rows[TEXT], IMAGE: rows[TEXT]}):
                compute.store_claims(value)
                with self.assertRaises(Problem):
                    compute.claims()

    def test_driver_and_free_memory(self):
        cards = compute.parse_cards(LINE.replace(", 12, 49", ", [N/A], [N/A]"))
        self.assertIsNone(cards[A]["temperature"])
        self.assertEqual(cards[A]["driver"], "580.65.06")
        with self.assertRaises(Problem):
            compute.parse_cards(LINE + "\n" + LINE)
        with patch.object(compute, "inventory", return_value=cards), patch.object(compute, "run") as command:
            with self.assertRaises(Problem):
                compute.preflight(gpu(card=B), TEXT)
            command.return_value = "{}"
            with self.assertRaises(Problem):
                compute.preflight(gpu(), TEXT)
            command.return_value = '{"nvidia":{}}'
            compute.preflight(gpu(), TEXT)
            cards[A]["freeMiB"] = 32
            with self.assertRaises(Problem):
                compute.preflight(gpu(), TEXT)
            with patch.object(compute, "process_memory", return_value=4032):
                compute.preflight(gpu(), TEXT, provider())

    def test_status_requires_physical_work(self):
        with patch.object(compute, "verify_claim"), patch.object(compute, "inventory") as cards, \
                patch.object(compute, "process_memory") as memory:
            cards.return_value = compute.parse_cards(LINE)
            memory.return_value = 2500
            self.assertEqual(compute.details(gpu(), TEXT, provider(), True)["effective"], "cuda")
            self.assertEqual(compute.details(gpu(IMAGE), IMAGE, provider(), True, "cpu")["issue"],
                             "unexpected_processor")
            memory.return_value = 0
            self.assertEqual(compute.details(gpu(), TEXT, provider(), True)["issue"], "unexpected_processor")
            self.assertEqual(compute.details(gpu(), TEXT, provider(B), True)["issue"], "device_mismatch")
            cards.return_value[A]["freeMiB"] = 1
            self.assertEqual(compute.details(gpu(), TEXT, provider(), False)["issue"], "out_of_memory")
            cards.return_value[B] = cards.return_value[A]
            self.assertEqual(compute.details(gpu(), TEXT, provider(), True)["issue"], "device_mismatch")
            cards.side_effect = Problem("offline")
            self.assertEqual(compute.details(gpu(), TEXT, provider(), False)["issue"], "gpu_unavailable")
            info = provider()
            info["State"]["OOMKilled"] = True
            self.assertEqual(compute.details(gpu(), TEXT, info, False)["issue"], "out_of_memory")

    def test_missing_card_reported_even_when_boot_refuses_to_start(self):
        info = provider()
        info["State"]["Running"] = False
        with patch.object(compute, "verify_claim"), patch.object(compute, "inventory") as cards:
            cards.return_value = compute.parse_cards(LINE)
            self.assertEqual(compute.details(gpu(), TEXT, info, False)["issue"], "stopped")
            missing = compute.details(gpu(card=B), TEXT, {}, False)
            self.assertIsNone(missing["effective"])
            self.assertEqual(missing["issue"], "gpu_unavailable")
            cards.return_value[A]["freeMiB"] = 0
            self.assertEqual(compute.details(gpu(), TEXT, info, False)["issue"], "out_of_memory")
            cards.side_effect = Problem("missing")
            self.assertEqual(compute.details(gpu(), TEXT, info, False)["issue"], "gpu_unavailable")

    def test_cpu_and_cuda_lock_updates_are_independent(self):
        with tempfile.TemporaryDirectory() as root:
            app = Project("deploy")
            app.release = Path(root)
            app.definition = {IMAGE: {"build": {}}}

            def digests(cpu, cuda):
                lines = [value * 64 + "  docker/comfyui/torch." + key + ".lock\n"
                         for key, value in (("cpu", cpu), ("cuda", cuda))]
                (app.release / "SOURCE.sha256").write_text("".join(lines))
                app.adopt(base())
                a = app.build_digest(IMAGE)
                app.adopt(gpu(IMAGE))
                return a, app.build_digest(IMAGE)

            original = digests("a", "b")
            changed_cuda = digests("a", "c")
            changed_cpu = digests("c", "b")
            self.assertEqual(original[0], changed_cuda[0])
            self.assertNotEqual(original[1], changed_cuda[1])
            self.assertEqual(original[1], changed_cpu[1])
            self.assertNotEqual(original[0], changed_cpu[0])

    def test_filters_processes(self):
        data = f"{A}, 123, 512\n{A}, 789, 100\n{B}, 456, 999\n{A}, 456, 16"
        with patch.object(compute, "run", side_effect=["PID\n  123\n 456", data]):
            self.assertEqual(compute.process_memory(provider(), A), 528)

    def test_new_image_disk_budget(self):
        with patch.object(compute, "run", return_value="/var/lib"), patch.object(compute.shutil, "disk_usage") as du:
            du.return_value.free = 16 * 1024**3
            compute.check_space(TEXT)
            with self.assertRaisesRegex(Problem, "40 GiB"):
                compute.check_space(IMAGE)
            du.return_value.free = 50 * 1024**3
            compute.check_space(IMAGE)

    def test_subnets_do_not_cover_existing_routes(self):
        a = workers.unused_subnet("test", [{"dst": "default"}])
        self.assertTrue(a.startswith("10.") and a.endswith("/28"))
        self.assertNotEqual(a, workers.unused_subnet("test", [{"dst": a}]))
        self.assertIsNone(workers.unused_subnet("test", [{"dst": "10.0.0.0/8"}]))

    def test_preflight_runs_only_the_selected_cuda_image_offline(self):
        image = "sha256:" + "a"*64
        with patch.object(compute, "run", side_effect=[A, "CUDA0: test", A, "cuda-ready"]) as cmd:
            for role in compute.ROLES:
                compute.smoke(gpu(role), role, image)
            for call in cmd.call_args_list:
                for argument in ("--rm", "--network=none", "--pull=never", "device=" + A, image):
                    self.assertIn(argument, call.args)
                self.assertNotIn("--privileged", call.args)
        for output in ([A, "CUDA1: wrong"], [B], [A, "CPU"]):
            with patch.object(compute, "run", side_effect=output), self.assertRaises(Problem):
                compute.smoke(gpu(), TEXT, image)

    def test_unregistered_or_duplicate_container_fences_reassignment(self):
        rows = {TEXT: compute.claim(gpu(), TEXT)}
        info = provider()
        info["Config"]["Labels"] = {"io.localai.install": base()["id"],
                                     "com.docker.compose.project": base()["project"],
                                     "com.docker.compose.service": TEXT}
        with patch.object(compute, "run", side_effect=["", "123", json.dumps([info])]):
            compute.audit_devices(base(), rows)
        for reservations, containers in (({}, [info]), (rows, [info, info])):
            with patch.object(compute, "run", side_effect=["", "123", json.dumps(containers)]), \
                    self.assertRaises(Problem):
                compute.audit_devices(base(), reservations)

    def test_rejects_generic_device_access(self):
        for key in ("devices", "runtime", "gpus", "device_cgroup_rules"):
            with self.assertRaises(Problem):
                compute.check_definition(base(), TEXT, {key: "all"})
        for key in ("Privileged", "Devices", "DeviceCgroupRules"):
            info = provider()
            info["HostConfig"][key] = True
            self.assertFalse(compute.runtime_matches(info, A))
        self.assertFalse(compute.runtime_matches(provider(), None))
        self.assertFalse(compute.text_arguments(CUDA + ["--device", "CUDA1"], True))


class Comparison(unittest.TestCase):
    @staticmethod
    def samples(cfg):
        selection = compute.selected(cfg)
        timing = {r: {"totalS": 1 if spec["device"] else 2} for r, spec in selection.items()}
        metrics = {r: {"processGPUAfterMiB": 500} if spec["device"] else {} for r, spec in selection.items()}
        return [dict(case=case, phase=phase, selection=selection, timing=timing, sampled=metrics, requestOverlapS=0.5,
                     lab="e"*64, release="v1", installation="lab", model="alternative", inputs="fixed")
                for case in compare.ROLES for phase in ("cold-process", "warm")]

    def test_matched_single_and_dual_hardware_samples(self):
        with redirect_stdout(StringIO()):
            for target in (gpu(), gpu(IMAGE), gpu(IMAGE, B, gpu())):
                self.assertTrue(compare.compare(self.samples(base()), self.samples(target)))
                with self.assertRaisesRegex(ValueError, "combined"):
                    compare.compare(self.samples(base()), self.samples(target)[:-1])
            slow = self.samples(gpu())
            slow[0]["timing"][TEXT]["totalS"] = 3
            self.assertFalse(compare.compare(self.samples(base()), slow))

    def test_missing_telemetry_and_mismatched_runs_do_not_pass(self):
        for field in ("installation", "release", "model", "inputs"):
            candidate = self.samples(gpu())
            candidate[0][field] = "different"
            with self.assertRaises(ValueError):
                compare.compare(self.samples(base()), candidate)
        candidate = self.samples(gpu())
        candidate[0]["sampled"][TEXT].clear()
        with self.assertRaisesRegex(ValueError, "Unverified"):
            compare.compare(self.samples(base()), candidate)
        candidate = self.samples(gpu(IMAGE, B, gpu()))
        candidate[0]["selection"][IMAGE]["device"] = A
        with self.assertRaisesRegex(ValueError, "distinct"):
            compare.compare(self.samples(base()), candidate)

    def test_combined_needs_the_cpu_partner_too(self):
        for hardware, partner in ((gpu(), IMAGE), (gpu(IMAGE), TEXT)):
            for duration in (None, False, float("nan"), -1, 0):
                candidate = self.samples(hardware)
                combined = next(r for r in candidate if r["case"] == "combined")
                combined["timing"] = {**combined["timing"], partner: {"totalS": duration}}
                with self.assertRaisesRegex(ValueError, "combined " + partner):
                    compare.compare(self.samples(base()), candidate)

    def test_concurrency_needs_overlapping_requests(self):
        self.assertEqual(benchmark.overlap([(5.5, 10), (6, 11)]), 4)
        with self.assertRaises(Problem):
            benchmark.overlap([(5, 6), (6, 7)])
        entry = self.samples(gpu())[-1]
        for value in (None, 0, -5, 2, float("inf")):
            with self.assertRaisesRegex(ValueError, "overlap"):
                compare.validate([{**entry, "requestOverlapS": value}])
        del entry["requestOverlapS"]
        entry["sampleWindowS"] = 2.5
        self.assertAlmostEqual(compare.overlap_seconds(entry), 0.498)
        entry["sampleWindowS"] = 3
        with self.assertRaisesRegex(ValueError, "overlap"):
            compare.validate([entry])

    def test_synthetic_output_is_private_and_never_overwritten(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root)
            outputs = {TEXT: b"synthetic answer", IMAGE: benchmark.control()}
            benchmark.write_samples(path, "combined", 0, outputs)
            for role, suffix in ((TEXT, "txt"), (IMAGE, "png")):
                item = path / ("combined-01." + suffix)
                self.assertEqual(item.read_bytes(), outputs[role])
                self.assertEqual(item.stat().st_mode & 0o777, 0o600)
            with self.assertRaises(FileExistsError):
                benchmark.write_samples(path, "combined", 0, outputs)
            with self.assertRaises(Problem):
                benchmark.write_samples(path, "../combined", 1, outputs)

    def test_generic_edit_and_colour_guide_stay_separate(self):
        root = Path(__file__).resolve().parents[2]
        self.assertEqual(benchmark.JOBS, compare.ROLES)
        self.assertEqual(benchmark.image_graph(root, "combined"), benchmark.image_graph(root, "generate"))
        raw = benchmark.image_graph(root, "edit")
        guided = benchmark.image_graph(root, "recolor")
        self.assertEqual(raw["5"]["inputs"]["pixels"], ["11", 0])
        self.assertEqual(guided["5"]["inputs"]["pixels"], ["14", 0])
        self.assertEqual(guided["12"]["inputs"]["color"], 0xff0000)
        self.assertEqual(guided["13"]["inputs"]["color"], 0x0000ff)
        self.assertEqual({k for k in guided if k not in raw}, {"12", "13", "14", "15"})
        for key in raw.keys() - {"5"}:
            self.assertEqual(raw[key], guided[key])
        with self.assertRaises(Problem):
            benchmark.image_graph(root, "chat")

    def test_single_file_summary_has_no_device_identifiers(self):
        rows = self.samples(gpu())
        rows[0]["restartToReadyS"] = {TEXT: 12.25}
        rows[0]["timing"][TEXT].update(firstTokenS=0.25, decodeTokensPerS=29.51)
        rows[0]["sampled"][TEXT].update(ramMiB=892, usedMiB=3710)
        result = StringIO()
        with redirect_stdout(result):
            compare.summary(rows)
        lines = result.getvalue().splitlines()
        self.assertEqual(lines[2].split(), ["chat", "cold-process", TEXT, "cuda", "1",
                                           "12.25", "0.25", "1.00", "29.51", "-", "892", "3710"])
        self.assertEqual(sum(line.startswith("combined") for line in lines), 4)
        self.assertNotIn(A, result.getvalue())
        with self.assertRaises(ValueError):
            compare.summary(rows + self.samples(base()))


class Transaction(unittest.TestCase):
    def test_idle_must_be_proven(self):
        with patch.object(processor, "read_worker") as read:
            for role, state in [(TEXT, None), (TEXT, []), (TEXT, [{"is_processing": True}]),
                                (TEXT, [{}]), (IMAGE, {"queue_running": []}),
                                (IMAGE, {"queue_pending": [1], "queue_running": []}),
                                (IMAGE, {"queue_pending": [], "queue_running": [1]})]:
                read.return_value = state
                with self.assertRaises(Problem):
                    processor.idle({}, role)
            read.return_value = [{"is_processing": False}]
            processor.idle({}, TEXT)
            read.return_value = {"queue_pending": [], "queue_running": []}
            processor.idle({}, IMAGE)

    def test_transfer_fence(self):
        with patch.object(Path, "read_text") as contents:
            for state, clear in [("01", False), ("03", False), ("08", False), ("0A", True), ("06", True)]:
                contents.return_value = "header\n0: 00000000:1F90 remote " + state
                self.assertEqual(processor.no_connections(provider(), 8080), clear)

    def setup_project(self, cfg):
        for target, operation in ((compute, "audit_devices"), (compute, "smoke"), (processor, "idle")):
            guard = patch.object(target, operation)
            guard.start()
            self.addCleanup(guard.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.enterContext(patch.object(processor.worker_client, "BASE", Path(tmp.name)))
        project = Mock()
        project.cfg, project.mode = cfg, cfg["mode"]
        project.state, project.enabled = Path(tmp.name), cfg["services"]
        project.journal = project.state / "journal"
        (project.state / "routes").mkdir()
        (project.state / "routes/services.yml").write_text(json.dumps(render_routes(project.enabled, True)))
        project.assets = {TEXT: "alternative", IMAGE: "image"}
        project.candidate.return_value = nullcontext(Mock(assets=project.assets))
        project.containers.return_value = {TEXT: provider(compute.setting(cfg, TEXT)["device"])}
        project.image_id.return_value = "sha256:abc"
        return project

    def test_no_change_on_preflight_or_busy(self):
        project = self.setup_project(base())
        with patch.object(processor, "BASE", project.state), patch.object(compute, "reconciled", return_value={}), \
                patch.object(compute, "preflight", side_effect=Problem("no card")), \
                patch.object(processor, "remove_stopped") as remove:
            with self.assertRaises(Problem):
                processor.switch(project, TEXT, gpu())
            with patch.object(processor, "drain", side_effect=Problem("active")), patch.object(compute, "preflight"):
                with self.assertRaises(Problem):
                    processor.switch(project, TEXT, gpu())
            remove.assert_not_called()
            project.up.assert_not_called()
            self.assertFalse(project.journal.exists())

    def test_failed_start_reverts_without_querying_unpublished_candidate(self):
        project = self.setup_project(base())
        new = gpu()
        claims = {TEXT: compute.claim(new, TEXT)}
        with patch.object(processor, "BASE", project.state), patch.object(compute, "reconciled", return_value={}), \
                patch.object(compute, "preflight"), patch.object(processor, "drain") as drain, \
                patch.object(processor, "remove_stopped"), patch.object(processor, "persist") as persist, \
                patch.object(compute, "store_claims") as save, patch.object(compute, "claims", return_value=claims), \
                patch.object(processor, "activate", side_effect=[Problem("startup"), None]):
            with self.assertRaisesRegex(Problem, "startup"):
                processor.switch(project, TEXT, new)
            self.assertEqual(persist.call_args.args[1], base())
            self.assertEqual(save.call_args.args[0], {})
            self.assertTrue(drain.call_args.kwargs["unpublished"])
            self.assertFalse(project.journal.exists())

    def test_model_change_uses_same_drain_and_rollback(self):
        before = gpu()
        project = self.setup_project(before)
        new = {**before, "model": "text"}
        claims = {TEXT: compute.claim(before, TEXT)}
        with patch.object(processor, "BASE", project.state), patch.object(compute, "reconciled", return_value=claims), \
                patch.object(compute, "preflight"), patch.object(processor, "drain") as drain, \
                patch.object(processor, "remove_stopped"), patch.object(processor, "persist") as persist, \
                patch.object(compute, "store_claims") as save, patch.object(compute, "claims", return_value=claims), \
                patch.object(processor, "activate", side_effect=[Problem("startup"), None]):
            with self.assertRaisesRegex(Problem, "startup"):
                processor.switch(project, TEXT, new)
            project.check_prepared.assert_called_once_with(TEXT)
            self.assertEqual([call.args[1] for call in persist.call_args_list], [new, before])
            self.assertEqual([call.args[0] for call in save.call_args_list], [claims, claims])
            self.assertEqual(drain.call_count, 2)
            self.assertFalse(project.journal.exists())

    def test_interrupted_manual_return_to_cpu_when_old_card_is_missing(self):
        before = gpu()
        after = processor.configured(before, TEXT, "cpu", None, "worker")
        journal = {"before": before, "after": after, "role": TEXT, "phase": "closed"}
        self.assertEqual(processor.recovery_target(journal, "deploy"), before)
        self.assertEqual(processor.recovery_target(journal, "deploy", True), after)
        for invalid in ({**journal, "before": after, "after": before},
                        {**journal, "after": {**before, "model": "text"}}):
            with self.assertRaises(Problem):
                processor.recovery_target(invalid, "deploy", True)
        app = self.setup_project(before)
        processor.checkpoint(app, journal, "closed")
        held = {TEXT: compute.claim(before, TEXT)}
        with patch.object(processor, "drain"), patch.object(processor, "remove_stopped") as stop, \
                patch.object(compute, "claims", return_value=held), patch.object(compute, "store_claims") as store, \
                patch.object(processor, "persist") as persist, patch.object(processor, "activate"):
            stop.side_effect = Problem("unconfirmed stop")
            with self.assertRaises(Problem):
                processor.rollback(app, journal, finish_cpu=True)
            store.assert_not_called()
            persist.assert_not_called()
            self.assertTrue(app.journal.exists())
            stop.side_effect = None
            processor.rollback(app, journal, finish_cpu=True)
            store.assert_called_once_with({})
            persist.assert_called_once_with(app, after)
            self.assertFalse(app.journal.exists())

    def test_unconfirmed_stop_keeps_reservation_and_journal(self):
        project = self.setup_project(gpu())
        claims = {TEXT: compute.claim(gpu(), TEXT)}
        with patch.object(processor, "BASE", project.state), patch.object(compute, "reconciled", return_value=claims), \
                patch.object(processor, "drain"), patch.object(processor, "remove_stopped", side_effect=Problem("lost")), \
                patch.object(compute, "store_claims") as save:
            with self.assertRaisesRegex(Problem, "lost"):
                processor.switch(project, TEXT, processor.configured(gpu(), TEXT, "cpu", None, "local"))
            self.assertTrue(project.journal.exists())
            save.assert_not_called()

    def test_boot_only_starts_verified_containers(self):
        project = self.setup_project(gpu(IMAGE, B, gpu()))
        project.release = boot.ROOT
        services = {TEXT: provider(), IMAGE: provider(B)}
        for role, item in services.items():
            item["State"]["Running"] = False
            item["Id"] = role
        project.containers.return_value = services
        receipt = {"compute": compute.selected(project.cfg),
                   "services": {role: {"container": role, "image": "sha256:abc"} for role in services}}
        with patch.object(boot, "read_json", return_value=receipt), patch.object(compute, "verify_claim"), \
                patch.object(compute, "preflight", side_effect=[Problem("missing"), None]), \
                patch.object(boot, "run") as run:
            with self.assertRaisesRegex(Problem, TEXT):
                boot.start(project)
            run.assert_called_once_with("docker", "start", IMAGE, timeout=120)

    def test_interruption_at_boot_does_not_block_unrelated_gpu(self):
        before = gpu(IMAGE, B, gpu())
        after = processor.configured(before, TEXT, "cpu", None, "worker")
        app = self.setup_project(after)
        app.release = boot.ROOT
        app.applied = app.state / "receipt"
        journal = {"role": TEXT, "before": before, "after": after}
        processor.checkpoint(app, journal, "closed")
        info = provider(B)
        info["Id"] = IMAGE
        info["State"]["Running"] = False
        app.containers.return_value = {IMAGE: info}
        receipt = {"compute": compute.selected(before), "services": {IMAGE: {"container": IMAGE, "image": info["Image"]}}}
        app.applied.write_text(json.dumps(receipt))
        with patch.object(boot, "check_secret"), patch.object(compute, "verify_claim"), \
                patch.object(compute, "preflight"), patch.object(boot, "run") as command:
            with self.assertRaisesRegex(Problem, "Interrupted change for llama-cpp"):
                boot.start(app)
            command.assert_called_once_with("docker", "start", IMAGE, timeout=120)
            self.assertTrue(app.journal.exists())
            command.reset_mock()
            journal["after"] = gpu(IMAGE, C, after)
            processor.checkpoint(app, journal, "closed")
            with self.assertRaisesRegex(Problem, "Mismatched recovery journal"):
                boot.start(app)
            command.assert_not_called()

    @unittest.skipUnless(os.geteuid() == 0, "Issuing a worker identity checks root-owned files")
    def test_existing_tls_pair_must_match_the_worker_before_switch(self):
        with tempfile.TemporaryDirectory() as root:
            app = Mock(state=Path(root), cfg=base())
            for role in (TEXT, IMAGE):
                workers.material(app, role)
                workers.material(app, role)
            app.cfg["id"] = "b" * 24
            with self.assertRaises(Problem):
                workers.material(app, TEXT)
            app.cfg = base()
            clients = app.state / "routes/clients"
            key = clients / TEXT / "client.key"
            key.write_bytes((clients / IMAGE / "client.key").read_bytes())
            with self.assertRaisesRegex(Problem, "does not match"):
                workers.material(app, TEXT)
            (clients / TEXT / "ca.crt").write_bytes((clients / IMAGE / "ca.crt").read_bytes())
            with self.assertRaisesRegex(Problem, "different issuers"):
                workers.material(app, TEXT)

    def test_separate_authenticated_routes(self):
        cfg = render_routes(SERVICES, True)
        for role in (TEXT, IMAGE):
            workers.route(cfg, role)
            balance = cfg["http"]["services"][role]["loadBalancer"]
            self.assertEqual(balance["servers"], [{"url": "https://worker-" + role + ":8443"}])
            connection = cfg["http"]["serversTransports"][balance["serversTransport"]]
            self.assertNotIn("insecureSkipVerify", connection)
            self.assertEqual(connection["serverName"], "worker-" + role)
            self.assertTrue(connection["certificates"][0]["keyFile"].endswith(role + "/client.key"))
        self.assertEqual(len(cfg["http"]["serversTransports"]), 2)


if __name__ == "__main__":
    unittest.main()
