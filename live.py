"""RSS poller and conservative, evidence-based event reconciliation."""
from dataclasses import asdict, dataclass
from datetime import date
from email.utils import parsedate_to_datetime
from hashlib import sha256
from html import unescape
import json
import re
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit, urlunsplit
from urllib.request import Request, urlopen
import xml.etree.ElementTree as ET

from quorum import assess
from sources import Item

FEEDS = {"lilly": "https://investor.lilly.com/rss/news-releases.xml?items=10",
         "fierce": "https://www.fiercebiotech.com/rss/biotech/xml"}
HOSTS = {"lilly": {"investor.lilly.com", "www.lilly.com"},
         "fierce": {"www.fiercebiotech.com", "fiercebiotech.com"}}


def plain(text):
    return " ".join(unescape(re.sub(r"<[^>]+>", " ", text)).split())


def canonical(url):
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc.lower(), parts.path.rstrip("/"),
                       "&".join(x for x in parts.query.split("&") if x and not x.startswith(("utm_", "trk="))), ""))


@dataclass(frozen=True)
class Article:
    source: str
    guid: str
    url: str
    title: str
    summary: str
    published: str
    via: str
    references: tuple = ()


def read_feed(source, data):
    root = ET.fromstring(data)
    channel = root.find("channel")
    if channel is None:
        raise ValueError("响应不是 RSS channel")
    articles = []
    for node in channel.findall("item"):
        url = canonical((node.findtext("link") or "").strip())
        title = plain(node.findtext("title") or "")
        if not title or urlsplit(url).hostname not in HOSTS[source]:
            continue
        desc = node.findtext("description") or ""
        stamp = node.findtext("pubDate") or node.findtext("{http://purl.org/dc/elements/1.1/}date") or ""
        try:
            day = parsedate_to_datetime(stamp).date().isoformat()
        except (TypeError, ValueError):
            day = stamp[:10] if re.fullmatch(r"\d{4}-\d{2}-\d{2}.*", stamp) else ""
        refs = tuple(canonical(u) for u in re.findall(r'''href=["'](https?://[^"']+)''', desc))
        articles.append(Article(source, node.findtext("guid") or url, url, title,
                                plain(desc), day, "rss", refs))
    return articles


def trial_signature(a):
    text = (a.title + " " + a.summary).lower()
    trials = set(re.findall(r"\b(?:triumph|surmount)[-\s]+\d+\b|\bnct\d{8}\b", text))
    if len(trials) != 1 or not re.search(r"results|topline|readout|head.to.head|\bbests\b", text):
        return None
    if re.search(r"starts|launches|enroll|design|follow.up|subgroup|post.hoc|long.term", a.title.lower()):
        return None
    return re.sub(r"[-\s]", "", trials.pop())


def resolve(db, article):
    matches = set()
    for row in db.execute("SELECT event,payload,source FROM items WHERE event LIKE 'live/%'"):
        other = Article(**json.loads(row["payload"]))
        if article.url == other.url or (article.source, article.guid) == (other.source, other.guid):
            return row["event"]
        if article.source == other.source:
            corrected_title = re.sub(r"^(?:correction|corrected|update)\s*[:–-]\s*", "", article.title, flags=re.I)
            if corrected_title != article.title and (other.url in article.references or
                                                       corrected_title.casefold() == other.title.casefold()):
                matches.add(row["event"])
            continue
        try:
            gap = abs((date.fromisoformat(article.published) - date.fromisoformat(other.published)).days)
        except ValueError:
            continue
        if gap > 3:
            continue
        signature = trial_signature(article)
        if signature and signature == trial_signature(other):
            matches.add(row["event"])
        elif article.title.casefold() == other.title.casefold() and len(article.title.split()) >= 6:
            matches.add(row["event"])
    if len(matches) == 1:
        return matches.pop()
    return "live/" + sha256(article.url.encode()).hexdigest()[:16]


