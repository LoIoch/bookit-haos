"""Structure HTML et API réellement observées sur MyUniCast (26/10/2026)."""

from __future__ import annotations

import re
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from .auth import is_signed_in
from .http import BASE, Client, UnicastError, checked_url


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


def parse_recordings(html: str, base: str):
    soup = BeautifulSoup(html, "html.parser")
    found = {}
    for a in soup.select("a.podcast__link[href]"):
        url = urljoin(base, a["href"])
        p = urlparse(url)
        match = re.fullmatch(r"/mes_cours/([^/]+)/([0-9a-fA-F-]{36})/?", p.path)
        if p.hostname != urlparse(BASE).hostname or not match:
            continue
        pid = match[2]
        found[pid] = {
            "id": pid,
            "course_id": match[1],
            "url": url,
            "title": text(a, ".podcast__title", pid),
            "date": text(a, ".podcast__date"),
            "duration_label": text(a, ".podcast__duration"),
        }
    return list(found.values())


def find_api_url(html: str, page_url: str):
    root = BeautifulSoup(html, "html.parser").select_one("app-root[data-api-url]")
    if root is None:
        raise UnicastError("Configuration app-root/data-api-url absente du lecteur.")
    url = checked_url(urljoin(page_url, root["data-api-url"]))
    if urlparse(url).hostname != urlparse(BASE).hostname:
        raise UnicastError("L’API du lecteur pointe vers un hôte inattendu.")
    return url


class Extractor:
    def __init__(self, client: Client):
        self.client = client

    def courses(self, url=BASE + "/mes_cours"):
        r = self.client.get(checked_url(url))
        if not is_signed_in(r):
            raise UnicastError("Session expirée : relance « myunicast login ».")
        return parse_courses(r.text, r.url)

    def recordings(self, course):
        url = course["url"]
        queue, seen, recordings = [url], set(), {}
        while queue:
            current = queue.pop(0)
            if current in seen:
                continue
            if len(seen) >= 100:
                raise UnicastError(
                    "Plus de 100 pages de cours ; pagination interrompue."
                )
            seen.add(current)
            r = self.client.get(current)
            if not is_signed_in(r):
                raise UnicastError("Session expirée pendant le scan.")
            for rec in parse_recordings(r.text, r.url):
                recordings[rec["id"]] = rec
            # Suivre uniquement la pagination explicitement présente dans le HTML.
            soup = BeautifulSoup(r.text, "html.parser")
            for a in soup.select('a[rel="next"][href], .pagination a[href]'):
                nxt = urljoin(r.url, a["href"])
                if (
                    urlparse(nxt).hostname == urlparse(BASE).hostname
                    and urlparse(nxt).path.rstrip("/") == urlparse(url).path.rstrip("/")
                    and nxt not in seen
                ):
                    queue.append(nxt)
        return list(recordings.values())

    def metadata(self, recording):
        r = self.client.get(recording["url"])
        if not is_signed_in(r):
            raise UnicastError("Session expirée pendant l’accès au lecteur.")
        api_url = find_api_url(r.text, r.url)
        r = self.client.get(api_url, expect_json=True)
        try:
            payload = r.json()
        except ValueError:
            raise UnicastError(
                "L’API ne renvoie pas du JSON (session expirée ?)."
            ) from None
        result = payload.get("result")
        if (
            payload.get("state") != "SUCCEEDED"
            or not isinstance(result, dict)
            or result.get("error")
        ):
            raise UnicastError(
                "L’API ne fournit pas de métadonnées valides pour ce podcast."
            )
        if result.get("id") != recording["id"]:
            raise UnicastError("Identifiant du podcast inattendu dans la réponse API.")
        return result
