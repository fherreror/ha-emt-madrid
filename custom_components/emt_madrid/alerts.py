"""Parse official service notices, preserving their announced service window."""

from datetime import datetime
from html.parser import HTMLParser
from typing import TypedDict
from urllib.parse import urlsplit
from xml.etree.ElementTree import TreeBuilder, XMLParser, fromstring

from .api import MADRID

FEED = "https://servicios.emtmadrid.es:8443/rss/emtrss.xml"


class Notice(TypedDict):
    id: str
    title: str | None
    description: str
    url: str | None
    lines: list[str]
    start: str | None
    end: str | None


class FollowedNotice(Notice):
    monitored_lines: list[str]
    status: str


class Snapshot(TypedDict):
    lines: list[str]
    incidents: dict[str, FollowedNotice]


class FeedTreeBuilder(TreeBuilder):
    """Service notices use plain RSS. Reject DTDs before processing item data."""

    def doctype(self, name: str, pubid: str | None, system: str | None) -> None:
        raise ValueError("Unexpected document type in EMT feed")


class PlainText(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        self.parts.append(data)


def timestamp(value: str | None) -> str | None:
    if not value or not value.strip():
        return None
    return (
        datetime.strptime(value.strip(), "%d/%m/%Y %H:%M:%S")
        .replace(tzinfo=MADRID)
        .isoformat()
    )


def parse_feed(raw: bytes) -> dict[str, Notice]:
    channel = fromstring(raw, parser=XMLParser(target=FeedTreeBuilder())).find(
        "channel"
    )
    if channel is None:
        raise ValueError("Missing RSS channel")
    notices: dict[str, Notice] = {}
    for item in channel.findall("item"):
        guid = (item.findtext("guid") or "").strip()
        if not guid:
            raise ValueError("Missing incident identifier")
        text = PlainText()
        text.feed(item.findtext("description") or "")
        url = (item.findtext("link") or "").strip()
        parts = urlsplit(url)
        notices[guid] = {
            "id": guid,
            "title": item.findtext("title"),
            "description": " ".join(" ".join(text.parts).split()),
            "url": url
            if parts.scheme in {"http", "https"} and parts.hostname
            else None,
            "lines": sorted(
                {
                    c.text.strip()
                    for c in item.findall("category")
                    if c.text and c.text.strip()
                }
            ),
            "start": timestamp(item.findtext("rssAfectaDesde")),
            "end": timestamp(item.findtext("rssAfectaHasta")),
        }
    return notices


def phase(notice: Notice, now: datetime) -> str:
    if notice["end"] and now >= datetime.fromisoformat(notice["end"]):
        return "ended"
    if notice["start"] and now < datetime.fromisoformat(notice["start"]):
        return "scheduled"
    return "active"
