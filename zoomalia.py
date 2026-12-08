"""
Justificatifs Zoomalia (spec 006), sur le socle `sources` et le modèle de `telecom`.

Zoomalia ne fournit pas de PDF : la facture est une page HTML (`/mesachats/voirfacture/id/<commande>`).
On la lit par un GET dans la session, on la rapproche du débit par le Net à payer et la date
d'échéance, puis Chrome (sans fenêtre, sans profil) la rend en PDF.

Un seul compte Zoomalia sert adn dev et Solio : une commande déjà jointe d'un côté n'est jamais
proposée de l'autre (Z1), d'après les noms des pièces (`Zoomalia_<n° de facture>…` ou, avant,
`Facture_n_<n° de commande>…`).
"""

import base64
import mimetypes
import os
import re
from datetime import date, datetime, timedelta
from html import unescape
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse

import browser as chrome
import decision
import sources
import telecom
from sources import day, euros, same_amount

BASE_URL = "https://www.zoomalia.com/"
ORDERS_URL = BASE_URL + "mesachats/commandes/"
INVOICE_URL = BASE_URL + "mesachats/voirfacture/id/"
INVOICE_LINK = 'a[href*="/mesachats/voirfacture/id/"]'

MAX_DISTANCE = 45           # jours entre l'échéance et le débit, au plus
NEAR_DISTANCE = 3           # « à 3 jours au plus » : seule candidate proche → choisie
MAX_PAGES = 30              # garde-fou de la pagination

NEW_NAME_RE = re.compile(r"^Zoomalia_(FA\d+)", re.IGNORECASE)
OLD_NAME_RE = re.compile(r"^Facture[ _]+n[ _]*°?[ _]*([A-Z]{2}\d{6,})", re.IGNORECASE)

DATE_RE = re.compile(r"(\d{2})/(\d{2})/(\d{4})")
AMOUNT_RE = re.compile(r"^-?[\d  .]*\d,\d{2}\s*€?$")
CHALLENGE_TITLES = ("just a moment", "un instant", "attention required", "checking your browser")


SOCIETIES = ("adn-dev", "solio")        # les deux sociétés qui partagent le compte Zoomalia


def other_societies(society):
    """L'autre société du compte Zoomalia ; aucune pour une société qui n'en fait pas partie."""
    if society not in SOCIETIES:
        return []
    return [s for s in SOCIETIES if s != society]


# --- Lecture de la facture HTML (fonction pure) ---------------------------------

