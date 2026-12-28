"""Exercise the real Traefik image in a disposable network namespace, with two synthetic peers."""
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import ssl
import subprocess
import sys
import tempfile
from threading import Thread
import time


def peers():
    """Runs as an unprivileged process sharing only the disposable proxy's loopback."""
    class Echo(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            client = self.connection.getpeercert()
            assert (("commonName", "localai-ubuntu"),) in client["subject"]
            body = self.rfile.read(int(self.headers["Content-Length"]))
            if self.headers.get_all("X-LocalAI-Contract") != [self.server.pin]:
                self.send_error(403)
                return
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Role", self.server.role)
            self.end_headers()
            self.wfile.write(body)

    for role, port in (("text", 8443), ("images", 8444)):
        root = Path("/peers") / role
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(root / "server.pem", root / "server.key")
        ctx.load_verify_locations(root / "ca.pem")
        ctx.verify_mode = ssl.CERT_REQUIRED
        server = ThreadingHTTPServer(("127.0.0.1", port), Echo)
        server.pin, server.role = (root / "contract").read_text(), role
        server.socket = ctx.wrap_socket(server.socket, server_side=True)
        Thread(target=server.serve_forever, daemon=True).start()
    for role, path in (("text", "/v1/chat/completions"), ("images", "/upload/image")):
        for port, route, expected in ((8080, path, 404), (8081, "/localai/drain", 404),
                                      (8081, "/localai/assigned", 404), (8081, path, 200)):
            conn = HTTPConnection("127.0.0.1", port, timeout=6)
            body = b"test" * 524288 if expected == 200 else b""
            conn.request("POST", route, body, {"Host": role + ".ai.test", "X-LocalAI-Contract": "spoof"})
            response = conn.getresponse()
            result = response.read()
            assert response.status == expected, (role, port, path, response.status)
            if expected == 200:
                assert response.getheader("X-Role") == role and result == body
            conn.close()
    print("Verified two mTLS routes, 2 MiB transfers, pinned contracts, browser and control isolation.")


def trial(tmp, image):
    from unittest.mock import patch
    root = Path(__file__).resolve().parents[2]
    sys.path[:0] = [str(root / "scripts/lib"), str(root / "docker/storage")]
    from setup import issue
    import remote
    import processor
    import compute
    from core import SERVICES, read_json, run, save
    from project import Project

    pair = read_json(root / "docker/gpu/ubuntu.example.json")
    for role in compute.ROLES:
        suffix = compute.SUFFIX[role]
        host = pair["roles"][role]["tls_name"]
        issue(tmp, "test-" + suffix, [("peers/" + suffix, host, "serverAuth"),
                                      ("ubuntu/" + suffix, "localai-ubuntu", "clientAuth")])
    path = tmp / "ubuntu/profile.json"
    save(path, json.dumps(pair))
    app = Project("deploy")
    app.state, app.release = tmp / "deploy", root
    routes = app.state / "routes"
    routes.mkdir(parents=True)
    routes.chmod(0o755)
    app.adopt(dict(id="d"*24, mode="deploy", project=app.name, source="/opt/test", port=18080,
                   ip="127.0.0.1", browser=18080, services=list(SERVICES), model="alternative"))
    with (patch.object(remote, "BASE", tmp), patch.object(remote.worker_client, "BASE", tmp),
          patch.object(compute, "BASE", tmp), patch.object(compute, "CLAIMS", tmp / "claims"),
          patch.object(remote, "check_network") as network):
        remote.configure(app, path)
        assert network.call_count == 2
        before = (app.state / remote.PROFILE).read_bytes()
        folder = path.parent
        # Swapping otherwise valid role credentials must fail before publishing any settings.
        (folder / "text").rename(folder / "hold")
        (folder / "images").rename(folder / "text")
        (folder / "hold").rename(folder / "images")
        from core import Problem
        try:
            remote.configure(app, path)
        except Problem:
            assert (app.state / remote.PROFILE).read_bytes() == before
        else:
            raise AssertionError("Accepted swapped TLS clients")
        print("Verified independent role CAs and rejection of swapped clients")
    for role in compute.ROLES:
        app.adopt(processor.target(app, role))
        dest = tmp / "peers" / compute.SUFFIX[role] / "contract"
        save(dest, remote.definition(app, role)["contract"])
    app.private_routes(True)
    config = routes / "services.yml"
    host = pair["roles"]["llama-cpp"]["host"]
    assert config.read_text().count(host) == 2
    save(config, config.read_text().replace(host, "127.0.0.1"), 0o644)
    for f in [tmp / "peers", *(tmp / "peers").rglob("*")]:
        os.chown(f, 10001, 10001)
    flags = ["--pull", "never", "--rm", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
             "--log-driver", "none", "--memory", "128m", "--cpus", "1", "--read-only",
             "--label", "com.docker.compose.project=localai-route-test",
             "--label", "com.docker.compose.service=fixture"]
    proxy = re.search(r"traefik@sha256:[a-f0-9]{64}", (root / "docker/docker-compose.yml").read_text())[0]
    instance = run("docker", "run", *flags, "--network", "none", "--user", "65532:65532", "-d",
                   "-v", f"{root}/docker/traefik/traefik.yml:/etc/traefik/traefik.yml:ro",
                   "-v", f"{routes}:/etc/traefik/dynamic:ro", proxy, "--configFile=/etc/traefik/traefik.yml")
    assert re.fullmatch("[a-f0-9]{64}", instance)
    try:
        for _ in range(20):
            if run("docker", "exec", instance, "traefik", "healthcheck", "--ping",
                   "--ping.entrypoint=health", "--entrypoints.health.address=:8090", optional=True) is not None:
                break
            time.sleep(0.5)
        result = subprocess.run(["docker", "run", *flags, "-i", "--network", "container:" + instance,
                                 "--user", "10001:10001", "-v", f"{tmp}/peers:/peers:ro",
                                 "--entrypoint", "python", image, "-IB", "-", "peer"],
                                input=Path(__file__).read_bytes(), stdout=subprocess.PIPE, check=True, timeout=60)
        assert result.stdout.startswith(b"Verified two mTLS routes")
        print(result.stdout.decode().strip())
    finally:
        run("docker", "stop", instance)


if __name__ == "__main__":
    if len(sys.argv) != 2 or not __debug__:
        raise SystemExit("Supply a verified local ComfyUI image ID")
    if sys.argv[1] == "peer" and os.geteuid() == 10001:
        peers()
    elif os.geteuid() == 0 and re.fullmatch("sha256:[a-f0-9]{64}", sys.argv[1]):
        os.umask(0o077)
        with tempfile.TemporaryDirectory() as work:
            trial(Path(work), sys.argv[1])
    else:
        raise SystemExit("Run with sudo inside the guest and supply a local image ID")
