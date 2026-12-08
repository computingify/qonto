"""
Relevés Bourse Direct d'ADN Group (spec 007), dans la session Chrome commune.

Deux PDF par mois, téléchargés par requêtes dans la session (cookies de l'espace
client), jamais par navigation de l'onglet :
  - relevé de compte (type=RE)  -> Relevé_de_compte_Bourse_Direct.pdf
  - relevé de titres (type=RT)  -> Relevé_de_titres_Bourse_Direct.pdf
Le `dt` de chaque relevé est LU dans la page, jamais calculé (c'est le dernier
jour ouvré pour le compte, le dernier jour du mois pour les titres). Tout ce qui
ne correspond pas exactement au mois attendu est une erreur, jamais un relevé
pris au hasard.
"""

import html
import os
import re
import shutil
import tempfile
import time
from urllib.parse import parse_qs, urlparse

import browser as chrome
import extInfoAccess
import sources

BASE = "https://www.boursedirect.fr"
LOGIN_URL = BASE + "/fr/login"
RELEVES_URL = BASE + "/priv/new/releves.php"
CHECK_EVERY = 5                 # secondes entre deux GET de contrôle pendant l'attente (B-F2)

COMPTE = "compte"
TITRES = "titres"

STATEMENTS = {
    COMPTE: {"label": "Relevé de compte", "page": "releveCompte.php", "type": "RE",
             "marker": "RELEVE DE COMPTE", "file": "Relevé_de_compte_Bourse_Direct.pdf"},
    TITRES: {"label": "Relevé de titres", "page": "releveTitres.php", "type": "RT",
             "marker": "EVALUATION DE PORTEFEUILLE", "file": "Relevé_de_titres_Bourse_Direct.pdf"},
}


def decode(response):
    """Texte d'une réponse dans le jeu de caractères qu'elle annonce (ISO-8859-15 chez Bourse Direct), sans jamais lever."""
    kind = (response.headers or {}).get("content-type", "")
    match = re.search(r"charset=([\w-]+)", kind, re.I)
    charset = match.group(1) if match else "utf-8"
    try:
        return response.body().decode(charset, errors="replace")
    except LookupError:
        return response.body().decode("utf-8", errors="replace")


# --- Lecture de la page « Relevés » (fonctions pures) -------------------------

def _select_options(page, name):
    """[(valeur, libellé)] des <option> du <select name="..."> ; libellé décodé, espaces ramenés à un."""
    match = re.search(r'<select\b[^>]*\bname="%s"[^>]*>(.*?)</select>' % re.escape(name), page, re.S | re.I)
    if not match:
        return []
    return [(value, sources.normalize(html.unescape(re.sub(r"<[^>]+>", "", label))))
            for value, label in re.findall(r'<option\b[^>]*\bvalue="([^"]*)"[^>]*>(.*?)</option>',
                                           match.group(1), re.S | re.I)]


def has_months_form(page):
    return bool(re.search(r'<form\b[^>]*(?:id|name)="frmRlv"', page or "", re.I))


def parse_accounts(page):
    return _select_options(page, "nc")


def parse_months(page):
    return _select_options(page, "RlvCombo")


def month_label(when):
    """« novembre 2026 » : le libellé français du mois, comparé sans casse."""
    return f"{sources.MONTHS[when.month - 1]} {when.year}"


def find_month_value(months, when):
    """Valeur de `RlvCombo` dont le libellé est le mois demandé (lue dans la liste, jamais calculée)."""
    wanted = month_label(when)
    for value, label in months:
        if label.casefold() == wanted:
            return value
    return None


def account_number(label):
    """« 508TI00085608154EUR SOCIETE ADN GROUP (Compte Titre ordinaire) » -> « 508TI00085608154EUR »."""
    return (label.split() or [""])[0]


