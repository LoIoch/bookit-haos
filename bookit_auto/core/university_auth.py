"""HTTP borné aux hôtes nécessaires ; aucun identifiant dans les journaux."""

from __future__ import annotations

import flow

from http.cookiejar import MozillaCookieJar
from pathlib import Path
from urllib.parse import urljoin, urlparse, parse_qs
from bs4 import BeautifulSoup

import requests

BASE = "https://my.uliege.be"
AUTH_HOSTS = {"my.uliege.be", "idp.uliege.be"}
HTML_ACCEPT = "text/html,application/xhtml+xml;q=0.9,*/*;q=0.1"

class AuthError(RuntimeError):
    def __init__(self,message,*,retryable=False,status=None,retry_after=False):
        super().__init__(message);self.retryable=retryable;self.status=status;self.retry_after=retry_after


def checked_url(url: str) -> str:
    try:
        p = urlparse(url)
        port = p.port
    except (ValueError, TypeError):
        raise AuthError("URL invalide ; requête interrompue.") from None
    if (
        p.scheme != "https"
        or p.hostname not in AUTH_HOSTS
        or p.username
        or p.password
        or port not in (None, 443)
    ):
        raise AuthError("Destination HTTP inattendue ; connexion interrompue.")
    return url


class Client:
    def __init__(self, cookies: Path | None = None, *, load=False, session=None):
        if load:raise ValueError("Plaintext session loading disabled")
        self.session = session if session is not None else requests.Session()
        self.session.trust_env = False
        self.session.headers["User-Agent"] = "BookitAuto/0.7 (+local Python HTTP client)"
        self.session.cookies = MozillaCookieJar()

    @flow.protocol
    def request(self, method: str, url: str, *, data=None):
        # Ne pas transmettre un mot de passe ou une réponse SAML vers un autre hôte
        # via une redirection 307/308 : les redirections sont suivies explicitement.
        for _ in range(15):
            checked_url(url)
            try:
                r = (yield flow.call(self.session.request,
                    method, url, data=data, timeout=(15, 45), allow_redirects=False,
                    headers={"Accept": HTML_ACCEPT},
                ))
            except requests.RequestException as exc:
                raise AuthError(
                    "Échec réseau (connexion ou délai dépassé).",
                    retryable=isinstance(exc,(requests.Timeout,requests.ConnectionError)) and not isinstance(exc,requests.exceptions.SSLError)
                ) from None
            if r.status_code in (301, 302, 303, 307, 308) and "Location" in r.headers:
                target = checked_url(urljoin(url, r.headers["Location"]))
                if r.status_code in (307, 308) and method == "POST":
                    raise AuthError("Redirection POST non rejouée.")
                if r.status_code == 303 or (
                    r.status_code in (301, 302) and method == "POST"
                ):
                    method, data = "GET", None
                url = target
                continue
            if r.status_code >= 400:
                retry_after=bool(r.headers.get("Retry-After"))
                raise AuthError(f"Le serveur a répondu HTTP {r.status_code}.",status=r.status_code,
                                retryable=r.status_code in (408,500,502,503,504) and not retry_after,retry_after=retry_after)
            return r
        raise AuthError("Trop de redirections ; la connexion n’a pas abouti.")

    @flow.protocol
    def get(self, url):
        return (yield flow.call(self.request,"GET", url))

    def save(self):
        # Authentication may call save(); HAOS alone handles encrypted persistence.
        pass


def is_signed_in(response) -> bool:
    # The captured official flow returns to the protected /accueil/ page.
    # A mere successful IdP response is not proof of an authenticated portal.
    p = urlparse(response.url)
    if p.scheme != "https" or p.hostname != "my.uliege.be" or p.path != "/accueil/" or response.status_code != 200:
        return False
    soup = BeautifulSoup(response.text, "html.parser")
    return bool(soup.find("html")) and not soup.select_one('input[type="password"], input[name="SAMLResponse"]')


def fields(form):
    return [
        (e["name"], e.get("value", ""))
        for e in form.select("input[name]")
        if not e.has_attr("disabled")
        and e.get("type", "text").lower()
        not in ("submit", "button", "checkbox", "radio", "file")
    ]


@flow.protocol
def prepare_login(client: Client):
    r = (yield flow.call(client.get,BASE + "/accueil/"))
    if is_signed_in(r):
        return r, None
    if urlparse(r.url).hostname != "idp.uliege.be":
        raise AuthError("Destination de connexion inattendue.")
    soup = BeautifulSoup(r.text, "html.parser")
    for a in soup.select("a[href]"):
        candidate = urljoin(r.url, a["href"])
        if parse_qs(urlparse(candidate).query).get("sourceChoice") == ["ulg-ldap"]:
            if urlparse(checked_url(candidate)).hostname != "idp.uliege.be":
                raise AuthError("Sélection LDAP inattendue.")
            r = (yield flow.call(client.get,candidate))
            soup = BeautifulSoup(r.text, "html.parser")
            break
    form = soup.select_one('form:has(input[type="password"])')
    if form is None:
        raise AuthError(
            "Formulaire LDAP introuvable. L’authentification a peut-être changé ou exige une étape interactive."
        )
    names = {e.get("name") for e in form.select("input[name]")}
    if not {"username", "password"} <= names:
        raise AuthError(
            "Champs LDAP différents de ceux attendus ; aucune donnée envoyée."
        )
    target = checked_url(urljoin(r.url, form.get("action") or r.url))
    if (
        urlparse(r.url).hostname != "idp.uliege.be"
        or urlparse(target).hostname != "idp.uliege.be"
        or form.get("method", "get").lower() != "post"
    ):
        raise AuthError("Destination ou méthode du formulaire LDAP inattendue.")
    return r, form


@flow.protocol
def complete_login(client: Client, response, form, username: str, password: str):
    target = checked_url(urljoin(response.url, form.get("action") or response.url))
    if urlparse(response.url).hostname != "idp.uliege.be" or urlparse(target).hostname != "idp.uliege.be" or form.get("method", "get").lower() != "post":
        raise AuthError("Destination LDAP inattendue.")
    data = [(k, v) for k, v in fields(form) if k not in ("username", "password")]
    data += [("username", username), ("password", password)]
    submit = form.select_one('button[name], input[type="submit"][name]')
    if submit:
        data.append((submit["name"], submit.get("value", "")))
    r = (yield flow.call(client.request,
        "POST", target, data=data
    ))
    for _ in range(6):
        if is_signed_in(r):
            return r
        soup = BeautifulSoup(r.text, "html.parser")
        if soup.select_one('input[type="password"]'):
            raise AuthError(
                "Connexion non acceptée : vérifie tes identifiants. Aucun nouvel essai automatique."
            )
        saml = soup.select_one('form:has(input[name="SAMLResponse"])')
        if saml:
            target = checked_url(urljoin(r.url, saml.get("action") or r.url))
            if (
                urlparse(target).hostname != "my.uliege.be"
                or saml.get("method", "get").lower() != "post"
            ):
                raise AuthError("Destination du relais SAML inattendue.")
            pairs=fields(saml)
            if urlparse(r.url).hostname != "idp.uliege.be" or not any(k=="SAMLResponse" and v for k,v in pairs) or any(k.lower() in ("username","password") for k,v in pairs):
                raise AuthError("Formulaire SAML inattendu.")
            r = (yield flow.call(client.request,"POST", target, data=pairs))
            continue
        raise AuthError("Session non confirmée ; parcours interactif ou modifié.")
    raise AuthError("Le relais SAML n’a pas abouti.")
