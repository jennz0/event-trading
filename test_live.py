from contextlib import closing
from dataclasses import replace
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from xml.sax.saxutils import escape

from app import audit, connect, inbox, public_view, stats
from live import Article, ingest, poll, read_feed

DATA = Path(__file__).parent / "fixtures/verified-december.json"


class LiveTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = connect(Path(tmp.name) / "news.db")
        self.addCleanup(self.db.close)
        self.articles = [Article(**r, via="web-verified") for r in json.loads(DATA.read_text())]

    def test_two_publishers_and_correction(self):
        recent, primary, press = self.articles
        for a in self.articles * 2:
            ingest(self.db, a)
        self.assertEqual(stats(self.db), dict(items=3, latest=2, versions=2, inbox=2))
        self.assertIn("fierce", audit(self.db))
        self.assertTrue(all(len(m["assessment"]) == 4 for m in inbox(self.db)))
        correction = replace(recent, summary="模拟更正，仅供测试")
        key, version = ingest(self.db, correction)
        self.assertEqual(version, 2)
        self.assertEqual(ingest(self.db, correction), (key, 2))
        self.assertEqual([m["version"] for m in inbox(self.db) if m["event_id"] == key], [1, 2])
        for email in (False, True):
            html = public_view(self.db, email)
            self.assertIn("模拟更正", html)
            self.assertNotIn(recent.summary, html)
        old = self.db.execute("SELECT body FROM versions WHERE event=? AND version=1", (key,)).fetchone()
        self.assertEqual(old[0], recent.summary)

    def test_media_first_and_different_trial(self):
        _, primary, press = self.articles
        key, _ = ingest(self.db, press)
        self.assertNotIn(press.title, public_view(self.db))
        self.assertEqual(ingest(self.db, primary), (key, 2))
        other = replace(press, title="Other results", url=press.url + "-other",
                        guid="different", summary="TRIUMPH-4 topline results")
        self.assertNotEqual(ingest(self.db, other)[0], key)

    def test_network_and_validators(self):
        a = self.articles[0]
        rss = f"<rss><channel><item><guid>x</guid><link>{a.url}</link><title>{escape(a.title)}</title><pubDate>Thu, 31 Dec 2026 12:00:00 GMT</pubDate></item></channel></rss>".encode()
        self.assertEqual(read_feed("lilly", rss)[0].published, a.published)
        response = io.BytesIO(rss)
        response.headers = {"ETag": "abc"}
        err = HTTPError("", 403, "denied", {}, None)
        unchanged = HTTPError("", 304, "unchanged", {}, None)
        with patch("live.urlopen", side_effect=[response, err, unchanged, err]) as get:
            self.assertEqual(poll(self.db), {"lilly": {"items": 1}, "fierce": {"error": "HTTP 403"}})
            self.assertTrue(poll(self.db)["lilly"]["unchanged"])
            self.assertEqual(get.call_args_list[2].args[0].get_header("If-none-match"), "abc")