def pick_account(accounts, wanted=""):
    """(valeur de `nc`, libellé) ou (None, cause). Une seule entrée : elle ; sinon celle de la configuration."""
    if not accounts:
        return None, "aucun compte dans la page Relevés"
    if len(accounts) == 1:
        return accounts[0], ""
    if not wanted:
        return None, "plusieurs comptes et clé bourse-direct.account absente de confidential.json"
    found = [a for a in accounts if wanted in a[1]]
    if len(found) != 1:
        return None, f"{len(found)} compte(s) contenant {wanted} parmi {len(accounts)}"
    return found[0], ""


def statement_dates(page, kind):
    """Les `dt` (AAAAMMJJ, sans doublon) des liens du relevé `kind` dans la réponse (`&amp;` décodé)."""
    spec = STATEMENTS[kind]
    found = []
    for href in re.findall(r"%s\?[^'\"<>\s]*" % re.escape(spec["page"]), html.unescape(page or "")):
        query = parse_qs(urlparse(href).query)
        if query.get("type", [""])[0] == spec["type"] and re.fullmatch(r"\d{8}", query.get("dt", [""])[0]):
            if query["dt"][0] not in found:
                found.append(query["dt"][0])
    return found


def in_month(dt, when):
    return dt[:6] == when.strftime("%Y%m")


def fr_dt(dt):
    """20261130 -> 30/11/2026."""
    return f"{dt[6:8]}/{dt[4:6]}/{dt[:4]}"


def pdf_url(kind, nc, dt):
    spec = STATEMENTS[kind]
    return f"{BASE}/priv/new/{spec['page']}?nc={nc}&type={spec['type']}&dt={dt}&trash=/avis.pdf&pdf=1"


def check_pdf_text(text, kind, account, dt):
    """Cause du refus, ou None si le texte est bien celui du relevé `kind` de ce compte et de cette date."""
    spec = STATEMENTS[kind]
    flat = sources.normalize(text).upper()
    if spec["marker"] not in flat:
        return f"« {spec['marker']} » absent"
    if account and account.upper() not in flat:
        return f"compte {account} absent"
    if not re.search(rf"\bLE {re.escape(fr_dt(dt))}\b", flat):
        return f"« Le {fr_dt(dt)} » absent"
    return None


# --- Site ---------------------------------------------------------------------

class BourseDirectBrowser(chrome.SiteBrowser):
    """
    Connecté = un GET de `releves.php` (requête, pas de navigation) renvoie le
    formulaire `frmRlv`. Pendant l'attente, ce GET n'est refait que toutes les
    5 s, même si la boucle tourne à 2 s ; l'onglet n'est jamais navigué (D-F1).
    """

    name = "Bourse Direct"
    home_url = LOGIN_URL
    hold_message = ("Bourse Direct : termine la connexion dans la fenêtre Chrome ; "
                    "l'application la détecte d'elle-même, quelle que soit la page affichée.")

    def __init__(self, notify=print, session=None, clock=time.monotonic):
        super().__init__(notify, session)
        self.clock = clock
        self._checked_at = None

    def _fetch(self, url):
        response = self.context.request.get(url, timeout=60000)
        return response.status, decode(response)

    def _logged_in(self):
        now = self.clock()
        if self._checked_at is not None and now - self._checked_at < CHECK_EVERY:
            return False
        self._checked_at = now
        try:
            status, page = self._fetch(RELEVES_URL)
        except Exception:
            return False
        return status == 200 and has_months_form(page)

    def _goto_home(self):
        self._checked_at = None
        super()._goto_home()

    def _on_login_page(self):
        return "/fr/login" in (self._page.url or "")

    def open(self):
        self._page = self.session.page(self.name)
        if self._logged_in():           # session encore valide : ni navigation ni fenêtre
            return
        super().open()

    # -- Relevés --

    def post_month(self, nc, value):
        response = self.context.request.post(RELEVES_URL + "?", form={"nc": nc, "RlvCombo": value}, timeout=60000)
        return decode(response)

    def download_pdf(self, url):
        """(octets, cause) : la réponse doit être un PDF."""
        response = self.context.request.get(url, timeout=60000)
        body = response.body()
        kind = (response.headers or {}).get("content-type", "")
        if not response.ok:
            return None, f"refusé par Bourse Direct ({response.status})"
        if "application/pdf" not in kind or not body.startswith(b"%PDF-"):
            return None, "la réponse n'est pas un PDF"
        return body, ""


