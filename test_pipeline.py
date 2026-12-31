import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from app import audit, connect, inbox, public_view, replay


class ReplayTests(unittest.TestCase):
    def test_offline_journeys(self):
        with tempfile.TemporaryDirectory() as folder, closing(connect(Path(folder) / "events.db")) as db:
            expected = dict(inbox=3, items=4, latest=2, versions=2)
            self.assertEqual(replay(db), expected)
            self.assertEqual(replay(db), expected)
            self.assertEqual({(m["test_recipient"], m["kind"]) for m in inbox(db)},
                             {("军工", "watch"), ("能源", "watch"), ("审核", "hold")})
            self.assertTrue(all(len(m["assessment"]) == 4 and not m["executable"] for m in inbox(db)))
            self.assertIn("黄仁勋", audit(db))
            for with_control in (False, True):
                replay(db, with_control)
                for email in (False, True):
                    html = public_view(db, email)
                    self.assertNotIn("古巴", html)
                    self.assertNotIn("黄仁勋", html)
                    self.assertEqual("23.7%" in html, with_control)
                    self.assertEqual("暂无可发布事件" in html, not with_control)


if __name__ == "__main__":
    unittest.main()