def ingest(db, article, model=None):
    if urlsplit(article.url).scheme != "https" or urlsplit(article.url).hostname not in HOSTS[article.source]:
        raise ValueError("条目主机与来源不符")
    with db:
        db.execute("BEGIN IMMEDIATE")
        event = resolve(db, article)
        payload = json.dumps(asdict(article), ensure_ascii=False)
        db.execute("""CREATE TABLE IF NOT EXISTS article_history(
            source TEXT, guid TEXT, revision INTEGER, payload TEXT, seen_at TEXT DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY(source,guid,revision))""")
        prior = db.execute("SELECT payload,revision FROM article_history WHERE source=? AND guid=? ORDER BY revision DESC LIMIT 1",
                           (article.source, article.guid)).fetchone()
        if not prior or prior["payload"] != payload:
            db.execute("INSERT INTO article_history(source,guid,revision,payload) VALUES(?,?,?,?)",
                       (article.source, article.guid, prior["revision"] + 1 if prior else 1, payload))
        db.execute("""INSERT INTO items(source,guid,event,payload) VALUES(?,?,?,?)
            ON CONFLICT(source,guid) DO UPDATE SET payload=excluded.payload""",
                   (article.source, article.guid, event, payload))
        rows = db.execute("""SELECT payload FROM items WHERE event=?
            ORDER BY (source='lilly') DESC,first_seen DESC,rowid DESC""",
                          (event,)).fetchall()
        evidence = [Article(**json.loads(r[0])) for r in rows]
        primary = evidence[0]
        digest = sha256(json.dumps([primary.source, primary.title, primary.summary,
                                    primary.published], ensure_ascii=False).encode()).hexdigest()
        old = db.execute("SELECT * FROM latest WHERE event=?", (event,)).fetchone()
        if old and old["fingerprint"] == digest:
            return event, old["version"]
        version = old["version"] + 1 if old else 1
        approved = primary.source == "lilly"
        inputs = [Item(a.guid, a.title, event, a.source, "pharma-news", a.summary, a.url) for a in evidence]
        reports = assess(inputs, approved, model)
        title = primary.title
        body = primary.summary
        if primary.via == "rss" and approved:
            # Attribute the issuer's headline; avoid passing RSS descriptions to the public view.
            body = "礼来发布公司公告。请在原文核对披露范围和条件。"
        reports["事实核验"]["source_url"] = primary.url
        reports["事实核验"]["published"] = primary.published
        reports["事实核验"]["acquisition"] = primary.via
        action = reports["反方裁决"]["action"]
        db.execute("INSERT INTO versions VALUES(?,?,?,?,?,?,?,?)",
                   (event, version, digest, title, body, primary.url, action,
                    json.dumps(reports, ensure_ascii=False)))
        db.execute("INSERT INTO inbox VALUES(?,?,?,?)", (event, version, "医药", action))
        return event, version


def poll(db, model=None):
    db.execute("CREATE TABLE IF NOT EXISTS feed_state(source TEXT PRIMARY KEY, etag TEXT, modified TEXT)")
    results = {}
    for source, url in FEEDS.items():
        headers = {"User-Agent": "EventResearchMVP/0.2 (RSS reader)", "Accept": "application/rss+xml, application/xml"}
        state = db.execute("SELECT etag,modified FROM feed_state WHERE source=?", (source,)).fetchone()
        if state:
            headers.update({k: v for k, v in zip(("If-None-Match", "If-Modified-Since"), state) if v})
        try:
            with urlopen(Request(url, headers=headers), timeout=20) as response:
                data = response.read(4_000_001)
                if len(data) > 4_000_000:
                    raise ValueError("RSS 超过读取上限")
                articles = read_feed(source, data)
                validators = (response.headers.get("ETag"), response.headers.get("Last-Modified"))
            for article in reversed(articles):
                ingest(db, article, model)
            with db:
                db.execute("INSERT OR REPLACE INTO feed_state VALUES(?,?,?)", (source, *validators))
            results[source] = {"items": len(articles)}
        except HTTPError as err:
            results[source] = {"unchanged": True} if err.code == 304 else {"error": f"HTTP {err.code}"}
        except (URLError, OSError, ValueError, ET.ParseError) as err:
            results[source] = {"error": str(err)}
    return results
