"""Replay adapters. Production vendors require separate credentials and licensing."""
from dataclasses import dataclass
from pathlib import Path
import xml.etree.ElementTree as ET


@dataclass(frozen=True)
class Item:
    guid: str
    title: str
    claim: str
    origin: str
    topic: str
    body: str
    url: str


def collect(path: Path):
    for item in ET.parse(path).findall("./channel/item"):
        def field(name):
            return (item.findtext(name) or "").strip()
        row = Item(field("guid"), field("title"), field("{urn:event-mvp}claim"),
                   field("{urn:event-mvp}origin"), field("category"),
                   field("description"), field("link"))
        if not all((row.guid, row.title, row.claim, row.origin, row.topic)):
            raise ValueError("回放条目缺少必要字段")
        yield row


class VendorAdapter:
    """Future implementation must return normalized Items and a resume cursor."""
    def __init__(self, name):
        self.name = name

    def fetch(self, cursor=None):
        raise NotImplementedError(f"{self.name}: 未配置生产授权或采集器")


RESERVED = {name: VendorAdapter(name) for name in ("Reuters", "Benzinga", "HKEX")}
