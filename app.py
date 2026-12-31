"""Offline first event-trading vertical slice. Python 3.9+ standard library."""
import argparse
from collections import defaultdict
from contextlib import closing
import hashlib
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sqlite3
from urllib.parse import urlsplit

from live import Article, ingest, poll
from quorum import assess
from sources import collect

ROOT = Path(__file__).resolve().parent
DB = ROOT / ".local/events.sqlite3"
SCHEMA = """
CREATE TABLE IF NOT EXISTS items(
  source TEXT, guid TEXT, event TEXT, payload TEXT, first_seen TEXT DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY(source,guid));
CREATE TABLE IF NOT EXISTS versions(
  event TEXT, version INTEGER, fingerprint TEXT, title TEXT, body TEXT, url TEXT,
  action TEXT, reports TEXT, PRIMARY KEY(event,version));
CREATE TABLE IF NOT EXISTS inbox(
  event TEXT, version INTEGER, recipient TEXT, kind TEXT,
  PRIMARY KEY(event,version,recipient));
CREATE VIEW IF NOT EXISTS latest AS SELECT v.* FROM versions v WHERE NOT EXISTS
 (SELECT 1 FROM versions n WHERE n.event=v.event AND n.version>v.version);
"""
def encode(x):
    return json.dumps(x, ensure_ascii=False, sort_keys=True)


def connect(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=30)
    db.row_factory = sqlite3.Row
    db.executescript(SCHEMA)
    return db


def replay(db, control=False, model=None):
    feeds = ["replay"] + (["control"] if control else [])
    groups = defaultdict(list)
    for feed in feeds:
        for item in collect(ROOT / f"fixtures/{feed}.xml"):
            groups[(feed, item.claim)].append(item)
    for (feed, claim), items in groups.items():
        key = f"demo/{claim}"
        first = items[0]
        # Mirrors do not change the editorial version. The first item is the
        # canonical fixture; differing independent evidence triggers re-review.
        basis = [vars(first), sorted({(i.origin, i.body, i.url) for i in items}), model]
        fingerprint = hashlib.sha256(encode(basis).encode()).hexdigest()
        with db:
            db.execute("BEGIN IMMEDIATE")
            for item in items:
                db.execute("INSERT OR IGNORE INTO items(source,guid,event,payload) VALUES(?,?,?,?)",
                           (feed, item.guid, key, encode(vars(item))))
            previous = db.execute("SELECT * FROM latest WHERE event=?", (key,)).fetchone()
            if previous and previous["fingerprint"] == fingerprint:
                continue
            approved = feed == "control" and claim == "triumph4-topline-20251211"
            reports = assess(items, approved, model)
            version = previous["version"] + 1 if previous else 1
            action = reports["反方裁决"]["action"]
            db.execute("INSERT INTO versions VALUES(?,?,?,?,?,?,?,?)",
                       (key, version, fingerprint, first.title, first.body, first.url,
                        action, encode(reports)))
            # Review-only messages have a separate destination from trading signals.
            recipients = ["审核"] if action == "hold" else reports["行业传导"]["sectors"]
            for target in recipients:
                db.execute("INSERT INTO inbox VALUES(?,?,?,?)", (key, version, target, action))
    return stats(db)


def stats(db):
    return {k: db.execute("SELECT COUNT(*) FROM " + k).fetchone()[0]
            for k in ("items", "latest", "versions", "inbox")}


def inbox(db):
    rows = db.execute("""SELECT i.*,v.reports,v.title,v.url FROM inbox i JOIN versions v
                         USING(event,version) ORDER BY i.event,i.version,i.recipient""")
    return [dict(event_id=r["event"], title=r["title"], source_url=r["url"], version=r["version"], test_recipient=r["recipient"],
                 kind=r["kind"], assessment=json.loads(r["reports"]), executable=False)
            for r in rows]


def page(title, content):
    return f"""<!doctype html><html lang="zh"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{title}</title>
<style>body{{max-width:850px;margin:4vh auto;padding:1rem;font:17px/1.6 system-ui;color:#152c38;background:#f6f8f7}}
h1{{line-height:1.2}}article{{background:white;padding:1rem 1.4rem;border:1px solid #cbd7d3;border-radius:8px;margin:1rem 0}}
small{{color:#48615c}}a{{color:#00665b}}pre{{white-space:pre-wrap;overflow-wrap:anywhere}}</style>
<h1>{title}</h1>{content}</html>"""


