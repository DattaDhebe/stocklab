"""Read article identities from a bounded local feed without following any links."""

import re
import unicodedata
from ipaddress import IPv6Address
from urllib.parse import urlsplit
from xml.etree import ElementTree as ET

MAX_FEED_BYTES = 2 * 1024 * 1024
_ATOM = "{http://www.w3.org/2005/Atom}"
_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
_BAD_URL = re.compile(r'[\s<>"\\^`{|}]|%(?![a-fA-F0-9]{2})')


def normalize_url(value: str) -> str:
    """Use the article URL as a key. Keep the path, escape spelling and query order."""
    if (type(value) is not str or _BAD_URL.search(value)
            or any(unicodedata.category(c) in ("Cc", "Cf", "Cs") for c in value)):
        raise ValueError("Invalid article URL")
    address = value.partition("#")[0]
    try:
        parts = urlsplit(address)
        host, port = parts.hostname, parts.port
    except ValueError:
        raise ValueError("Invalid article address") from None
    if (parts.scheme not in ("http", "https") or not host or not parts.netloc.isascii()
            or "@" in parts.netloc or port == 0):
        raise ValueError("Expected an absolute HTTP or HTTPS article URL without credentials")
    if parts.netloc.startswith("["):
        if "%" in host:
            raise ValueError("Invalid article host")
        try:
            IPv6Address(host)
        except ValueError:
            raise ValueError("Invalid article host") from None
        host = f"[{host}]"
    elif len(host) > 253 or not all(_LABEL.fullmatch(label) for label in host.removesuffix(".").split(".")):
        raise ValueError("Invalid article host")
    authority = host if port is None else f"{host}:{port}"
    if authority != parts.netloc.lower():
        raise ValueError("Ambiguous article address")
    if port == (443 if parts.scheme == "https" else 80):
        authority = host
    query = "?" + parts.query if "?" in address else ""
    return f"{parts.scheme}://{authority}{parts.path or '/'}{query}"


class _FeedTree(ET.TreeBuilder):
    def doctype(self, name, pubid, system):
        raise ValueError("Feed document types and entity declarations are unsupported")


def _document(content):
    if type(content) is not bytes or not 0 < len(content) <= MAX_FEED_BYTES:
        raise ValueError("Expected up to 2 MiB of local feed bytes")
    try:
        text = content.decode("utf-8-sig")
        if text.startswith("<?xml"):
            encoding = re.search(r"""\bencoding\s*=\s*["']([^"']+)""", text.partition("?>")[0])
            if encoding and encoding[1].lower() != "utf-8":
                raise ValueError("Expected a UTF-8 feed declaration")
        if "\x00" in text:
            raise ValueError("Invalid feed character")
        target = _FeedTree(insert_comments=True, insert_pis=True)
        return ET.fromstring(text, parser=ET.XMLParser(target=target))
    except (UnicodeDecodeError, ET.ParseError):
        raise ValueError("Expected well-formed UTF-8 feed XML") from None


def _article(entry, namespace):
    titles = entry.findall(namespace + "title")
    if len(titles) != 1 or len(titles[0]) or titles[0].get("type", "text") != "text":
        return None
    title = (titles[0].text or "").strip()
    if (len(title) > 2048 or not any(c.isalnum() for c in title)
            or any(unicodedata.category(c) == "Cf" for c in title)
            or re.search(r"<[!?/a-zA-Z][^<>]*>", title)):
        return None
    links = [link for link in entry.findall(namespace + "link") if link.get("rel", "alternate") == "alternate"]
    if len(links) != 1 or len(links[0]):
        return None
    link = links[0]
    text = (link.text or "").strip()
    if namespace:
        if text:
            return None
        address = link.get("href")
    else:
        if "href" in link.attrib:
            return None
        address = text
    try:
        url = normalize_url(address)
    except ValueError:
        return None
    return {"title": title, "url": url}


def parse_articles(content: bytes) -> dict:
    """Return direct RSS or Atom articles in order, including repeated keys for revision checks."""
    root = _document(content)
    if root.tag == "rss" and root.get("version", "2.0") == "2.0":
        channels = root.findall("channel")
        if len(channels) != 1:
            raise ValueError("Expected one RSS channel")
        kind, namespace, entries = "rss", "", channels[0].findall("item")
    elif root.tag == _ATOM + "feed":
        kind, namespace, entries = "atom", _ATOM, root.findall(_ATOM + "entry")
    else:
        raise ValueError("Expected RSS 2.0 or Atom")
    articles = [article for item in entries if (article := _article(item, namespace)) is not None]
    return {"format": kind, "entries": len(entries), "skipped": len(entries) - len(articles), "articles": articles}
