"""Synthetic owner, stale settings and disposable lab fixtures. No live Docker operations."""
from copy import deepcopy
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, main, skipUnless
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "scripts/lib"), str(ROOT / "tests/integration")]
import core
import lab
import source


class TestLab(TestCase):
    def setUp(self):
        self.machine = dict(purpose="localai-disposable-lab-v1", lab_id="a"*32,
                            vm_id="11111111-1111-1111-1111-111111111111",
                            disk_id="22222222-2222-2222-2222-222222222222",
                            switch_id="33333333-3333-3333-3333-333333333333")
        self.row = dict(machine=self.machine, mode="deploy", installation="b"*24,
                        bios_uuid="44444444-4444-4444-4444-444444444444",
                        volume="localai-deploy-webui-"+"b"*24, release="c"*64, port=18080,
                        ai="http://ai.localhost:18080", platform="http://platform.localhost:18080")
        self.app = SimpleNamespace(mode="deploy", volume_name=self.row["volume"], enabled=core.SERVICES,
                                   cfg=dict(id="b"*24, mode="deploy", project="localai-deploy",
                                            ip="127.0.0.1", port=18080, browser=18080),
                                   env=dict(CHAT_ORIGIN=self.row["ai"], PLATFORM_ORIGIN=self.row["platform"]))
        self.observed = dict(vendor="Microsoft Corporation", product="Virtual Machine",
                             bios=self.row["bios_uuid"], hostname="localai-lab-aaaaaaaaaaaa", release="c"*64,
                             marker="b"*24, applied=dict(mode="deploy", release="c"*64, bind="127.0.0.1",
                             guestPort=18080, browserPort=18080, chatOrigin=self.row["ai"],
                             operationsOrigin=self.row["platform"]))

    def test_valid_lab_requires_exact_origins(self):
        result = lab.identity(self.app, self.row, **self.observed)
        self.assertRegex(result, "^[a-f0-9]{64}$")
        row = dict(self.row, ai="https://la-aaaaaaaaaaaa-deploy-chat.demo.ts.net",
                   platform="https://la-aaaaaaaaaaaa-deploy-ops.demo.ts.net")
        self.assertEqual(lab.validate(row, "deploy"), row)
        with self.assertRaises(ValueError):
            lab.identity(self.app, row, **self.observed)
        self.app.env.update(CHAT_ORIGIN=row["ai"], PLATFORM_ORIGIN=row["platform"])
        self.observed["applied"].update(chatOrigin=row["ai"], operationsOrigin=row["platform"])
        self.assertNotEqual(lab.identity(self.app, row, **self.observed), result)
        for bad in (row["ai"], row["platform"] + "/", row["platform"].replace("demo", "other"),
                    row["platform"].replace("ops", "admin"), row["platform"].replace("deploy", "restore"),
                    "https://owner.demo.ts.net", "https://user@host", "http://platform.localhost:80"):
            with self.assertRaises(ValueError):
                lab.validate(dict(row, platform=bad), "deploy")

    def test_owner_and_foreign_platforms_denied_even_when_ports_match(self):
        for changes in (dict(hostname="localai-phase1"), dict(hostname="localai-acceptance"),
                        dict(vendor="Other"), dict(product="VirtualBox"), dict(bios=self.machine["disk_id"]),
                        dict(marker="a"*24), dict(release="e"*64)):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                lab.identity(self.app, self.row, **{**self.observed, **changes})
        for change in (dict(browser=80), dict(browser=17480), dict(ip="10.0.2.15"), dict(port=18081),
                       dict(mode="dev"), dict(id="e"*24), dict(project="other")):
            owner = deepcopy(self.app)
            owner.cfg.update(change)
            with self.assertRaises(ValueError):
                lab.identity(owner, self.row, **self.observed)
        self.app.volume_name = "owner"
        with self.assertRaises(ValueError):
            lab.identity(self.app, self.row, **self.observed)

    def test_stale_record_and_deployment_denied(self):
        for change in (dict(mode="dev"), dict(volume=None), dict(port=80), dict(volume="other"),
                       dict(port=18081), dict(installation="x"), dict(release="new"), dict(unexpected=True)):
            with self.assertRaises(ValueError):
                lab.validate(dict(self.row, **change), "deploy")
        for change in (dict(purpose="owner"), dict(vm_id=self.machine["switch_id"]),
                       dict(lab_id="0"*32), dict(vm_id="unknown")):
            with self.assertRaises(ValueError):
                lab.machine(dict(self.machine, **change))
        for key in self.observed["applied"]:
            data = deepcopy(self.observed)
            data["applied"][key] = "stale"
            with self.assertRaises(ValueError):
                lab.identity(self.app, self.row, **data)
        with self.assertRaises(ValueError):
            json.loads('{"mode":"dev","mode":"deploy"}', object_pairs_hook=lab.pairs)

    def test_only_partial_dev_permits_no_volume(self):
        row = dict(self.row, mode="dev", volume=None)
        self.app.mode, self.app.enabled = "dev", ["traefik", "llama-cpp", "searxng"]
        self.app.cfg.update(project="localai-dev", mode="dev")
        self.observed["applied"]["mode"] = "dev"
        self.observed["marker"] = None
        self.assertEqual(lab.identity(self.app, row, **self.observed), lab.digest(row))
        self.app.enabled = core.SERVICES
        with self.assertRaises(ValueError):
            lab.identity(self.app, row, **self.observed)

    @skipUnless(os.geteuid() == 0, "Requires real root-owned lab files")
    def test_registration_and_trusted_release_files(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        records, dmi, volume = root / "registration", root / "dmi", root / "volume"
        app = self.app
        app.state = root / "deploy"
        app.manifest, app.applied = app.state / "installation.json", app.state / "applied.json"
        app.release, app.volume = app.state / "release", lambda: volume
        for folder in (records, dmi, volume, app.state, app.release):
            folder.mkdir(mode=0o700)
        for mod, key, value in ((core, "BASE", root), (lab, "RECORDS", records), (lab, "DMI", dmi)):
            self.enterContext(patch.object(mod, key, value))
        self.enterContext(patch.object(lab.socket, "gethostname", return_value=self.observed["hostname"]))
        for field, key in (("sys_vendor", "vendor"), ("product_name", "product"), ("product_uuid", "bios")):
            (dmi / field).write_text(self.observed[key] + "\n")
        body = b"synthetic\n"
        entry = ("fixture", body, 0o644)
        self.enterContext(patch.object(source, "entries", return_value=[entry]))
        manifest = (source.digest(body) + "  fixture\n").encode()
        self.row["release"] = self.observed["applied"]["release"] = source.digest(manifest)
        core.save(app.release / "fixture", body.decode(), 0o644)
        core.save(app.release / "SOURCE.sha256", manifest.decode(), 0o644)
        core.save(app.manifest, json.dumps(app.cfg))
        core.save(app.applied, json.dumps(self.observed["applied"]))
        core.save(volume / ".installation", self.row["installation"])
        with self.assertRaises(core.Problem):
            lab.guard(app)
        core.save(records / "machine.json", json.dumps(self.machine))
        core.save(records / "deploy.json", json.dumps(self.row))
        self.assertEqual(lab.guard(app), lab.digest(self.row))
        for file in (app.release / "fixture", app.release / "SOURCE.sha256", volume / ".installation",
                     app.manifest, app.applied, records / "machine.json", records / "deploy.json"):
            data = file.read_bytes()
            file.write_bytes(b"changed")
            with self.assertRaises(core.Problem):
                lab.guard(app)
            file.write_bytes(data)
        core.save(records / "machine.json", json.dumps(dict(self.machine, vm_id=self.row["bios_uuid"])))
        with self.assertRaises(core.Problem):
            lab.guard(app)
        core.save(records / "machine.json", json.dumps(self.machine))
        (records / "deploy.json").chmod(0o644)
        with self.assertRaises(core.Problem):
            lab.guard(app)


if __name__ == "__main__":
    main()
