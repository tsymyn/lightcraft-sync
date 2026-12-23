from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
from session import Session
from sync_core import History, Lease, Row


class SessionTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.store = History(root, "catalog", "photos")
        self.engine = Mock(root=root, library=root/"catalog", store=self.store, lease=Lease(root,"local"),
                           rows=[Row("test.dng","No XMP")])
        self.alerts = []
        self.session = Session(self.engine,self.alerts.append)
        self.addCleanup(self.session.close)

    def test_peer_blocks_launch(self):
        peer = Lease(self.engine.root,"remote")
        peer.beat()
        with self.assertRaises(RuntimeError):
            self.session.claim()
        self.assertTrue(peer.path.exists())

    def test_marker_lifetime(self):
        with patch("session.time.sleep"):
            self.session.claim()
        self.assertTrue(self.engine.lease.path.exists())
        self.session.close()
        self.assertFalse(self.engine.lease.path.exists())

    def test_observation_and_removal(self):
        known = {}
        (self.engine.root/"test.dng").touch()
        path = self.engine.root/"test.xmp"
        for data, expected in [(b"a",1),(b"a",0),(b"b",1)]:
            path.write_bytes(data)
            self.assertEqual(self.session.observe(known),expected)
            self.assertEqual(path.read_bytes(),data)
        path.unlink()
        self.session.observe(known)
        self.assertTrue(self.alerts)
        self.assertEqual(len(self.store.versions()),2)