class _Totals(HTMLParser):
    """Texte des cellules de `<table id="totaux">`, dans l'ordre, et texte brut de la page."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.cells = []
        self.text = []
        self._depth = 0         # profondeur de <table> dans #totaux (0 = hors tableau)
        self._cell = None

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            if self._depth or dict(attrs).get("id") == "totaux":
                self._depth += 1
        elif tag in ("td", "th") and self._depth:
            self._cell = []

    def handle_endtag(self, tag):
        if tag == "table" and self._depth:
            self._depth -= 1
        elif tag in ("td", "th") and self._cell is not None:
            self.cells.append(sources.normalize(" ".join(self._cell).replace("\xa0", " ")))
            self._cell = None

    def handle_data(self, data):
        self.text.append(data)
        if self._cell is not None:
            self._cell.append(data)


def _net_a_payer(cells):
    """
    Net à payer d'après les cellules de #totaux. Colonnes (libellés puis valeurs) ou paires
    (libellé, valeur) : dans les deux cas la valeur est à `premier montant + rang du libellé`.
    """
    labels = [i for i, c in enumerate(cells) if re.match(r"^net\s+à\s+payer", c, re.IGNORECASE)]
    if not labels:
        return None
    inline = re.search(r"net\s+à\s+payer\s*:?\s*(-?[\d  .]*\d,\d{2})", cells[labels[0]], re.IGNORECASE)
    if inline:
        return sources.amount_fr(inline.group(1))
    first = next((i for i, c in enumerate(cells) if AMOUNT_RE.match(c)), None)
    if first is None or first + labels[0] >= len(cells) or not AMOUNT_RE.match(cells[first + labels[0]]):
        return None
    return sources.amount_fr(cells[first + labels[0]].replace("€", ""))


def parse_invoice(html):
    """
    {invoice, order, net, due (date), issued (date ou None)} d'une facture Zoomalia ;
    ValueError si un élément essentiel manque (jamais de valeur devinée).
    """
    parser = _Totals()
    parser.feed(html)
    text = sources.normalize("".join(parser.text).replace("\xa0", " "))
    invoice = re.search(r"Facture\s*n°\s*(FA\d+)", text, re.IGNORECASE)
    order = re.search(r"Commande\s*n°\s*([A-Z]{2}\d+)", text, re.IGNORECASE)
    due = re.search(r"Date\s+d.{1,2}échéance\s*:?\s*" + DATE_RE.pattern, text, re.IGNORECASE)
    issued = re.search(r"Le\s+" + DATE_RE.pattern + r"\s+Facture", text, re.IGNORECASE)
    net = _net_a_payer(parser.cells)
    missing = [name for name, value in (("n° de facture", invoice), ("n° de commande", order),
                                        ("date d'échéance", due), ("Net à payer", net)) if value is None]
    if missing:
        raise ValueError("facture Zoomalia illisible : " + ", ".join(missing) + " introuvable")
    return {
        "invoice": invoice.group(1).upper(),
        "order": order.group(1).upper(),
        "net": net,
        "due": date(int(due.group(3)), int(due.group(2)), int(due.group(1))),
        "issued": date(int(issued.group(3)), int(issued.group(2)), int(issued.group(1))) if issued else None,
    }


def order_numbers(hrefs):
    """Liens `voirfacture` → n° de commande (dernier segment), sans doublon, ordre conservé."""
    result = []
    for href in hrefs:
        path = urlparse(href).path.rstrip("/")
        if "/mesachats/voirfacture/id/" not in path + "/":
            continue
        number = path.rsplit("/", 1)[-1]
        if number and number not in result:
            result.append(number)
    return result


def name_key(name):
    """('FA', n° de facture) pour un nouveau nom, ('NO', n° de commande) pour l'ancien, sinon None."""
    match = NEW_NAME_RE.match(name or "")
    if match:
        return "FA", match.group(1).upper()
    match = OLD_NAME_RE.match(name or "")
    if match:
        return "CMD", match.group(1).upper()
    return None


def with_base(html):
    """Ajoute (ou remplace) `<base href>` : le logo de la facture est une adresse relative."""
    tag = f'<base href="{BASE_URL}">'
    html = re.sub(r"<base\b[^>]*>", "", html, flags=re.IGNORECASE)
    if re.search(r"<head\b[^>]*>", html, re.IGNORECASE):
        return re.sub(r"(<head\b[^>]*>)", lambda m: m.group(1) + tag, html, count=1, flags=re.IGNORECASE)
    return tag + html


def render_pdf(html, dest):
    """
    Facture HTML → PDF par Chrome. `page.pdf()` exige Chromium sans fenêtre : navigateur à part,
    non persistant (la session commune peut avoir une fenêtre après une connexion).
    """
    engine = chrome.SESSION.playwright()
    browser = engine.chromium.launch(channel="chrome", headless=True)
    try:
        page = browser.new_context().new_page()
        page.set_content(with_base(html), wait_until="load")
        page.emulate_media(media="print")
        page.pdf(path=dest, format="A4", print_background=True)
    finally:
        browser.close()


