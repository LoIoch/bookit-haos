"""SimpleSAML ULiège : sélection LDAP, formulaire réel, relais SAML HTTP."""

from urllib.parse import parse_qs, urljoin, urlparse

from bs4 import BeautifulSoup

from .http import BASE, Client, UnicastError, checked_url


def is_signed_in(response) -> bool:
    if urlparse(response.url).hostname != "my.unicast.uliege.be":
        return False
    soup = BeautifulSoup(response.text, "html.parser")
    # Le lien « Mes cours » est absent de la page d’identification de l’IdP.
    return bool(
        soup.select_one(
            'a[href="/mes_cours"], a[href="https://my.unicast.uliege.be/mes_cours"], app-root[data-api-url]'
        )
    )


def fields(form):
    return [
        (e["name"], e.get("value", ""))
        for e in form.select("input[name]")
        if not e.has_attr("disabled")
        and e.get("type", "text").lower()
        not in ("submit", "button", "checkbox", "radio", "file")
    ]


def prepare_login(client: Client):
    r = client.get(BASE + "/mes_cours")
    if is_signed_in(r):
        return r, None
    soup = BeautifulSoup(r.text, "html.parser")
    for a in soup.select("a[href]"):
        candidate = urljoin(r.url, a["href"])
        if parse_qs(urlparse(candidate).query).get("sourceChoice") == ["ulg-ldap"]:
            r = client.get(candidate)
            soup = BeautifulSoup(r.text, "html.parser")
            break
    form = soup.select_one('form:has(input[type="password"])')
    if form is None:
        raise UnicastError(
            "Formulaire LDAP introuvable. L’authentification a peut-être changé ou exige une étape interactive."
        )
    names = {e.get("name") for e in form.select("input[name]")}
    if not {"username", "password"} <= names:
        raise UnicastError(
            "Champs LDAP différents de ceux attendus ; aucune donnée envoyée."
        )
    target = checked_url(urljoin(r.url, form.get("action") or r.url))
    if (
        urlparse(target).hostname != "idp.uliege.be"
        or form.get("method", "get").lower() != "post"
    ):
        raise UnicastError("Destination ou méthode du formulaire LDAP inattendue.")
    return r, form


def complete_login(client: Client, response, form, username: str, password: str):
    data = [(k, v) for k, v in fields(form) if k not in ("username", "password")]
    data += [("username", username), ("password", password)]
    submit = form.select_one('button[name], input[type="submit"][name]')
    if submit:
        data.append((submit["name"], submit.get("value", "")))
    r = client.request(
        "POST", urljoin(response.url, form.get("action") or response.url), data=data
    )
    for _ in range(6):
        if is_signed_in(r):
            client.save()
            return
        soup = BeautifulSoup(r.text, "html.parser")
        if soup.select_one('input[type="password"]'):
            raise UnicastError(
                "Connexion non acceptée : vérifie tes identifiants. Aucun nouvel essai automatique."
            )
        saml = soup.select_one('form:has(input[name="SAMLResponse"])')
        if saml:
            target = checked_url(urljoin(r.url, saml.get("action") or r.url))
            if (
                urlparse(target).hostname != "my.unicast.uliege.be"
                or saml.get("method", "get").lower() != "post"
            ):
                raise UnicastError("Destination du relais SAML inattendue.")
            r = client.request("POST", target, data=fields(saml))
            continue
        # Une page d’accueil peut ne pas présenter les liens immédiatement.
        check = client.get(BASE + "/mes_cours")
        if is_signed_in(check):
            client.save()
            return
        raise UnicastError(
            "Session non établie. Une validation interactive, une erreur IdP ou un changement SAML est possible."
        )
    raise UnicastError("Le relais SAML n’a pas abouti.")
