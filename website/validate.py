#!/usr/bin/env python3
"""Validate local website references and basic HTML structure without third-party packages."""
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit
import sys

ROOT = Path(__file__).resolve().parent
HTML = ROOT / "index.html"

class WebsiteParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.ids = set()
        self.anchors = []
        self.local_assets = []
        self.errors = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        element_id = attrs.get("id")
        if element_id:
            if element_id in self.ids:
                self.errors.append(f"Duplicate id: {element_id}")
            self.ids.add(element_id)

        if tag == "a":
            href = attrs.get("href", "")
            if href.startswith("#") and len(href) > 1:
                self.anchors.append(href[1:])
            if attrs.get("target") == "_blank":
                rel = set(attrs.get("rel", "").lower().split())
                if not {"noopener", "noreferrer"}.issubset(rel):
                    self.errors.append(f"Unsafe external target=_blank link: {href}")

        for attr in ("src", "href"):
            value = attrs.get(attr, "")
            if not value or value.startswith(("#", "https://", "http://", "mailto:", "tel:", "data:")):
                continue
            path = urlsplit(value).path
            if path:
                self.local_assets.append(path)

parser = WebsiteParser()
parser.feed(HTML.read_text(encoding="utf-8"))
parser.close()

for anchor in parser.anchors:
    if anchor not in parser.ids:
        parser.errors.append(f"Broken in-page link: #{anchor}")

for asset in parser.local_assets:
    candidate = (ROOT / asset.lstrip("./")).resolve()
    if ROOT.resolve() not in candidate.parents and candidate != ROOT.resolve():
        parser.errors.append(f"Path escapes website root: {asset}")
    elif not candidate.is_file():
        parser.errors.append(f"Missing local asset: {asset}")

if parser.errors:
    print("\\n".join(f"ERROR: {item}" for item in parser.errors))
    sys.exit(1)

print(f"Website validation passed: {len(parser.ids)} unique IDs, {len(parser.anchors)} in-page links, {len(parser.local_assets)} local assets.")
