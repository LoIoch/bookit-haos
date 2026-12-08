"""HTTP borné aux hôtes nécessaires ; aucun identifiant dans les journaux."""

from __future__ import annotations

from http.cookiejar import MozillaCookieJar
from pathlib import Path
from urllib.parse import urljoin, urlparse

import requests

BASE = "https://my.unicast.uliege.be"
AUTH_HOSTS = {"my.unicast.uliege.be", "idp.uliege.be"}
HTML_ACCEPT = "text/html,application/xhtml+xml;q=0.9,*/*;q=0.1"

class UnicastError(RuntimeError):
    pass


def checked_url(url: str) -> str:
    try:
        p = urlparse(url)
        port = p.port
    except (ValueError, TypeError):
        raise UnicastError("URL invalide ; requête interrompue.") from None
    if (
        p.scheme != "https"
        or p.hostname not in AUTH_HOSTS
        or p.username
        or p.password
        or port not in (None, 443)
    ):
        raise UnicastError("Destination HTTP inattendue ; connexion interrompue.")
    return url


class Client:
    def __init__(self, cookies: Path | None = None, *, load=False):
        if load:raise ValueError("Plaintext session loading disabled")
        self.session = requests.Session()
        self.session.headers["User-Agent"] = "MyUniCastToolkit/0.1 (+local Python HTTP client)"
        self.session.cookies = MozillaCookieJar()

    def request(self, method: str, url: str, *, data=None):
        # Ne pas transmettre un mot de passe ou une réponse SAML vers un autre hôte
        # via une redirection 307/308 : les redirections sont suivies explicitement.
        for _ in range(15):
            checked_url(url)
            try:
                r = self.session.request(
                    method, url, data=data, timeout=(15, 45), allow_redirects=False,
                    headers={"Accept": HTML_ACCEPT},
                )
            except requests.RequestException:
                raise UnicastError(
                    "Échec réseau (connexion ou délai dépassé)."
                ) from None
            if r.status_code in (301, 302, 303, 307, 308) and "Location" in r.headers:
                target = checked_url(urljoin(url, r.headers["Location"]))
                if r.status_code in (307, 308) and method == "POST":
                    raise UnicastError("Redirection POST non rejouée.")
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

    def get(self, url):
        return self.request("GET", url)

    def save(self):
        # Authentication may call save(); HAOS alone handles encrypted persistence.
        pass
