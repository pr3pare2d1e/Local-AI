"""Small synthetic fixtures for the model transfer, cache and secret generator."""
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

import model_store as store
import setup as lab


def spec(values, revision="a"):
    return {"revision": revision * 40,
            "files": {name: [len(body), hashlib.sha256(body).hexdigest()]
                      for name, body in values.items()}}


class FakeStore:
    def __init__(self, values):
        self.values = values
        self.reads = []
        self.parts = {}
        self.abort = False
        self.completed = False

    def get_object(self, Bucket, Key):
        self.reads.append(Key)
        data = self.values[Key.split("/")[-1]]
        return {"Body": io.BytesIO(data), "ContentLength": len(data)}

    def create_multipart_upload(self, **kwargs):
        return {"UploadId": "trial"}

    def upload_part(self, PartNumber, Body, **kwargs):
        self.parts[PartNumber] = Body
        return {"ETag": str(PartNumber)}

    def complete_multipart_upload(self, MultipartUpload, **kwargs):
        self.completed = True

    def abort_multipart_upload(self, **kwargs):
        self.abort = True


class StorageTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.files = {"small.gguf": b"model", "mmproj-F16.gguf": b"projector"}
        self.server = FakeStore(dict(self.files))
        mock = patch.object(store, "client", return_value=self.server)
        self.factory = mock.start()
        self.addCleanup(mock.stop)
        if os.name == "nt":
            # The actual volumes use Linux symlinks. Simulate their contents on
            # Windows test accounts without the Create symbolic links privilege.
            pointer = patch.object(Path, "symlink_to",
                                   lambda p, target, **kw: p.write_text(target))
            readlink = patch.object(os, "readlink", lambda p: Path(p).read_text())
            # Windows also treats mode 0444 as a delete prohibition.
            for mock in (pointer, readlink, patch.object(os, "link", shutil.copyfile),
                         patch.object(Path, "chmod")):
                mock.start()
                self.addCleanup(mock.stop)

    def load(self, revision="a", approve=False):
        store.activate(self.root, "text", spec(self.files, revision), "fixture", approve)

    def test_persistent_cache_hit_needs_no_network(self):
        self.load()
        directory = store.current(self.root)
        self.assertEqual(len(self.server.reads), 2)
        self.factory.side_effect = AssertionError("cache hit touched S3")
        self.load()
        self.assertEqual(directory, store.current(self.root))
        self.assertEqual(json.loads((directory / "manifest.json").read_text()), spec(self.files))
        self.assertEqual((directory / "SHA256SUMS").read_text().splitlines()[0].split()[1],
                         "mmproj-F16.gguf")

    def test_mismatched_projector_and_interruption_preserve_working_pair(self):
        self.load()
        original = store.current(self.root)
        self.files["mmproj-F16.gguf"] = b"new model"
        with self.assertRaises(ValueError):
            self.load("b")
        self.assertEqual(original, store.current(self.root))
        self.assertEqual((original / "mmproj-F16.gguf").read_bytes(), b"projector")
        self.server.get_object = lambda **kw: (_ for _ in ()).throw(ConnectionResetError())
        with self.assertRaises(ConnectionResetError):
            self.load("b")
        self.assertEqual(original, store.current(self.root))
        self.assertFalse(list(self.root.glob(".stage-*")))
        with self.assertRaises(ValueError):
            self.load("b", approve=True)

    def test_corrupt_cache_repaired_selectively_then_approved(self):
        self.load()
        original = store.current(self.root)
        damaged = original / "small.gguf"
        damaged.chmod(0o600)
        damaged.write_bytes(b"xxxxx")
        self.factory.side_effect = ConnectionError
        with self.assertRaises(ConnectionError):
            self.load()
        self.factory.side_effect = None
        self.server.reads.clear()
        self.load()
        self.assertEqual(self.server.reads, ["text/" + "a" * 40 + "/small.gguf"])
        self.assertTrue(original.is_dir())
        self.load(approve=True)
        self.assertFalse(original.exists())
        self.assertTrue(store.valid(store.current(self.root), spec(self.files)))

    def test_same_named_projector_replaced_as_one_revision(self):
        self.load()
        self.files["mmproj-F16.gguf"] = b"new"
        self.server.values.update(self.files)
        self.load("b")
        self.assertEqual(self.server.reads[-1], "text/" + "b" * 40 + "/mmproj-F16.gguf")
        self.assertTrue(store.valid(store.current(self.root), spec(self.files, "b")))

    def test_unexpected_pointer_rejected(self):
        (self.root / "current").symlink_to("../untrusted", target_is_directory=True)
        with self.assertRaises(ValueError):
            self.load()
        self.factory.assert_not_called()

    def test_invalid_manifest(self):
        with patch.dict(os.environ, MODEL_TEXT_VARIANT="alternative"), \
                patch.object(store, "MANIFESTS", self.root):
            path = self.root / "alternative.json"
            for files in ({"../outside.gguf": b"x", "mmproj-F16.gguf": b"b"},
                          {"model.gguf": b"x"}, {"bad/name.gguf": b"x", "mmproj-F16.gguf": b"a"}):
                path.write_text(json.dumps(spec(files)))
                with self.assertRaises(ValueError):
                    store.specification("text")

    def test_reject_wrong_destination(self):
        with patch.dict(os.environ, MODEL_REGION="us-east-1"):
            for url in ("http://models:8333", "https://name:pass@host", "https://host?key",
                        "https://models:99999", "https://host/path"):
                with patch.dict(os.environ, MODEL_STORAGE_URL=url), self.assertRaises(ValueError):
                    store.endpoint()

    def test_bounded_multipart_and_abort_on_changed_input(self):
        path = self.root / "small.gguf"
        path.write_bytes(b"model")
        record = spec(self.files)["files"][path.name]
        with patch.object(store, "PART", 2):
            store.upload(self.server, "fixture", "key", path, record)
            self.assertEqual(self.server.parts, {1: b"mo", 2: b"de", 3: b"l"})
            self.assertTrue(self.server.completed)
            path.write_bytes(b"wrong")
            with self.assertRaises(ValueError):
                store.upload(self.server, "fixture", "key", path, record)
            self.assertTrue(self.server.abort)

    @unittest.skipUnless(shutil.which("openssl"), "OpenSSL required")
    def test_scoped_tls_and_read_only_identities(self):
        with patch.object(os, "chown", create=True):
            lab.initialize(self.root, "text.lab.test", "images.lab.test", "fixture")
            with self.assertRaises(ValueError):
                lab.initialize(self.root, "text.lab.test", "images.lab.test", "fixture")
        self.assertEqual({p.name for p in (self.root / "ubuntu").iterdir()}, {"text", "images"})
        authorities = {(self.root / "storage/edge/ca.pem").read_bytes()}
        for role in ("text", "images"):
            folder = self.root / "ubuntu" / role
            self.assertEqual({p.name for p in folder.iterdir()}, {"ca.pem", "client.pem", "client.key"})
            cert = (folder / "ca.pem").read_bytes()
            self.assertEqual(cert, (self.root / role / "ca.pem").read_bytes())
            self.assertNotIn(cert, authorities)
            authorities.add(cert)
        identities = json.loads((self.root / "storage/server/s3.json").read_text())["identities"]
        self.assertEqual(len({row["credentials"][0]["accessKey"] for row in identities}), 3)
        for role in ("text", "image"):
            match = next(item for item in identities if item["name"] == role)
            self.assertEqual(match["actions"], [f"Read:fixture/{role}/*"])


if __name__ == "__main__":
    unittest.main()
