"""Run the pinned loader against a private 302 fixture in a networkless container.

Run as root from the verified Linux tree. The disposable process has neither
production data nor a route to the network. The fixture stands in only for the
initial remote response. A request for its Location is a test failure.
"""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys


def exercise():
    import asyncio
    import secrets
    from unittest.mock import patch
    import aiohttp
    from aiohttp import web
    from aiohttp.test_utils import TestServer

    settings = json.loads(Path("/opt/localai/defaults.json").read_text())
    os.environ["WEBUI_SECRET_KEY"] = secrets.token_urlsafe(48)
    Path("/tmp/test-data").mkdir(exist_ok=True)
    for key in ("ENABLE_LOCAL_WEB_FETCH", "AIOHTTP_CLIENT_ALLOW_REDIRECTS"):
        assert settings[key] is False
        os.environ[key] = "false"
    from open_webui.retrieval.web import utils

    async def check():
        assert not utils.AIOHTTP_CLIENT_ALLOW_REDIRECTS
        assert not utils.ENABLE_LOCAL_WEB_FETCH
        seen, routes = [], []
        public = "https://example.test/document"

        async def fixture(request):
            routes.append(request.path)
            if request.path == "/first":
                return web.Response(status=302, headers={"Location": str(server.make_url("/private"))})
            return web.Response(text="Private endpoint contacted")

        app = web.Application()
        app.router.add_get("/{name}", fixture)
        client = aiohttp.ClientSession
        async with TestServer(app, host="127.0.0.1") as server:
            async with client(trust_env=False) as origin:
                async def first_response(request, next_handler):
                    seen.append(str(request.url))
                    if str(request.url) == public:
                        response = await origin.get(server.make_url("/first"), allow_redirects=False)
                        assert response.status == 302
                        assert response.headers["Location"] == str(server.make_url("/private"))
                        return response
                    raise AssertionError("The loader attempted a second request")

                def with_fixture(**kwargs):
                    assert isinstance(kwargs["connector"], utils._SSRFSafeConnector)
                    return client(middlewares=(first_response,), **kwargs)

                loader = utils.SafeWebBaseLoader([public])
                assert loader.requests_kwargs["allow_redirects"] is False
                with patch.object(aiohttp, "ClientSession", with_fixture):
                    body = await loader._fetch(public, retries=1)
                assert "Private endpoint" not in body
                assert seen == [public] and routes == ["/first"]

                # A direct connection to the same target must also be denied.
                async with utils.get_ssrf_safe_session(trust_env=False) as guarded:
                    try:
                        await guarded.get(server.make_url("/private"))
                    except ValueError:
                        pass
                    else:
                        raise AssertionError("Private fetch was not refused")
                assert routes == ["/first"]
                print("Real 302 received once, zero redirected requests, direct private request refused")

    asyncio.run(check())


def launch(mode):
    sys.path[:0] = [str(Path(__file__).resolve().parents[2] / "scripts/lib"), str(Path(__file__).resolve().parent)]
    import lab
    from project import Project
    app = Project(mode).existing()
    lab.guard(app)
    image = app.containers()["open-webui"]["Image"]
    result = subprocess.run(
        ["docker", "run", "--rm", "--pull=never", "--network=none", "--cap-drop=ALL",
         "--security-opt=no-new-privileges", "--env", "OFFLINE_MODE=true",
         "--env", "HF_HUB_OFFLINE=1", "--env", "DATA_DIR=/tmp/test-data",
         "--entrypoint", "python", "-i", image, "-", "--inside"],
        input=Path(__file__).read_bytes(), timeout=360,
    )
    return result.returncode


if __name__ == "__main__":
    if sys.argv[1:] == ["--inside"] and Path("/.dockerenv").exists():
        exercise()
    else:
        parser = argparse.ArgumentParser()
        parser.add_argument("--mode", choices=("dev", "deploy", "restore"), required=True)
        sys.exit(launch(parser.parse_args().mode))
