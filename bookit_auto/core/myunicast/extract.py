"""Minimal verified MyUniCast course-page parser for authentication checks."""

from __future__ import annotations

import re
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from .http import BASE


def text(node, selector, default=""):
    el = node.select_one(selector)
    return el.get_text(" ", strip=True) if el else default


def parse_courses(html: str, base=BASE):
    soup = BeautifulSoup(html, "html.parser")
    found = {}
    for a in soup.select("a[href]"):
        url = urljoin(base, a["href"])
        p = urlparse(url)
        match = re.fullmatch(r"/mes_cours/([^/]+)/?", p.path)
        if p.hostname != urlparse(BASE).hostname or not match:
            continue
        code = match[1]
        count = re.search(
            r"(\d+)\s+podcast", a.get_text(" ", strip=True), re.IGNORECASE
        )
        found[code] = {
            "id": code,
            "title": text(a, '[ui-id="card-course-title"]', code),
            "professor": text(a, '[ui-id="card-course-professor"]'),
            "count": int(count[1]) if count else None,
            "url": url,
        }
    return list(found.values())