def decode_body(body, content_type=""):
    """Octets de la page → texte, selon le charset de l'en-tête, sinon du `<meta charset>`, sinon latin-1."""
    found = re.search(r"charset\s*=\s*[\"']?([\w.:-]+)", content_type or "", re.IGNORECASE) \
        or re.search(rb"<meta[^>]+charset\s*=\s*[\"']?([\w.:-]+)", body[:4096], re.IGNORECASE)
    charset = found.group(1) if found else "latin-1"
    if isinstance(charset, bytes):
        charset = charset.decode("ascii", "replace")
    try:
        return body.decode(charset, errors="replace")
    except LookupError:
        return body.decode("latin-1")


def amount_in(text, net):
    """Le montant (« 1234,56 », « 1 234,56 », espace insécable ou fine) figure-t-il dans le texte du PDF ?"""
    integer, cents = f"{net:.2f}".split(".")
    grouped = f"{int(integer):,}".replace(",", "\x00")
    for sep in ("", " ", "\xa0", "\u202f", "\u2009"):
        if re.search(r"(?<![\d,.])" + re.escape(grouped.replace("\x00", sep) + "," + cents) + r"(?!\d)", text):
            return True
    return False


# --- Site ----------------------------------------------------------------------

class ZoomaliaBrowser(chrome.SiteBrowser):
    """Espace client Zoomalia : liste des commandes dans la page, factures lues par GET dans la session."""

    name = "Zoomalia"
    home_url = ORDERS_URL

    def _url(self):
        return urlparse(self._page.url)

    def _title(self):
        try:
            return (self._page.title() or "").lower()
        except Exception:
            return ""

    def _logged_in(self):
        url = self._url()
        if url.netloc != "www.zoomalia.com" or not url.path.startswith("/mesachats/commandes"):
            return False
        try:
            return bool(self._page.evaluate(
                f"() => document.querySelectorAll('{INVOICE_LINK}').length"))
        except Exception:
            return False

    def _on_login_page(self):
        url = self._url()
        return (url.path.startswith("/login") or "/cdn-cgi/" in url.path
                or any(t in self._title() for t in CHALLENGE_TITLES))

    def _connected(self):
        """Signe positif : l'espace client (`/compte/…`, `/mesachats/…`), hors connexion."""
        url = self._url()
        return (url.netloc == "www.zoomalia.com" and not self._on_login_page()
                and (url.path.startswith("/compte/") or url.path.startswith("/mesachats/")))

    def _after_login(self):
        self._page.goto(self.home_url, wait_until="domcontentloaded")
        return True

    def _page_hrefs(self):
        return self._page.evaluate(
            f"() => [...document.querySelectorAll('{INVOICE_LINK}')].map(a => a.href)")

    def _next_page(self):
        """Lien « page suivante » s'il y en a un (défensif : pagination non encore observée)."""
        return self._page.evaluate("""() => {
            const here = location.href;
            const links = [...document.querySelectorAll('a[href]')];
            const next = links.find(a => a.matches('a[rel="next"], .pagination .next a, a.next, li.next a')
                || (a.closest('.pagination') && /suivant|next/i.test((a.textContent || '') + ' ' + (a.getAttribute('aria-label') || '') + ' ' + (a.title || ''))));
            return next && next.href && next.href !== here && !next.href.endsWith('#') ? next.href : null;
        }""")

    def orders(self):
        """N° de commande de toutes les pages de « Mes commandes », dans l'ordre d'affichage."""
        if not self._logged_in():
            self.open()
        result, seen = [], set()
        url = self._page.url
        for _ in range(MAX_PAGES):
            seen.add(url)
            try:
                self._page.wait_for_selector(INVOICE_LINK, timeout=15000)
            except Exception:
                pass
            result += [n for n in order_numbers(self._page_hrefs()) if n not in result]
            url = self._next_page()
            if not url or url in seen:
                break
            self._page.goto(url, wait_until="domcontentloaded")
        return result

    def invoice_html(self, order):
        """HTML de la facture d'une commande. Renvoyé vers la connexion : on se reconnecte une fois."""
        for attempt in (0, 1):
            response = self.context.request.get(INVOICE_URL + order, timeout=60000)
            path = urlparse(response.url).path
            if path.startswith("/login") or "/cdn-cgi/" in path or response.status in (401, 403):
                if attempt == 0:
                    self.open()
                    continue
                raise IOError("Zoomalia refuse l'accès automatique")
            if not response.ok:
                raise IOError(f"facture {order} illisible ({response.status})")
            return self.embed_images(decode_body(response.body(), (response.headers or {}).get("content-type", "")))

    def embed_images(self, html):
        """
        Le Chrome qui rend le PDF n'a pas la session : chaque `<img src>` est lu ici (session) et
        remplacé par une URL `data:`. Une image qui ne se télécharge pas est laissée telle quelle.
        """
        fetched = {}

        def data_uri(src):
            if src not in fetched:
                fetched[src] = None
                try:
                    url = urljoin(BASE_URL, unescape(src))
                    response = self.context.request.get(url, timeout=30000)
                    if response.ok:
                        kind = ((response.headers or {}).get("content-type") or "").split(";")[0].strip() \
                            or mimetypes.guess_type(urlparse(url).path)[0] or "application/octet-stream"
                        fetched[src] = f"data:{kind};base64," + base64.b64encode(response.body()).decode("ascii")
                except Exception as e:
                    print(f"Zoomalia : image {src} non intégrée à la facture ({type(e).__name__}: {e})")
            return fetched[src]

        def replace(match):
            src = match.group(3)
            if src.lower().startswith("data:"):
                return match.group(0)
            uri = data_uri(src)
            return f"{match.group(1)}{match.group(2)}{uri}{match.group(2)}" if uri else match.group(0)

        return re.sub(r"(<img\b[^>]*?\bsrc\s*=\s*)([\"'])(.*?)\2", replace, html, flags=re.IGNORECASE | re.DOTALL)


