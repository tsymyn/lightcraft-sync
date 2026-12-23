import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sync_core import History, Lease, Row, Sync, decide, sidecar, digest


class Tests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.store = History(self.root, "A", "photos")

    def test_only_external_change_is_automatic(self):
        row = Row("a.dng", "", 1,"a.xmp","new","initial","other")
        self.assertEqual(decide(None,row),"Review")
        self.assertEqual(decide(("a.xmp","old","initial"),row),"Incoming")
        self.assertEqual(decide(("a.xmp","old","changed"),row),"Conflict")
        self.assertEqual(decide(("a.xmp","new","changed"),row),"Local edits")
        self.assertEqual(decide(("b.xmp","old","initial"),row),"Conflict")
        row.after = row.before
        self.assertEqual(decide(None,row),"Matched")

    def test_archive_and_export(self):
        for value in (b"first",b"second",b"second",b"first"):
            self.store.remember("file.xmp",value)
        entries = self.store.versions()
        self.assertEqual(len(entries),3)
        dest = self.root/"export.xmp"
        self.store.export(entries[1][2],dest)
        self.assertEqual(dest.read_bytes(),b"second")
        with self.assertRaises(FileExistsError):
            self.store.export(entries[0][2],dest)

    def test_lease(self):
        a,b = Lease(self.root,"A"), Lease(self.root,"B")
        a.beat()
        with self.assertRaises(RuntimeError):
            b.check()
        b.release()
        self.assertTrue(a.path.exists())
        with patch("sync_core.time.time",return_value=9999999999):
            b.check()
        a.release()
        b.check()

    def test_corrupt_marker(self):
        a = Lease(self.root,"A")
        a.beat()
        a.path.write_text("{")
        with self.assertRaises(RuntimeError):
            Lease(self.root,"B").check()

    def test_name_collision(self):
        for f in ["sample.NEF","sample.dng","sample.xmp"]:
            (self.root/f).touch()
        with self.assertRaises(ValueError):
            sidecar(self.root/"sample.NEF")

    def test_changed_during_review(self):
        cli = self.root/"cli"
        cli.touch()
        library = self.root/"catalog"
        library.mkdir()
        (library/"catalog.snap").touch()
        photos = self.root/"photos"
        photos.mkdir()
        (photos/"a.dng").touch()
        (photos/"a.xmp").write_bytes(b"later")
        engine = Sync(cli,library,photos,self.root)
        row = Row("a.dng","Incoming",1,"a.xmp",digest(b"before"))
        with self.assertRaises(RuntimeError):
            engine.verify_files([row])
        with self.assertRaises(ValueError):
            engine.apply([row])
