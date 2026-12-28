"""Synthetic checks for the private adapter, gateway, transactions and work fences."""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase, main
from unittest.mock import MagicMock, patch
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "scripts/lib"), str(ROOT / "docker/open-webui")]
import compute
import core
import job_gate
import legacy_vbox
import localai_jobs
import processor
import probes
import remote
import worker_client
from project import Project

TEXT, IMAGE = compute.ROLES
SETTINGS = core.read_json(ROOT / "docker/gpu/ubuntu.example.json")
CARD = SETTINGS["roles"][TEXT]["device"]
OTHER = CARD[:-1] + "2"
LEGACY = dict(interface="enp0s8", guest="192.168.57.2/24", host="192.168.57.1", device=CARD,
              text_inference_url="https://text.lab.test:8443", image_inference_url="https://images.lab.test:8444")


def profile_with(role, /, **changes):
    roles = SETTINGS["roles"]
    return {**SETTINGS, "roles": {**roles, role: {**roles[role], **changes}}}


class TestRemote(IsolatedAsyncioTestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.root = Path(directory)
        for module in (processor, remote, compute, worker_client):
            self.enterContext(patch.object(module, "BASE", self.root))
        self.enterContext(patch.object(compute, "CLAIMS", self.root / "claims"))
        self.enterContext(patch.object(remote, "check_secret"))
        p = self.p = Project("deploy")
        p.release = ROOT
        p.state = self.root / "deploy"
        p.journal = p.state / "switch"
        p.manifest = p.state / "installation.json"
        p.applied = p.state / "applied.json"
        p.env_file = p.state / "compose.env"
        p.adopt(dict(mode="deploy", services=list(core.SERVICES), source="/opt/lab",
                     browser=18080, ip="127.0.0.1", port=18080, project="localai-deploy",
                     id="c" * 24, model="alternative"))
        (p.state / "routes").mkdir(parents=True)
        core.save(p.manifest, json.dumps(p.cfg))
        self.write_profile(SETTINGS)
        p.private_routes(True)
        self.enterContext(patch.object(localai_jobs, "ROOT", job_gate.prepare(p)))

    def write_profile(self, settings):
        clients = {role: str(i) * 32 for i, role in enumerate(settings["roles"], 1)}
        core.save(self.p.state / remote.PROFILE, json.dumps(dict(
            settings=settings, installation=self.p.cfg["id"], clients=clients)))

    def health(self, role):
        return dict(remote.definition(self.p, role), processor="cuda", ready=True,
                    sampleMs=time.time_ns() // 1_000_000, jobs=0, run="a"*32)

    def test_shared_protocol_limits(self):
        with patch.object(worker_client.time, "time_ns", return_value=100_000_000_000):
            for stamp in (40_000, 100_000, 160_000):
                self.assertTrue(worker_client.fresh({"sampleMs": stamp}))
            for stamp in (39_999, 160_001, True, None, 100_000.0):
                self.assertFalse(worker_client.fresh({"sampleMs": stamp}))
        metrics = dict(name="Test Card", driver="5.1", usedMiB=True, utilization=101, temperature=140,
                       totalMiB=8192, freeMiB=-1, unrelated="private")
        self.assertEqual(worker_client.safe_metrics(metrics), dict(name="Test Card", driver="5.1",
                         usedMiB=None, utilization=None, temperature=140, totalMiB=8192, freeMiB=None))
        self.assertIsNone(worker_client.safe_metrics({**metrics, "name": "bad\nname"}))

    def test_gateway_client_pins_address_tls_name_and_request(self):
        ctx = MagicMock()
        source = ("192.0.2.2", 0)
        run, ident = "e" * 32, str(uuid4())
        def call(raw=False):
            return worker_client.request(ctx, "192.0.2.1", "images.lab.test", 8444, "/localai/health",
                                         run, ident, "GET", raw, source=source, contract="c" * 64)
        with patch.object(worker_client, "HTTPSConnection") as conn, \
                patch.object(worker_client.socket, "create_connection") as dial:
            reply = conn.return_value.getresponse.return_value
            reply.status = 200
            reply.read.return_value = b'{"ready":true}'
            self.assertEqual(call(), {"ready": True})
            dial.assert_called_once_with(("192.0.2.1", 8444), timeout=4, source_address=source)
            ctx.wrap_socket.assert_called_once_with(dial.return_value.__enter__.return_value,
                                                    server_hostname="images.lab.test")
            headers = conn.return_value.request.call_args.kwargs["headers"]
            self.assertEqual((headers["X-LocalAI-Contract"], headers["X-LocalAI-Run"],
                              headers["X-LocalAI-Request"]), ("c" * 64, run, ident))
            for body in (b"[]", b'{"a":1,"a":2}', b" " * 16384 + b"{}"):
                reply.read.return_value = body
                with self.assertRaises((core.Problem, ValueError)):
                    call()
            with self.assertRaises(core.Problem):
                call(raw=True)
            self.assertEqual(conn.return_value.close.call_count, 4)

    def test_read_only_ownership_blocks_missing_or_invalid_records(self):
        root = self.root / "restore/windows"
        root.mkdir(parents=True)
        core.save(root / "enrolled", "paired\n")
        with self.assertRaises(core.Problem):
            worker_client.check_reservations({CARD}, set())
        record = root / "ownership.json"
        record.symlink_to(root / "missing")
        with self.assertRaises(core.Problem):
            list(worker_client.paired_reservations())
        record.unlink()
        row = dict(installation="a" * 24, run="b" * 32, device=CARD)
        for value in ({"active": row, "released": [row["run"]]}, {"active": 1, "released": []},
                      {"active": None, "released": [True]}):
            core.save(record, json.dumps(value))
            with self.assertRaises(core.Problem):
                list(worker_client.paired_reservations())
        core.save(record, json.dumps({"active": row, "released": []}))
        with self.assertRaises(core.Problem):
            worker_client.check_reservations({CARD}, set())
        self.assertEqual(list(worker_client.paired_reservations()), [row])

    def test_profile_rejects_untrusted_destinations(self):
        self.assertEqual(remote.validate(SETTINGS), SETTINGS)
        other = SETTINGS["roles"][IMAGE]
        for key, value in [("host", "127.0.0.1"), ("host", "169.254.169.254"), ("host", "192.168.57.1"),
                           ("host", SETTINGS["guest"]), ("host", "100.100.100.100"), ("host", "100.115.92.1"),
                           ("host", "100.101.102.103"), ("host", "invalid"), ("host", 123), ("device", "all"),
                           ("peer_id", SETTINGS["guest_id"]), ("peer_id", "another-node"), ("peer_id", " "),
                           ("tls_name", other["tls_name"]), ("tls_name", "https://a.b"), ("tls_name", "a..b"),
                           ("tls_name", "127.0.0.1"), ("tls_name", "test.localhost"), ("tls_name", "a.b/path"),
                           ("tls_name", "a.b:8443"), ("port", other["port"]), ("port", 8443.0), ("port", 443),
                           ("model_revision", other["model_revision"]), ("role", IMAGE), ("secret", "bad")]:
            with self.subTest(key=key, value=value), self.assertRaises((core.Problem, ValueError)):
                remote.validate(profile_with(TEXT, **{key: value}))
        for change in ({"version": 2.0}, {"roles": {}}, {"roles": {"alien": other}},
                       {"guest": "192.168.1.1"}, {"guest_id": ""}, {"interface": "eth0"}):
            with self.assertRaises(core.Problem):
                remote.validate({**SETTINGS, **change})

    def test_absent_and_stale_roles_leave_cpu_and_other_worker_available(self):
        p = self.p
        for role, other in [(TEXT, IMAGE), (IMAGE, TEXT)]:
            self.write_profile({**SETTINGS, "roles": {role: SETTINGS["roles"][role]}})
            self.assertIsNone(remote.selector(p, other))
            with self.assertRaises(core.Problem):
                processor.target(p, other)
            with self.assertRaises(core.Problem):
                remote.definition(p, other)
            self.assertEqual(compute.setting(p.cfg, other), compute.choice())
            self.assertEqual(remote.selector(p, role)["destinations"], ["cpu", "gpu"])
        self.write_profile(profile_with(TEXT, model_revision=remote.assets.SPECS["text"]["revision"]))
        self.assertIsNone(remote.selector(p, TEXT))
        self.assertIsNotNone(remote.selector(p, IMAGE))
        self.write_profile(SETTINGS)
        record = p.state / remote.PROFILE
        for change in (dict(installation="a"*24), dict(clients={TEXT: "1"*32, IMAGE: "1"*32})):
            self.write_profile(SETTINGS)
            core.save(record, json.dumps({**core.read_json(record), **change}))
            with self.assertRaises(core.Problem):
                processor.target(p, TEXT)
            self.assertIsNone(remote.selector(p, TEXT))

    def test_two_hosts_have_separate_routes_and_parked_reservations(self):
        p = self.p
        split = dict(host="100.80.10.12", peer_id="nAnotherNode")
        with self.assertRaises(core.Problem):
            remote.validate(profile_with(IMAGE, **split))
        with self.assertRaises(core.Problem):
            remote.validate(profile_with(IMAGE, host=split["host"], device=OTHER))
        self.write_profile(profile_with(IMAGE, device=OTHER, **split))
        for role in (IMAGE, TEXT):
            p.adopt(processor.target(p, role))
        p.private_routes(True)
        http = core.read_json(p.state / "routes/services.yml")["http"]
        for role, card, host, port in ((TEXT, CARD, "100.80.10.11", 8443), (IMAGE, OTHER, split["host"], 8444)):
            self.assertEqual(remote.definition(p, role)["device"], card)
            self.assertEqual(http["services"][role]["loadBalancer"]["servers"],
                             [{"url": f"https://{host}:{port}"}])
        self.assertEqual(remote.reserved(), {CARD, OTHER})
        for device in (CARD, OTHER):
            with self.assertRaises(core.Problem):
                worker_client.check_reservations({device}, remote.reserved(self.root / "dev"))
        self.assertEqual(remote.reserved(p.state), set())
        # Lose an active profile or a local claim and no other installation may take the card.
        core.save(p.manifest, json.dumps(p.cfg))
        (p.state / remote.PROFILE).unlink()
        with self.assertRaises(core.Problem):
            remote.reserved()
        local = {**p.cfg, "compute": {TEXT: compute.choice("cuda", CARD)}}
        core.save(p.manifest, json.dumps(local))
        with self.assertRaises(core.Problem):
            worker_client.check_reservations({CARD}, set())

    def test_other_mode_cannot_claim_parked_endpoint_or_orphaned_credentials(self):
        alt = profile_with(TEXT, device=OTHER)
        other = remote.destinations(alt, {TEXT: "3"*32, IMAGE: "4"*32})
        with self.assertRaises(core.Problem):
            remote.reserved(self.root / "restore", {TEXT: other[TEXT]})
        (self.root / "dev/routes/clients/remote-unreconciled").mkdir(parents=True)
        with self.assertRaises(core.Problem):
            remote.reserved()

    def test_proxy_health_rejects_cross_role_and_unverified_peers(self):
        p = self.p
        p.adopt(processor.target(p, TEXT))
        with patch.object(remote, "check_network") as network, patch.object(probes, "HTTPConnection") as conn:
            stub = conn.return_value
            stub.getresponse.return_value.status = 200
            network.side_effect = core.Problem("Changed peer")
            self.assertFalse(probes.worker_route(p, "172.18.0.1", "text.ai.test", TEXT))
            stub.request.assert_not_called()
            network.side_effect = None
            for role in (TEXT, IMAGE):
                stub.getresponse.return_value.read.return_value = json.dumps({**self.health(TEXT), "role": role})
                self.assertEqual(probes.worker_route(p, "172.18.0.1", "text.ai.test", TEXT), role == TEXT)

    def test_node_and_route_identity_before_connection(self):
        p = self.p
        p.adopt(processor.target(p, TEXT))
        dest = remote.destination(p, TEXT)
        local = dict(ID=dest["guest_id"], TailscaleIPs=[dest["guest"]])
        node = dict(ID=dest["peer_id"], TailscaleIPs=[dest["host"]])
        status = dict(BackendState="Running", Self=local, Peer={"key": node})
        route = dict(dev="tailscale0", prefsrc=dest["guest"], dst=dest["host"])
        with patch.object(remote, "run", side_effect=[json.dumps(status), json.dumps([route])]):
            remote.check_network(dest)
        bad = [dict(BackendState="Stopped"), dict(Self={**local, "ID": "changed"}),
               dict(Self={**local, "TailscaleIPs": []}), dict(Peer={}), dict(Peer={"a": node, "b": node}),
               dict(Peer={"a": {**node, "ID": "reassigned"}}), dict(Peer={"a": {**node, "Expired": True}})]
        with patch.object(worker_client, "request") as call:
            for change in bad:
                with patch.object(remote, "run", return_value=json.dumps({**status, **change})), \
                        self.assertRaises(core.Problem):
                    remote.request(p, TEXT)
            for change in (dict(dev="eth0"), dict(prefsrc="192.168.0.2"), dict(gateway="192.168.0.1"),
                           dict(dst="100.81.11.11")):
                replies = [json.dumps(status), json.dumps([{**route, **change}])]
                with patch.object(remote, "run", side_effect=replies), self.assertRaises(core.Problem):
                    remote.request(p, TEXT)
            call.assert_not_called()

    def test_legacy_pair_is_recovery_only(self):
        record = dict(installation=self.p.cfg["id"], settings=LEGACY, client="2" * 32)
        core.save(self.p.state / remote.PROFILE, json.dumps(record))
        with self.assertRaises(core.Problem):
            processor.target(self.p, TEXT)
        self.p.adopt({**self.p.cfg, "ip": "10.0.2.15", "browser": 17480})
        for role in compute.ROLES:
            self.p.adopt(processor.target(self.p, role))
        self.assertEqual(remote.destination(self.p, IMAGE)["host"], LEGACY["host"])
        with self.assertRaises(core.Problem):
            remote.configure(self.p, self.root / "profile.json")

    def test_legacy_profile_rejects_untrusted_destinations(self):
        self.assertEqual(legacy_vbox.validate(LEGACY), LEGACY)
        for key, value in [("host", "127.0.0.1"), ("host", "169.254.169.254"), ("host", "192.168.57.2"),
                           ("guest", "192.168.50.2/24"), ("device", "all"), ("interface", "lo"),
                           ("image_inference_url", LEGACY["text_inference_url"]),
                           ("unexpected", "secret")]:
            with self.assertRaises((core.Problem, ValueError)):
                legacy_vbox.validate({**LEGACY, key: value})
        for url in ("http://a.b:8443", "https://a.b:8443/route", "https://user:pass@a.b:8443",
                    "https://a.b:8443#bad", "https://a.b:443", "https://a.b:8443?key=abc"):
            with self.assertRaises((core.Problem, ValueError)):
                legacy_vbox.validate({**LEGACY, "text_inference_url": url})

    def test_second_nic_only_on_explicit_direct_network(self):
        replies = [
            '[{"gateway":"10.0.2.2","dev":"enp0s3"}]', "",
            '[{"addr_info":[{"local":"192.168.57.2","scope":"global","prefixlen":24}],"flags":["UP"]}]',
            '[{"dev":"enp0s8","prefsrc":"192.168.57.2"}]']
        with patch.object(legacy_vbox, "run", side_effect=replies):
            legacy_vbox.check_network(LEGACY, ["enp0s3", "enp0s8"])
        for index, bad in enumerate(('[]', 'default via ::1', '[{"addr_info":[]}]',
                                     '[{"dev":"enp0s3","prefsrc":"10.0.2.15"}]')):
            with patch.object(legacy_vbox, "run", side_effect=replies[:index] + [bad]), self.assertRaises(core.Problem):
                legacy_vbox.check_network(LEGACY, ["enp0s3", "enp0s8"])
        with patch.object(legacy_vbox, "run", side_effect=replies), self.assertRaises(core.Problem):
            legacy_vbox.check_network(LEGACY, ["enp0s3", "enp0s8", "enp0s9"])

    def test_shared_gpu_is_limited_to_remote_pair(self):
        p = self.p
        for role in compute.ROLES:
            p.adopt(processor.target(p, role))
        self.assertEqual(remote.reserved(), {CARD})
        self.assertEqual(remote.reserved(p.state), set())
        self.assertFalse(compute.overlays(p.cfg))
        for role in compute.ROLES:
            with self.assertRaises(core.Problem):
                processor.configured(p.cfg, role, "cuda", CARD, "worker")
        with self.assertRaises(core.Problem):
            p.adopt({**p.cfg, "ip": "192.168.57.1"})
        self.write_profile(profile_with(IMAGE, device=OTHER))
        with self.assertRaises(core.Problem):
            remote.definition(p, IMAGE)

    def test_routing_uses_distinct_clients_and_contracts(self):
        p = self.p
        for role in compute.ROLES:
            p.adopt(processor.target(p, role))
        p.private_routes(True)
        http = core.read_json(p.state / "routes/services.yml")["http"]
        for role, host, port in [(TEXT, "text.lab.test", 8443), (IMAGE, "images.lab.test", 8444)]:
            balance = http["services"][role]["loadBalancer"]
            self.assertEqual(balance["servers"], [{"url": f"https://100.80.10.11:{port}"}])
            tls = http["serversTransports"][balance["serversTransport"]]
            self.assertEqual(tls["serverName"], host)
            client = remote.destination(p, role)["client"]
            self.assertIn("remote-" + client, tls["certificates"][0]["keyFile"])
            self.assertNotIn("insecureSkipVerify", tls)
            self.assertEqual(http["routers"][role]["entryPoints"], ["provider"])
            self.assertIn("!PathPrefix", http["routers"][role]["rule"])
            pin = http["middlewares"]["contract-" + role]["headers"]["customRequestHeaders"]
            self.assertEqual(pin["X-LocalAI-Contract"], remote.definition(p, role)["contract"])

    def test_health_is_current_role_and_run_specific(self):
        p = self.p
        p.adopt(processor.target(p, TEXT))
        value = self.health(TEXT)
        for change in ({"ready":False}, {"role":IMAGE}, {"mode":"dev"}, {"processor":"cpu"},
                       {"device":"other"}, {"contract":"x"}, {"sampleMs":0}, {"run":"old"}):
            with self.assertRaises(core.Problem):
                remote.validate_health(p, TEXT, {**value, **change})
        with patch.object(remote, "request", return_value=value):
            alive, details = remote.details(p, TEXT)
            self.assertTrue(alive)
            self.assertIsNone(details["effective"])
            value["lastProof"] = dict(run=value["run"], kind="vision", operations=1, request=str(uuid4()),
                                      atMs=value["sampleMs"])
            self.assertEqual(remote.details(p, TEXT)[1]["effective"], "cuda")
            value["run"] = "b"*32
            self.assertFalse(remote.details(p, TEXT)[1]["proven"])

    def test_standby_health_does_not_change_cpu(self):
        p = self.p
        before = p.cfg
        p.adopt(processor.target(p, TEXT))
        health = self.health(TEXT)
        p.adopt(before)
        with patch.object(remote, "check_network"), patch.object(remote, "request") as call:
            for changed, status in [({}, "ready"), ({"jobs": 1}, "busy"), ({"role": IMAGE}, "incompatible")]:
                call.return_value = {**health, **changed}
                self.assertEqual(remote.standby(p, TEXT), status)
            call.side_effect = ConnectionRefusedError
            self.assertEqual(remote.standby(p, TEXT), "offline")
            self.assertEqual(p.cfg, before)
            self.assertEqual(compute.setting(p.cfg, TEXT), compute.choice())
            self.assertFalse(p.journal.exists())

    def test_full_switch_loop_including_offline_return(self):
        p = self.p
        for name in ("load_definition", "check_prepared", "check_image", "up", "record", "wait_ready"):
            self.enterContext(patch.object(p, name))
        self.enterContext(patch.object(p, "containers", return_value={"traefik":{}}))
        for mod, name in ((processor,"remove_stopped"), (processor,"wait_for"), (compute,"audit_devices"),
                          (remote,"check_network")):
            self.enterContext(patch.object(mod, name))
        self.enterContext(patch.object(processor, "address", return_value="192.0.2.1"))
        candidate = self.enterContext(patch.object(p, "candidate"))
        candidate.return_value.__enter__.return_value = p
        def respond(app, role, path="", *args, **kw):
            data = self.health(role)
            return {"state":"assigned","run":data["run"]} if path else data
        with patch.object(remote,"request",side_effect=respond) as call:
            first = remote.selector(p, IMAGE)["revision"]
            for role, chosen, expected in [(IMAGE,"gpu",(False,True)), (TEXT,"gpu",(True,True)),
                                           (IMAGE,"cpu",(True,False)), (TEXT,"cpu",(False,False))]:
                if chosen == "cpu":
                    call.side_effect = ConnectionRefusedError
                processor.select(p, role, chosen, remote.selector(p, role)["revision"])
                self.assertFalse(p.journal.exists())
                self.assertEqual(tuple(compute.remote(p.cfg, k) for k in compute.ROLES), expected)
                self.assertEqual(job_gate.assignment(p), "remote" if expected[1] else None)
            self.assertFalse(compute.CLAIMS.exists())
            self.assertNotEqual(remote.selector(p, IMAGE)["revision"], first)
            with self.assertRaises(core.Problem) as exc:
                processor.select(p, IMAGE, "gpu", first)
            self.assertEqual(exc.exception.code, 77)

    async def test_stream_fences_text_only(self):
        @localai_jobs.chat_turn
        async def turn():
            async def stream():
                yield "first"
                yield "last"
            return SimpleNamespace(body_iterator=stream())
        response = await turn()
        self.assertEqual(await anext(response.body_iterator), "first")
        with self.assertRaises(core.Problem), job_gate.guard(self.p, TEXT):
            self.fail("text processor changed mid-stream")
        with job_gate.guard(self.p, IMAGE):
            pass
        await response.body_iterator.aclose()
        with job_gate.guard(self.p, TEXT):
            pass

    def test_uncertain_image_blocks_change(self):
        folder = job_gate.prepare(self.p)
        core.save(folder / job_gate.PENDING, "{}")
        with self.assertRaises(core.Problem):
            processor.select(self.p, IMAGE, "gpu", remote.selector(self.p, IMAGE)["revision"])
        self.assertFalse(self.p.journal.exists())


if __name__ == "__main__":
    main()