# --- Étape ---------------------------------------------------------------------

class ZoomaliaStep(telecom.TelecomStep):
    source = "Zoomalia"
    issuer = "ZOOMALIA"
    url = ORDERS_URL

    def __init__(self, society, year, month, attach, report, ask=decision.ask, transactions=None,
                 orders=None, html=None, render=None, names_of=None, other_names=None):
        """
        orders()      → n° de commande, récentes d'abord ;      html(n°) → HTML de la facture ;
        render(html, chemin) → écrit le PDF ;                    other_names() → [(repère, [noms])]
        des pièces jointes aux transactions Zoomalia de l'autre société (Z1).
        """
        super().__init__(society, year, month, attach, report, ask=ask, transactions=transactions,
                         names_of=names_of)
        self._orders_source = orders or (lambda: telecom.site(ZoomaliaBrowser).orders())
        self._html_source = html or (lambda order: telecom.site(ZoomaliaBrowser).invoice_html(order))
        self._render = render or render_pdf
        self._other_names = other_names or (lambda: [])
        self._order_list = None
        self._read = {}                 # {n° de commande: facture lue (+ « html »)}
        self._used = None               # ({n° de facture}, {n° de commande}) déjà joints
        self._names = {}                # {id de transaction: noms}, un appel Qonto par transaction
        self._claimed = set()           # commandes jointes pendant ce traitement
        self._others = None
        self._others_error = None
        self.names_of = self._cached_names(self.names_of)

    # -- Noms des pièces déjà jointes

    def _cached_names(self, names_of):
        def cached(transaction):
            if transaction["id"] not in self._names:
                self._names[transaction["id"]] = names_of(transaction)
            return self._names[transaction["id"]]
        return cached

    def attached(self):
        """[(repère, [noms])] des transactions Zoomalia justifiées de cette société (toutes périodes)."""
        result = []
        if not self._has_work():
            return result
        for transaction in self.transactions:
            if self.belongs(transaction) and transaction.get("attachment_ids"):
                result.append((f"{euros(transaction['amount'])} le {day(transaction)}",
                               self.names_of(transaction), transaction["id"]))
        return result

    def _has_work(self):
        """Rien à traiter ni à contrôler : on n'interroge pas Qonto pour rien."""
        return bool(self.inside or self.in_period_justified())

    def others(self):
        """Pièces de l'autre société (un seul appel, échec compris)."""
        if self._others_error is not None:
            raise self._others_error
        if self._others is None:
            if not self._has_work():
                return []
            try:
                self._others = self._other_names()
            except Exception as e:
                self._others_error = e
                raise
        return self._others

    def used(self):
        """({n° de facture}, {n° de commande}) déjà joints, dans les deux sociétés."""
        if self._used is None:
            invoices, orders = set(), set()
            for names in [n for _, n, _ in self.attached()] + [n for _, n in self.others()]:
                for name in names:
                    key = name_key(name)
                    if key:
                        (invoices if key[0] == "FA" else orders).add(key[1])
            self._used = (invoices, orders)
        return self._used

    # -- Lecture des factures

    def order_list(self, refresh=False):
        if refresh or self._order_list is None:
            self._order_list = list(self._orders_source())
        return self._order_list

    def read_until(self, limit, refresh=False):
        """
        Lit les factures de la plus récente à la plus ancienne, une fois chacune, jusqu'à la première
        dont l'échéance précède `limit` (incluse). Renvoie les factures lues, récentes d'abord.
        """
        result = []
        for order in self.order_list(refresh):
            if order not in self._read:
                html = self._html_source(order)
                try:
                    found = parse_invoice(html)
                    found["html"] = html
                except ValueError as e:     # facture illisible : notée, jamais devinée
                    print(f"Facture Zoomalia {order} illisible : {e}")
                    found = {"order": order, "unreadable": True}
                self._read[order] = found
            result.append(self._read[order])
            if not self._read[order].get("unreadable") and self._read[order]["due"] < limit:
                break
        return result

    @staticmethod
    def debit(transaction):
        """Date du débit : `emitted_at` (jour de la carte), sinon la date de règlement."""
        text = (transaction.get("emitted_at") or transaction.get("settled_at") or "")[:10]
        return datetime.strptime(text, "%Y-%m-%d").date()

    def match(self, transaction, refresh=False):
        if transaction.get("side") == "credit":
            return {"kind": "unknown"}
        debit = self.debit(transaction)
        earliest = min(self.debit(t) for t in self.inside or [transaction])
        read = self.read_until(earliest - timedelta(days=MAX_DISTANCE), refresh)
        unreadable = [i["order"] for i in read if i.get("unreadable")]
        invoices = [i for i in read if not i.get("unreadable")]
        used_invoices, used_orders = self.used()
        candidates = [i for i in invoices
                      if same_amount(i["net"], transaction["amount"])
                      and abs((i["due"] - debit).days) <= MAX_DISTANCE
                      and i["invoice"] not in used_invoices and i["order"] not in used_orders
                      and i["order"] not in self._claimed]
        unreadable_cause = {"kind": "none", "cause": (
            f"Facture illisible : {', '.join(unreadable)} (une facture de la période n'a pas pu être lue, "
            "elle pourrait correspondre à ce débit).")}
        if unreadable:
            exact = [c for c in candidates if abs((c["due"] - debit).days) <= NEAR_DISTANCE]
            if len(candidates) != 1 or len(exact) != 1:
                return unreadable_cause
        if not candidates:
            return {"kind": "none", "cause": (
                f"Aucune facture Zoomalia de {euros(transaction['amount'])} avec une échéance à {MAX_DISTANCE} jours "
                f"au plus du {day(transaction)} (pas encore émise, ou déjà jointe à une autre transaction).")}
        if len(candidates) > 1:
            near = [c for c in candidates if abs((c["due"] - debit).days) <= NEAR_DISTANCE]
            if len(near) != 1:
                orders = ", ".join(f"{c['order']} (échéance {telecom.fr_date(c['due'])})" for c in candidates)
                return {"kind": "none", "cause": (
                    f"Plusieurs factures Zoomalia possibles pour {euros(transaction['amount'])} : {orders}.")}
            candidates = near
        elif abs((candidates[0]["due"] - debit).days) > NEAR_DISTANCE and self._taken_by_another(candidates[0], transaction):
            return {"kind": "none", "cause": (
                f"La seule facture Zoomalia de {euros(transaction['amount'])} ({candidates[0]['order']}, échéance "
                f"{telecom.fr_date(candidates[0]['due'])}) correspond mieux à une autre transaction du même montant.")}
        chosen = candidates[0]
        path = os.path.join(self._tmp, f"Zoomalia_{chosen['invoice']}.pdf")
        self._render(chosen["html"], path)
        text = sources.pdf_text(path)
        if chosen["order"] not in text or not amount_in(text, chosen["net"]):
            return {"kind": "none", "invoice": chosen, "cause": (
                f"PDF illisible : la facture {chosen['invoice']} (commande {chosen['order']}) "
                "n'a pas pu être rendue en PDF correctement.")}
        return {"kind": "ok", "invoice": chosen, "file": path, "total": chosen["net"]}

    def _taken_by_another(self, invoice, transaction):
        """Une AUTRE transaction à traiter, du même montant, à 3 jours au plus de l'échéance : elle la prendra."""
        return any(other["id"] != transaction["id"] and other.get("side") != "credit"
                   and same_amount(invoice["net"], other["amount"])
                   and abs((invoice["due"] - self.debit(other)).days) <= NEAR_DISTANCE
                   for other in self.inside)

    def _attach(self, transaction, found):
        done = super()._attach(transaction, found)
        if done and found.get("invoice"):
            self._claimed.add(found["invoice"]["order"])
        return done

    # -- Décision

    def decision_item(self, transaction, found):
        invoice = found.get("invoice")
        reference = f"Facture n° {invoice['invoice']}" if invoice else \
            f"Référence Qonto {sources.normalize(transaction.get('reference')) or 'vide'}"
        item = self.item(transaction, found, reference)
        item["links"] = [{"href": ORDERS_URL, "label": "Voir mes commandes Zoomalia"}]
        return item

    def link(self, transaction, found):
        invoice = found.get("invoice") if found else None
        return f"{ORDERS_URL} (facture {invoice['invoice']})" if invoice else ORDERS_URL

    # -- Contrôle des justificatifs déjà joints (Z-F6)

    def problem(self, transaction, names):
        duplicate = super().problem(transaction, names)
        if duplicate:
            return duplicate
        mine = {key for key in map(name_key, names) if key}
        if not mine:
            return None
        canonical = self._canonical
        wanted = {canonical(k) for k in mine}
        try:
            for where, other, other_id in self.attached():
                if other_id != transaction["id"] and wanted & {canonical(k) for k in map(name_key, other) if k}:
                    return f"la même facture Zoomalia est déjà jointe à la transaction de {where}"
            for where, other in self.others():
                if wanted & {canonical(k) for k in map(name_key, other) if k}:
                    return f"la même facture Zoomalia est déjà jointe à une transaction de l'autre société ({where})"
        except Exception as e:  # pièces de l'autre société illisibles : pas de faux positif
            print(f"Contrôle Zoomalia : comparaison impossible ({type(e).__name__}: {e})")
        return None

    def _canonical(self, key):
        """Une facture a deux noms possibles (n° de facture, n° de commande) : on ramène au n° de commande."""
        if key[0] == "FA":
            for invoice in self._read.values():
                if invoice["invoice"] == key[1]:
                    return ("CMD", invoice["order"])
        return key