def public_view(db, email=False):
    rows = db.execute("SELECT * FROM latest WHERE action='publish' ORDER BY json_extract(reports, '$.事实核验.published') DESC,event").fetchall()
    def label(r):
        if r["event"].startswith("demo/"):
            return "历史回放"
        fact = json.loads(r["reports"])["事实核验"]
        method = "RSS" if fact["acquisition"] == "rss" else "原文核验"
        return f'{escape(fact["published"])} · {method} · v{r["version"]}'
    cards = "".join(f'<article><small>{label(r)} · 医药</small><h2>{escape(r["title"])}</h2>'
                    f'<p>{escape(r["body"])}</p><a href="{escape(r["url"], quote=True)}">公司公告</a></article>'
                    for r in rows)
    if not cards:
        cards = "<p>本次回放暂无可发布事件。</p>"
    title = "事件简报 · 邮件预览" if email else "订阅者 Dashboard"
    return page(title, '<small>本地测试 · 仅展示获准发布的事件</small>' + cards)


def audit(db):
    content = '<nav><a href="/">订阅者页面</a> · <a href="/email">邮件预览</a> · <a href="/inbox">测试收件箱 JSON</a></nav>'
    for r in db.execute("SELECT * FROM latest ORDER BY event"):
        n = db.execute("SELECT COUNT(*) FROM items WHERE event=?", (r["event"],)).fetchone()[0]
        reports = json.loads(r["reports"])
        detail = "".join("<details><summary>" + role + "</summary><pre>" +
                         escape(json.dumps(reports[role], ensure_ascii=False, indent=2)) +
                         "</pre></details>" for role in ("事实核验","行业传导","反转评估","反方裁决"))
        content += (f'<article><small>{escape(r["event"])} · v{r["version"]} · {n} 条采集记录</small>'
                    f'<h2>{escape(r["title"])}</h2><p>{escape(r["action"])}</p>{detail}</article>')
        if r["event"].startswith("live/"):
            records = db.execute("SELECT source,payload FROM items WHERE event=?", (r["event"],))
            for source, payload in records:
                item = json.loads(payload)
                content += f'<p>{escape(source)} · <a href="{escape(item["url"], quote=True)}">{escape(item["title"])}</a></p>'
    return page("内部审核 · 新闻事件", content)


def serve(path, port):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            route = urlsplit(self.path).path
            with closing(connect(path)) as db:
                views = {"/": lambda: public_view(db), "/email": lambda: public_view(db, True),
                         "/audit": lambda: audit(db), "/inbox": lambda: encode(inbox(db))}
                if route not in views:
                    self.send_error(404)
                    return
                payload = views[route]().encode()
            self.send_response(200)
            mime = "application/json" if route == "/inbox" else "text/html"
            self.send_header("Content-Type", mime + "; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
    with ThreadingHTTPServer(("127.0.0.1", port), Handler) as server:
        print(f"内部审核 http://127.0.0.1:{port}/audit", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("command", choices=["replay", "serve", "collect", "import-verified"])
    cli.add_argument("--records", type=Path, help="已核验原文的本地 JSON 记录")
    cli.add_argument("--db", type=Path, default=DB)
    cli.add_argument("--with-control", action="store_true", help="额外加载可发布的礼来历史公告")
    cli.add_argument("--model", help="用已安装的本地 Ollama 模型补充四个角色的意见")
    cli.add_argument("--port", type=int, default=8080)
    args = cli.parse_args()
    if args.command == "serve":
        serve(args.db, args.port)
    else:
        with closing(connect(args.db)) as conn:
            if args.command == "collect":
                result = poll(conn, args.model)
                print(encode(result))
                raise SystemExit(int(any("error" in r for r in result.values())))
            if args.command == "import-verified":
                if not args.records:
                    cli.error("请用 --records 指定已核验的 JSON")
                for record in json.loads(args.records.read_text()):
                    ingest(conn, Article(**record, via="web-verified"), args.model)
                print(encode(stats(conn)))
            else:
                print(encode(replay(conn, args.with_control, args.model)))
