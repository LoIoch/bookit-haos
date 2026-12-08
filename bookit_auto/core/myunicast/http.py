"""HTTP borné aux hôtes nécessaires ; aucun identifiant dans les journaux."""

from __future__ import annotations

import os
from http.cookiejar import MozillaCookieJar
from pathlib import Path
from urllib.parse import urljoin, urlparse

import requests

BASE = "https://my.unicast.uliege.be"
AUTH_HOSTS = {"my.unicast.uliege.be", "idp.uliege.be"}
MEDIA_HOSTS = {"streamer.podcast.uliege.be"}
HTML_ACCEPT = "text/html,application/xhtml+xml;q=0.9,*/*;q=0.1"
JSON_ACCEPT = "application/json"
HLS_ACCEPT = "application/vnd.apple.mpegurl,application/x-mpegURL,*/*;q=0.1"

def accept_for(url: str, *, media=False, expect_json=False) -> str:
    if media:
        return HLS_ACCEPT
    if expect_json and urlparse(url).hostname == urlparse(BASE).hostname:
        return JSON_ACCEPT
    return HTML_ACCEPT


class UnicastError(RuntimeError):
    pass


def state_dir() -> Path:
    if os.name == "nt":
        return (
            Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "MyUniCastToolkit"
        )
    return (
        Path(os.environ.get("XDG_CONFIG_HOME", str(Path.home() / ".config")))
        / "myunicast-toolkit"
    )


def checked_url(url: str, *, media: bool = False) -> str:
    try:
        p = urlparse(url)
        port = p.port
    except (ValueError, TypeError):
        raise UnicastError("URL invalide ; requête interrompue.") from None
    allowed = AUTH_HOSTS | (MEDIA_HOSTS if media else set())
    if (
        p.scheme != "https"
        or p.hostname not in allowed
        or p.username
        or p.password
        or port not in (None, 443)
    ):
        raise UnicastError("Destination HTTP inattendue ; connexion interrompue.")
    return url


class Client:
    def __init__(self, cookies: Path | None = None, *, load=True):
        self.cookie_path = cookies or state_dir() / "session.cookies.txt"
        self.session = requests.Session()
        self.session.headers["User-Agent"] = (
            "MyUniCastToolkit/0.1 (+local Python HTTP client)"
        )
        jar = MozillaCookieJar(str(self.cookie_path))
        if load and self.cookie_path.exists():
            try:
                jar.load(ignore_discard=True, ignore_expires=False)
            except (OSError, ValueError):
                raise UnicastError(
                    "Fichier de session illisible ; utilise « myunicast logout »."
                ) from None
        self.session.cookies = jar

    def request(self, method: str, url: str, *, data=None, media=False, expect_json=False):
        # Ne pas transmettre un mot de passe ou une réponse SAML vers un autre hôte
        # via une redirection 307/308 : les redirections sont suivies explicitement.
        for _ in range(15):
            checked_url(url, media=media)
            try:
                r = self.session.request(
                    method, url, data=data, timeout=(15, 45), allow_redirects=False,
                    headers={"Accept": accept_for(url, media=media, expect_json=expect_json)},
                )
            except requests.RequestException:
                raise UnicastError(
                    "Échec réseau (connexion ou délai dépassé)."
                ) from None
            if r.status_code in (301, 302, 303, 307, 308) and "Location" in r.headers:
                target = checked_url(urljoin(url, r.headers["Location"]), media=media)
                if (
                    r.status_code in (307, 308)
                    and data
                    and urlparse(target).netloc != urlparse(url).netloc
                ):
                    raise UnicastError("Redirection POST vers un autre hôte refusée.")
                if r.status_code == 303 or (
                    r.status_code in (301, 302) and method == "POST"
                ):
                    method, data = "GET", None
                url = target
                continue
            if r.status_code >= 400:
                raise UnicastError(f"Le serveur a répondu HTTP {r.status_code}.")
            return r
        raise UnicastError("Trop de redirections ; la connexion n’a pas abouti.")

    def get(self, url, *, media=False, expect_json=False):
        return self.request("GET", url, media=media, expect_json=expect_json)

    def save(self):
        self.cookie_path.parent.mkdir(parents=True, exist_ok=True)
        # Créer le fichier privé avant de l’écrire (umask inconnue).
        fd = os.open(self.cookie_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        os.close(fd)
        if os.name != "nt":
            self.cookie_path.chmod(0o600)
        self.session.cookies.save(ignore_discard=True, ignore_expires=False)

    def logout(self):
        self.session.cookies.clear()
        self.cookie_path.unlink(missing_ok=True)
