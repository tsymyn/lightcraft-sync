"""Optional installed-CLI test. Only newly created temporary catalogs and photo copies."""
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from sync_core import Sync, cli_run, fingerprint


@unittest.skipUnless(os.environ.get("LC_SAMPLE") and os.environ.get("LC_CLI"), "requires a public sample and LightCraft CLI")
class Integration(unittest.TestCase):
    def test_roundtrip(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder).resolve()
            photos = base / "Photos"
            photos.mkdir()
            source = photos / "example.dng"
            shutil.copyfile(os.environ["LC_SAMPLE"], source)
            cli = Path(os.environ["LC_CLI"])
            first, second = base / "Library A", base / "Library B"
            def command(library, name, **params):
                return cli_run(cli, library, [(name,params)])[0]
            command(first,"library.import",paths=[str(source)])
            command(first,"photo.saveMetadataToFile",ids=[1])
            command(second,"library.import",paths=[str(source)])
            sync = Sync(cli,first,photos,base/"support")
            def scan(want):
                before = fingerprint(first)
                result = sync.scan()
                self.assertEqual(fingerprint(first),before)
                self.assertEqual([(r.status,r.photo) for r in result],[(want,"example.dng")])
                return result
            scan("Matched")
            def remote(rating):
                command(second,"photo.rate",rating=rating,ids=[1])
                command(second,"develop.set",control="light.exposure",value=rating/2,ids=[1])
                command(second,"photo.saveMetadataToFile",ids=[1])
            remote(4)
            file = photos/"example.xmp"
            content = file.read_bytes()
            sync.apply(scan("Incoming"))
            self.assertEqual(file.read_bytes(),content)
            self.assertEqual(command(first,"photo.inspect",id=1)["rating"],4)
            self.assertEqual(command(first,"develop.get",id=1)["light"]["exposure"],2)
            scan("Matched")
            command(first,"photo.rate",rating=5,ids=[1])
            scan("Local edits")
            remote(3)
            conflict = scan("Conflict")
            with self.assertRaises(ValueError):
                sync.apply(conflict)
            self.assertEqual(command(first,"photo.inspect",id=1)["rating"],5)
            sync.apply(conflict,reviewed=True)
            self.assertEqual(command(first,"photo.inspect",id=1)["rating"],3)
            self.assertEqual(len(sync.store.versions()),3)
            scan("Matched")
            remote(2)
            rows = scan("Incoming")
            remote(1)
            with self.assertRaises(RuntimeError):
                sync.apply(rows)
            self.assertEqual(command(first,"photo.inspect",id=1)["rating"],3)
            file.unlink()
            scan("Missing")
