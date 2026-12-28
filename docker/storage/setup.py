"""Generate lab-only TLS identities and S3 keys once. The issuer keys stay on tmpfs."""
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import tempfile

from model_store import bucket_name


def openssl(*args):
    subprocess.run(["openssl", *map(str, args)], check=True, stdout=subprocess.DEVNULL)


def issue(root, label, requests):
    with tempfile.TemporaryDirectory() as folder:
        work = Path(folder)
        issuer, private = work / "ca.pem", work / "ca.key"
        config = work / "issuer.cnf"
        config.write_text("[req]\ndistinguished_name=dn\nx509_extensions=issuer\n"
                          "[dn]\n[issuer]\nbasicConstraints=critical,CA:TRUE,pathlen:0\n"
                          "keyUsage=critical,keyCertSign,cRLSign\nsubjectKeyIdentifier=hash\n")
        openssl("req", "-new", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256",
                "-nodes", "-x509", "-sha256", "-days", "730", "-subj", f"/CN=LocalAI {label}",
                "-config", config, "-keyout", private, "-out", issuer)
        for directory, common_name, usage in requests:
            target = root / directory
            target.mkdir(parents=True)
            stem = "client" if usage == "clientAuth" else "server"
            csr, ext = work / "subject.csr", work / "ext.cnf"
            cert, key = target / (stem + ".pem"), target / (stem + ".key")
            openssl("req", "-new", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256",
                    "-nodes", "-subj", f"/CN={common_name}", "-keyout", key, "-out", csr)
            san = f"{common_name}-{target.name}" if stem == "client" else common_name
            ext.write_text("basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature\n"
                           f"extendedKeyUsage={usage}\nsubjectAltName=DNS:{san}\n")
            openssl("x509", "-req", "-in", csr, "-CA", issuer, "-CAkey", private,
                    "-set_serial", "0x" + secrets.token_hex(16), "-days", "365", "-sha256",
                    "-extfile", ext, "-out", cert)
            openssl("verify", "-CAfile", issuer, "-purpose", "sslclient" if stem == "client"
                    else "sslserver", "-verify_hostname", san, cert)
            shutil.copyfile(issuer, target / "ca.pem")


def make_storage(root, bucket):
    # The static identities use SeaweedFS 4.59 prefix wildcards. The signer
    # for bucket creation and multipart upload is never mounted by a loader.
    identities = []
    for role in ("seed", "text", "image"):
        directory = root / role
        directory.mkdir()
        identity = {"accessKey": secrets.token_hex(10), "secretKey": secrets.token_hex(20)}
        actions = [f"Admin:{bucket}"] if role == "seed" else [f"Read:{bucket}/{role}/*"]
        identities.append({"name": role, "credentials": [identity], "actions": actions})
        (directory / "key.json").write_text(json.dumps(identity))
        shutil.copyfile(root / "edge/ca.pem", directory / "ca.pem")
    (root / "server").mkdir()
    (root / "server/s3.json").write_text(json.dumps({"identities": identities}))


def initialize(root, text, images, bucket):
    if root.is_symlink() or any(root.iterdir()):
        raise ValueError("GPU_SECRETS must be an existing empty private directory")
    for host in (text, images):
        if (len(host) > 63 or "." not in host or not host[-1:].isalpha()
                or not all(re.fullmatch("[a-z0-9](?:[a-z0-9-]*[a-z0-9])?", part)
                           for part in host.split("."))):
            raise ValueError("Use a lower-case DNS hostname for each gateway")
    if text == images:
        raise ValueError("Each inference gateway needs its own host name")
    for role, host in (("text", text), ("images", images)):
        issue(root, "inference-" + role, [(role, host, "serverAuth"),
                                         ("ubuntu/" + role, "localai-ubuntu", "clientAuth")])
    issue(root, "storage", [("storage/edge", "models", "serverAuth")])
    make_storage(root / "storage", bucket)
    if os.name == "posix":
        for directory in ("text", "images", "storage"):
            # Chown children first. Setup has CHOWN but no DAC override.
            top = root / directory
            for path in sorted(top.rglob("*"), reverse=True) + [top]:
                os.chown(path, 10001, 10001)


if __name__ == "__main__":
    os.umask(0o077)
    initialize(Path("/out"), os.environ["TEXT_HOST"], os.environ["IMAGES_HOST"], bucket_name())
    print("Created separate inference and storage credentials. Copy only ubuntu/ to the guest.")
