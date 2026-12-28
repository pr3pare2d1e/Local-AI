"""Set upstream defaults at startup. Never pass owner credentials in a Compose environment."""
import json
import os
from pathlib import Path

HERE = Path(__file__).parent
PRIVATE = Path("/run/localai")


def workflow(name):
    return json.dumps(json.loads((HERE / "workflows" / (name + ".json")).read_text()), separators=(",", ":"))


def main():
    auth = PRIVATE / "bootstrap"
    data = Path("/app/backend/data")
    if not auth.is_file() and (not (data / ".installation").is_file() or not (data / "webui.db").is_file()):
        raise SystemExit("Existing chat database is required. Restore the matching volume.")
    settings = json.loads((HERE / "defaults.json").read_text())
    for key, val in settings.items():
        os.environ[key] = val if isinstance(val, str) else json.dumps(val, separators=(",", ":"))
    os.environ["WEBUI_SECRET_KEY"] = (PRIVATE / "key").read_text().strip()
    if not os.environ["WEBUI_SECRET_KEY"]:
        raise SystemExit("Empty key")
    if auth.is_file():
        os.environ.update(WEBUI_ADMIN_EMAIL="owner@localai.test", WEBUI_ADMIN_NAME="Owner",
                          WEBUI_ADMIN_PASSWORD=auth.read_text())
    os.environ["ENABLE_WEB_SEARCH"] = os.environ["LOCALAI_SEARCH"]
    os.environ["ENABLE_IMAGE_EDIT"] = os.environ["ENABLE_IMAGE_GENERATION"] = os.environ["LOCALAI_IMAGES"]
    for prefix, kind in [("COMFYUI", "generate"), ("IMAGES_EDIT_COMFYUI", "edit")]:
        os.environ[prefix + "_WORKFLOW"] = workflow(kind)
        os.environ[prefix + "_WORKFLOW_NODES"] = workflow(kind + ".nodes")
    os.execv("/bin/bash", ["bash", "/app/backend/start.sh"])


if __name__ == "__main__":
    main()