def fetch_statements(browser, dir_name, when, report, wanted_account=None):
    """
    B-F3 / B-F4 : trouve le mois, télécharge et contrôle les deux relevés. Un relevé bon est
    enregistré même si l'autre échoue. Rend {kind: dt} des relevés enregistrés.
    """
    if wanted_account is None:
        wanted_account = extInfoAccess.getBourseDirectAccount()
    month = month_label(when)
    saved = {}
    try:
        status, page = browser._fetch(RELEVES_URL)
        if status != 200 or not has_months_form(page):
            report.error("Page Relevés Bourse Direct inattendue", "formulaire des mois introuvable")
            return saved
        account, cause = pick_account(parse_accounts(page), wanted_account)
        if account is None:
            report.error("Compte Bourse Direct introuvable", cause)
            return saved
        nc, label = account
        value = find_month_value(parse_months(page), when)
        if value is None:
            report.error(f"Relevé Bourse Direct de {month} pas encore disponible")
            return saved
        answer = browser.post_month(nc, value)
    except Exception as error:
        report.error("Bourse Direct injoignable", f"{type(error).__name__}: {error}")
        return saved

    number = account_number(label)
    for kind, spec in STATEMENTS.items():
        name = spec["label"]
        dates = statement_dates(answer, kind)
        if len(dates) != 1:
            report.error(f"{name} Bourse Direct introuvable",
                         f"{len(dates)} lien(s) {spec['type']} dans la page de {month}")
            continue
        dt = dates[0]
        if not in_month(dt, when):
            report.error(f"{name} Bourse Direct d'un autre mois", f"{fr_dt(dt)} pour {month}")
            continue
        try:
            body, cause = browser.download_pdf(pdf_url(kind, nc, dt))
        except Exception as error:
            body, cause = None, f"{type(error).__name__}: {error}"
        if body is None:
            report.error(f"{name} Bourse Direct non téléchargé", cause)
            continue
        with tempfile.TemporaryDirectory() as scratch:
            path = os.path.join(scratch, "releve.pdf")
            with open(path, "wb") as handle:
                handle.write(body)
            try:
                text = sources.pdf_text(path)
            except Exception:
                text = ""
            problem = check_pdf_text(text, kind, number, dt)
            if problem:
                report.error(f"{name} Bourse Direct illisible ou d'un autre mois", problem)
                continue
            try:
                os.makedirs(dir_name, exist_ok=True)
                shutil.move(path, os.path.join(dir_name, spec["file"]))
            except OSError as error:
                report.error(f"{name} Bourse Direct non enregistré", f"{type(error).__name__}: {error}")
                continue
        saved[kind] = dt
        print(f"Statement {name.lower()} Bourse Direct saved: {spec['file']}")
    return saved


def summary_line(saved):
    """Ligne du récapitulatif (B-F4)."""
    parts = [f"{STATEMENTS[kind]['label'].lower()} du {fr_dt(saved[kind])}" for kind in (COMPTE, TITRES) if kind in saved]
    return "Bourse Direct : " + ", ".join(parts) if parts else ""


def download_statements(dir_name, when, report, browser=None):
    """Étape B-F1 : connexion si nécessaire, puis les deux relevés. Les erreurs vont dans `report`."""
    try:
        if browser is None:
            browser = BourseDirectBrowser()
        browser.open()
    except Exception as error:
        report.error("Connexion Bourse Direct impossible", f"{type(error).__name__}: {error}")
        return {}
    saved = fetch_statements(browser, dir_name, when, report)
    line = summary_line(saved)
    if line:
        print(line)
    return saved
