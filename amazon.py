"""
Justificatifs Amazon (spec 001), sur le socle commun `sources` (spec 002, B1).

Retrouve la facture Amazon de chaque transaction Qonto sans justificatif et la
joint par l'API. L'association se fait par la « référence de paiement » : la fin
de la référence Qonto (« 406-5893060-4448314 AMZN Mktp FR 5SC0HUQNCTU0ODQ4 »)
figure dans le PDF de la facture.

- F1 : repérer les transactions Amazon sans justificatif, dans la période
  (mois généré) ; le hors période est ignoré (spec 008, annule A1).
- F2 : facture trouvée et montant identique → jointe sans rien demander.
- F3 : sinon → décision regroupée par société (A3), sans délai (A4).
- F4 : amazon.fr dans Google Chrome installé, profil réservé à l'application
  (commun aux sites de justificatifs depuis la spec 002, B2).
"""

import datetime
import os
import re
import tempfile
import time
from urllib.parse import urlparse

import browser as chrome
import decision
import sources
from sources import (day, euros, fetch_transactions, month_label, normalize,  # noqa: F401 (API publique)
                     pdf_text, transaction_month)

ORDER_RE = r"[A-Z0-9]{3}-\d{7}-\d{7}"
REFERENCE_RE = re.compile(r"^(" + ORDER_RE + r") (AMZN Mktp FR|Amazon\.fr|Amazon Prime FR|AMZNBusiness) (\S+)$", re.IGNORECASE)

ORDERS_URL = "https://www.amazon.fr/gp/css/order-history"
ORDER_URL = "https://www.amazon.fr/gp/your-account/order-details?orderID={}"
ASK_INVOICE_URL = "https://www.amazon.fr/gp/help/contact/contact.html?orderID={}"
HISTORY_URL = "https://www.amazon.fr/your-orders/orders?timeFilter=year-{year}&startIndex={start}"
SUMMARY_URL = "https://www.amazon.fr/gp/css/summary/print.html?orderID={}"
SUMMARY_PATH = "/gp/css/summary/print.html"
CARD_SELECTOR = ".order-card, .js-order-card"
HISTORY_CONTAINER = ".your-orders-content-container"

PROFILE_DIR = chrome.PROFILE_DIR


# --- F1 : reconnaître et trier --------------------------------------------

def parse_reference(reference):
    """(n° de commande, canal, référence de paiement) ou None."""
    match = REFERENCE_RE.match(normalize(reference))
    if not match:
        return None
    return match.group(1).upper(), match.group(2), match.group(3)


# Débits Amazon sans n° de commande cherchés dans l'historique (spec 012, F-F5) : jamais AWS ni une
# référence qui cite une commande sous un canal inconnu.
HISTORY_ISSUER_RE = re.compile(r"AMAZON PAYMENTS|AMAZON PRIME|AMZN MKTP|AMAZON\.FR|AMZNBUSINESS|AMAZON EU SARL")


def history_candidate(transaction):
    if re.search(ORDER_RE, normalize(transaction.get("reference")).upper()):
        return False
    issuer = sources.issuer(transaction)
    return "WEB SERVICES" not in issuer and "AWS" not in issuer.split() and bool(HISTORY_ISSUER_RE.search(issuer))


def is_amazon(transaction):
    reference = normalize(transaction.get("reference")).upper()
    return ("AMAZON" in sources.issuer(transaction) or "AMZN" in reference
            or parse_reference(transaction.get("reference")) is not None)


def split_by_period(transactions, year, month):
    """Transactions Amazon sans justificatif : (dans la période, hors période)."""
    return sources.split_by_period(transactions, year, month, is_amazon)


# --- Lecture des PDF ----------------------------------------------------------

def _amount(text):
    return sources.amount_fr(text)


PAYMENT_REF_RE = re.compile(r"R[ée]f[ée]rence de paiement\s*:?\s*([A-Za-z0-9]{8,})")
# Montant français « 1 371,00 € » / « 40,48 EUR », ou « EUR 69.90 » (devise devant, point décimal : abonnements Prime).
AMOUNT = r"(?:(-?[\d  .]*\d,\d{2})\s*(?:€|EUR\b)|EUR\s*(-?\d[\d ]*\.\d{2})(?!\d))"
# Intitulés du total d'un document : français (Amazon), allemand, anglais et français (vendeurs tiers).
STRONG_TOTAL_RE = re.compile(
    r"(?:Total à payer|Rechnungsbetrag|Gesamtpreis(?:\s+Euro)?(?:\s+EUR)?|Montant total|Facture Total|Avoir Total"
    r"|Invoice Total|Invoice amount|Total payable)\s*:?\s*" + AMOUNT,
    re.IGNORECASE)
WEAK_TOTAL_RE = re.compile(r"\bTotal\s*:?\s*" + AMOUNT, re.IGNORECASE)
NEGATIVE_AMOUNT_RE = re.compile(r"(?<![\d,.])-\s?([\d  .]*\d,\d{2})\s*€")
# Titre d'avoir : une ligne entière (« STORNO-RECHNUNG », « AVOIR »…), jamais un mot dans une phrase
# (« Aucun avoir ne sera émis sans retour » figure sur des factures).
CREDIT_TITLE_RE = re.compile(r"^\s*(?:STORNO(?:-?RECHNUNG)?|GUTSCHRIFT|CREDIT NOTE|NOTE DE CR[ÉE]DIT|AVOIR|FACTURE D'AVOIR)\s*:?\s*$",
                             re.IGNORECASE | re.MULTILINE)
INVOICE_NUMBER_RE = re.compile(r"Num[ée]ro de la facture\s*:?\s*([A-Z0-9-]{6,})")


def _match_amount(match, first=1):
    """Valeur d'un montant reconnu par `AMOUNT` (groupes `first` et `first + 1`), signe compris."""
    french, dotted = match.group(first), match.group(first + 1)
    return _amount(french) if french is not None else float(dotted.replace(" ", ""))


def _invoice_block_total(block):
    total = (re.search(r"Total à payer\s+" + AMOUNT, block)
             or re.search(r"(?:Facture|Avoir)\s+Total\s+" + AMOUNT, block))
    return abs(_match_amount(total)) if total else None


def parse_invoices(text):
    """
    Spec 005, E-F1 : [(référence de paiement, total)] d'un PDF, une entrée par facture.
    Chaque facture commence à « Référence de paiement » et va jusqu'à la suivante.
    Sans aucune référence : une seule entrée (None, total lu dans tout le texte).
    """
    starts = list(PAYMENT_REF_RE.finditer(text))
    if not starts:
        total = _invoice_block_total(text)
        return [(None, total if total is not None else (_strong_totals(text) or [None])[0])]
    result = []
    for index, match in enumerate(starts):
        end = starts[index + 1].start() if index + 1 < len(starts) else len(text)
        result.append((match.group(1), _invoice_block_total(text[match.start():end])))
    return result


SUMMARY_ORDER_RE = re.compile(r"Num[ée]ro de commande\s*:?\s*(" + ORDER_RE + ")", re.IGNORECASE)
SUMMARY_TOTAL_RE = re.compile(r"Montant total TTC\s*:?\s*" + AMOUNT, re.IGNORECASE)
SUMMARY_DISCOUNT_RE = re.compile(r"Bon de r[ée]duction\s*:?\s*" + AMOUNT, re.IGNORECASE)


def parse_order_summary(text, order=None):
    """
    Spec 013, F-G2 : « Montant total TTC » (payé) et « Bon de réduction » (None s'il n'y en a pas) du récapitulatif
    imprimable d'une commande, lus dans le texte affiché. None si la page n'est pas lisible : numéro de commande
    (celui de `order` quand il est donné) ou « Montant total TTC » absent.
    """
    if not text:
        return None
    number = SUMMARY_ORDER_RE.search(text)
    if not number or (order and number.group(1) != order):
        return None
    total = SUMMARY_TOTAL_RE.search(text)
    if not total:
        return None
    discount = SUMMARY_DISCOUNT_RE.search(text)
    return {"total": abs(_match_amount(total)), "discount": abs(_match_amount(discount)) if discount else None}


def parse_invoice_numbers(text):
    """N° de chaque facture d'un PDF (même découpage que `parse_invoices`), None si illisible."""
    starts = list(PAYMENT_REF_RE.finditer(text))
    if not starts:
        number = INVOICE_NUMBER_RE.search(text)
        return [number.group(1) if number else None]
    numbers = []
    for index, match in enumerate(starts):
        end = starts[index + 1].start() if index + 1 < len(starts) else len(text)
        number = INVOICE_NUMBER_RE.search(text[match.start():end])
        numbers.append(number.group(1) if number else None)
    return numbers


def parse_invoice(text):
    """(référence de paiement, total) de la première facture d'un texte."""
    return parse_invoices(text)[0]


def _strong_totals(text):
    return [abs(_match_amount(m)) for m in STRONG_TOTAL_RE.finditer(text)]


class Document:
    """Un PDF de la commande : ses factures (référence, total) et ce qu'il cite (spec 005)."""

    def __init__(self, path, invoices, orders=None, amounts=None, negative=None, credit=False, numbers=None):
        self.path = path
        self.numbers = list(numbers or [])      # n° de chaque facture (même ordre que `invoices`), None si illisible
        self.invoices = list(invoices)          # [(référence ou None, total ou None)]
        self.orders = orders                    # n° de commande cités ; None : texte non lu
        self.amounts = amounts or []            # totaux lus sous un intitulé connu (valeur absolue)
        self.negative = negative or []          # tout montant précédé de « - » (valeur absolue)
        self.credit = credit

    @property
    def has_reference(self):
        return any(reference for reference, _ in self.invoices)

    @classmethod
    def from_text(cls, path, text):
        strong = _strong_totals(text)
        weak = [] if strong else [abs(_match_amount(m)) for m in WEAK_TOTAL_RE.finditer(text)]
        negative = [abs(_amount(m.group(1))) for m in NEGATIVE_AMOUNT_RE.finditer(text)]
        signed = [(m.group(1) or m.group(2)).strip().startswith("-") for m in STRONG_TOTAL_RE.finditer(text)]
        return cls(path, parse_invoices(text),
                   orders={o.upper() for o in re.findall(ORDER_RE, text)},
                   amounts=strong or weak, negative=negative,
                   credit=any(signed) or bool(CREDIT_TITLE_RE.search(text)),
                   numbers=parse_invoice_numbers(text))

    def carries(self, amount, refund):
        """Montant exact de la transaction parmi les totaux connus (un avoir : ou tout montant « - »)."""
        known = self.amounts + [t for _, t in self.invoices if t is not None]
        if known:      # un total lu sous un intitulé connu fait foi : pas de repli sur une ligne d'article
            return any(sources.same_amount(a, amount) for a in known)
        return refund and any(sources.same_amount(a, amount) for a in self.negative)


def as_document(item):
    """Accepte un Document ou l'ancien tuple (chemin, référence, total)."""
    if isinstance(item, Document):
        return item
    path, reference, total = item[:3]
    return Document(path, [(reference, total)], amounts=[total] if total is not None else [], credit=None)


# --- F4 : amazon.fr ---------------------------------------------------------

class AmazonLoginRequired(Exception):
    pass


class AmazonBrowser(chrome.SiteBrowser):
    """amazon.fr dans la session Chrome commune."""

    name = "Amazon"
    home_url = ORDERS_URL

    def _on_login_page(self):
        return "/ap/" in self._page.url

    SESSION_COOKIES = ("at-acbfr", "sess-at-acbfr")

    def _session_cookies(self):
        """Cookies de session amazon.fr, lus dans la session (sans requête réseau)."""
        return {c.get("name"): c.get("value") for c in self.context.cookies("https://www.amazon.fr")
                if c.get("name") in self.SESSION_COOKIES}

    def _begin_wait(self):
        self._cookies_before = self._session_cookies()

    def _connected(self):
        """
        Cookie de session apparu ou renouvelé depuis le début de l'attente (le profil
        garde un ancien cookie même expiré côté Amazon), sur une page ordinaire
        de www.amazon.fr : jamais sur une page de connexion ou de vérification.
        """
        url = urlparse(self._page.url)
        if url.netloc != "www.amazon.fr" or url.path.startswith(("/ap/", "/ax/", "/errors/")):
            return False
        now = self._session_cookies()
        return any(now.get(name) and now.get(name) != getattr(self, "_cookies_before", {}).get(name)
                   for name in self.SESSION_COOKIES)

    def invoice_links(self, order_id):
        links = self._page.evaluate("""async (order) => {
            const r = await fetch('/your-orders/invoice/popover?orderId=' + order, { credentials: 'include' });
            if (r.url.includes('/ap/signin')) return null;
            const d = new DOMParser().parseFromString(await r.text(), 'text/html');
            return [...d.querySelectorAll('a')].map(a => a.getAttribute('href'))
                .filter(h => h && (h.includes('/documents/download/') || h.includes('/generated_invoices')));
        }""", order_id)
        if links is None:
            raise AmazonLoginRequired()
        return ["https://www.amazon.fr" + h if h.startswith("/") else h for h in links]

    def order_card_texts(self, year, start_index):
        """
        Spec 012, F-F5 : texte affiché de chaque commande d'une page de l'historique (10 par page). Le contenu est
        déchiffré par la page elle-même : on lit la page rendue, pas le HTML brut.
        """
        self._page.goto(HISTORY_URL.format(year=year, start=start_index), wait_until="domcontentloaded")
        if "/ap/" in self._page.url:
            raise AmazonLoginRequired()
        if "/your-orders" not in urlparse(self._page.url).path:     # captcha, erreur : jamais pris pour une liste vide
            raise IOError(f"historique des commandes non affiché ({urlparse(self._page.url).path})")
        try:
            self._page.wait_for_selector(HISTORY_CONTAINER, timeout=15000)
        except Exception:
            raise IOError("historique des commandes non affiché (délai dépassé)")
        try:
            self._page.wait_for_selector(CARD_SELECTOR, timeout=5000)
        except Exception:
            pass
        texts = self._page.evaluate("(sel) => [...document.querySelectorAll(sel)].map(e => e.innerText)", CARD_SELECTOR)
        if texts:
            return texts
        # Liste vide : seulement si le compteur « N commandes passées » dit qu'on a dépassé la dernière commande.
        count = HISTORY_COUNT_RE.search(self._page.evaluate("(sel) => document.querySelector(sel).innerText",
                                                            HISTORY_CONTAINER) or "")
        if count and start_index >= int(count.group(1)):
            return []
        raise IOError("historique des commandes illisible (aucune commande affichée)")

    _summary_order = None   # pendant l'attente de connexion du récapitulatif (spec 013)

    def _logged_in(self):
        if self._summary_order:
            url = urlparse(self._page.url)
            return url.netloc == "www.amazon.fr" and url.path == SUMMARY_PATH
        url = self._page.url
        return "/ap/" not in url and ("order-history" in url or "/your-orders" in url)

    def _after_login(self):
        target = SUMMARY_URL.format(self._summary_order) if self._summary_order else self.home_url
        self._page.goto(target, wait_until="domcontentloaded")
        return True

    def open_summary(self, order):
        """
        Amazon redemande la connexion pour le récapitulatif quand elle date de plus d'une heure
        (`max_auth_age=3600`), alors que l'historique reste ouvert : `open()` n'y suffit pas.
        On affiche la fenêtre sur le récapitulatif et on attend qu'il s'affiche (spec 013).
        """
        self.session.show()
        self._page = self.session.page(self.name)
        self._summary_order = order
        try:
            self._page.goto(SUMMARY_URL.format(order), wait_until="domcontentloaded")
            if self._logged_in():
                return
            self.notify(f"{self.name} : Amazon redemande la connexion pour le récapitulatif de la commande {order}. "
                        "Connecte-toi dans la fenêtre Chrome ouverte, l'application attend.")
            self._wait_login()
            self.notify(f"{self.name} : connexion détectée, reprise.")
        finally:
            self._summary_order = None

    def order_summary(self, order):
        """
        Spec 013, F-G2 : une seule lecture du récapitulatif imprimable : (texte affiché, PDF ou None).
        Le PDF est celui de la page qui a été lue ; None si Chrome n'a pas pu l'imprimer.
        """
        self._page = self.session.page(self.name)       # recréé si la session a été relancée
        self._page.goto(SUMMARY_URL.format(order), wait_until="domcontentloaded")
        url = urlparse(self._page.url)
        if url.path.startswith("/ap/"):
            raise AmazonLoginRequired()
        if url.netloc != "www.amazon.fr" or url.path != SUMMARY_PATH:   # captcha, erreur : jamais pris pour le récapitulatif
            raise IOError(f"récapitulatif de commande non affiché ({url.netloc}{url.path})")
        text = self._page.evaluate("() => document.body.innerText")
        try:
            data = self._page.pdf(format="A4", print_background=True)
        except Exception:
            import base64
            client = self.context.new_cdp_session(self._page)
            try:
                data = base64.b64decode(client.send("Page.printToPDF", {
                    "printBackground": True, "paperWidth": 8.27, "paperHeight": 11.69})["data"])
            finally:
                client.detach()
        return text, (data if data and data.startswith(b"%PDF") else None)


    def download(self, url, dest, attempts=3, pause=3.0):
        """Télécharge un PDF ; Amazon répond parfois 503 quand les demandes s'enchaînent : on réessaie."""
        for attempt in range(attempts):
            response = self.context.request.get(url, timeout=60000)
            body = response.body()
            if response.ok and body.startswith(b"%PDF"):
                with open(dest, "wb") as handle:
                    handle.write(body)
                return
            if response.status not in (429, 500, 502, 503, 504) or attempt == attempts - 1:
                raise IOError(f"téléchargement refusé ({response.status})")
            time.sleep(pause * (attempt + 1))


_browser = None


def browser():
    """Une seule session Amazon pour toutes les sociétés."""
    global _browser
    if _browser is None:
        _browser = AmazonBrowser()
        _browser.open()
    return _browser


def close_browser():
    """Ferme la session Chrome commune (fin du traitement)."""
    global _browser
    _browser = None
    chrome.SESSION.close()


# --- F-F5 : historique des commandes (spec 012) -----------------------------

CARD_DATE_RE = re.compile(r"COMMANDE EFFECTU[ÉE]E LE\s+(\d{1,2})\s+(\S+)\s+(\d{4})", re.IGNORECASE)
CARD_TOTAL_RE = re.compile(r"\bTOTAL\s+([\d  .]*\d,\d{2})\s*€", re.IGNORECASE)
CARD_ORDER_RE = re.compile(r"N°\s*DE COMMANDE\s+(" + ORDER_RE + ")", re.IGNORECASE)
HISTORY_BEFORE, HISTORY_AFTER = 30, 2       # jours avant / après le débit
HISTORY_PAGE = 10
HISTORY_MAX_PAGES = 60
HISTORY_COUNT_RE = re.compile(r"(\d+)\s+commandes?\s+pass[ée]es?", re.IGNORECASE)


def parse_order_card(text):
    """{order, date, total} d'une carte de l'historique ; None si annulée (sans total) ou illisible."""
    text = normalize(text)
    date, total, order = CARD_DATE_RE.search(text), CARD_TOTAL_RE.search(text), CARD_ORDER_RE.search(text)
    if not (date and total and order):
        return None
    month = date.group(2).lower().rstrip(".")
    months = [m.lower() for m in sources.MONTHS]
    if month not in months:
        return None
    return {"order": order.group(1).upper(),
            "date": datetime.date(int(date.group(3)), months.index(month) + 1, int(date.group(1))),
            "total": abs(_amount(total.group(1)))}


def collect_history(fetch_page, date_from, date_to):
    """
    Commandes passées entre `date_from` et `date_to` (incluses). `fetch_page(année, début)` renvoie le texte
    des cartes d'une page ; les pages vont de la plus récente à la plus ancienne : on s'arrête dès qu'on
    est avant la fenêtre, et on couvre l'année précédente quand la fenêtre chevauche janvier.
    """
    found = []
    for year in range(date_to.year, date_from.year - 1, -1):
        for page in range(HISTORY_MAX_PAGES):
            texts = fetch_page(year, page * HISTORY_PAGE)
            if not texts:
                break
            orders = [o for o in (parse_order_card(t) for t in texts) if o]
            found += [o for o in orders if date_from <= o["date"] <= date_to]
            if orders and min(o["date"] for o in orders) < date_from:
                break
        else:
            raise IOError(f"historique {year} trop long ({HISTORY_MAX_PAGES} pages lues)")
    return found


# --- F2 / F3 : associer, joindre, décider ------------------------------------

def _parts_detail(parts, total, amount, refund):
    shown = " + ".join(euros(t) if t is not None else "illisible" for t in parts)
    word = "remboursés" if refund else "débités"
    if len(parts) == 1:
        return None
    return (f"{len(parts)} {'avoirs' if refund else 'factures'} : {shown} = "
            f"{euros(total) if total is not None else 'montant illisible'} sur {euros(amount)} {word}")


MAX_UNITS = 16          # au-delà : règle par référence de paiement (spec 012, « Ce qu'on ne fait pas »)
SEARCH_LIMIT = 200000   # garde-fou de la recherche de répartitions ; au-delà : règle par référence


class Unit:
    """Une facture (ou un avoir) lisible d'une commande : un bloc de PDF (spec 012, F-F1)."""

    def __init__(self, document, index, reference, total, number):
        self.document = document
        self.path = document.path
        self.reference = reference
        self.total = total
        self.number = number
        self.key = number or (document.path, index)
        self.cents = None if total is None else int(round(total * 100))

    @property
    def loose(self):
        return not self.reference


def order_units(documents):
    """Toutes les factures des documents d'une commande, une même facture (même n°) une seule fois."""
    units, seen = [], set()
    for document in documents:
        for index, (reference, total) in enumerate(document.invoices):
            if total is None and not reference and document.amounts:
                total = document.amounts[0]
            number = document.numbers[index] if index < len(document.numbers) else None
            unit = Unit(document, index, reference, total, number)
            if unit.key in seen:
                continue
            seen.add(unit.key)
            units.append(unit)
    return units


def _type_ok(document, refund):
    """Une facture pour un débit, un avoir pour un remboursement (ancien format de tuple : type inconnu, accepté)."""
    return document.credit is None or document.credit == refund


def _eligible(units, order, refund, used, used_units):
    """Factures utilisables pour un rapprochement par somme : total lisible, bon type, pas déjà jointes."""
    result = []
    for unit in units:
        if unit.cents is None or unit.cents <= 0 or not _type_ok(unit.document, refund) or unit.key in used_units:
            continue
        if unit.loose and (not unit.document.orders or order not in unit.document.orders or unit.path in used):
            continue
        result.append(unit)
    return result


class _TooMany(Exception):
    pass


def _subsets(units, target, budget):
    """Tous les groupes de `units` dont la somme (en centimes) est exactement `target`."""
    found = []

    def walk(start, remaining, chosen):
        budget[0] += 1
        if budget[0] > SEARCH_LIMIT:
            raise _TooMany()
        if remaining == 0:
            found.append(tuple(chosen))
            return
        for index in range(start, len(units)):
            if units[index].cents <= remaining:
                chosen.append(units[index])
                walk(index + 1, remaining - units[index].cents, chosen)
                chosen.pop()
    walk(0, target, [])
    return found


def _agreement(subset, payment_ref):
    return sum(1 for u in subset if payment_ref and u.reference and u.reference.upper() == payment_ref.upper())


def _cents(transaction):
    return int(round(abs(float(transaction["amount"])) * 100))


def _payment_ref(transaction):
    parsed = parse_reference(transaction.get("reference"))
    return parsed[2] if parsed else None


def plan_order(transactions, units, info=None):
    """
    Spec 012, F-F1 : répartit les factures `units` entre les `transactions` d'une commande.
    Renvoie {id: ("ok", [Unit]) | ("none", None) | ("ambiguous", None)}.
    `info["incomplete"]` passe à True quand aucune répartition complète n'existe (spec 013, F-G1).
    """
    refs = {t["id"]: _payment_ref(t) for t in transactions}
    budget = [0]
    try:
        solutions = []

        def assign(index, free, chosen):
            if index == len(transactions):
                solutions.append(list(chosen))
                return
            for subset in _subsets(free, _cents(transactions[index]), budget):
                taken = {id(u) for u in subset}
                assign(index + 1, [u for u in free if id(u) not in taken], chosen + [subset])
        assign(0, list(units), [])

        if solutions:
            def score(solution):
                return sum(_agreement(s, refs[t["id"]]) for s, t in zip(solution, transactions))
            best = max(score(s) for s in solutions)
            solutions = [s for s in solutions if score(s) == best]
            plan = {}
            for index, transaction in enumerate(transactions):
                same = {frozenset(id(u) for u in s[index]) for s in solutions}
                plan[transaction["id"]] = (("ok", list(solutions[0][index])) if len(same) == 1
                                           else ("ambiguous", None))
            return plan

        if info is not None:
            info["incomplete"] = True
        # Aucune répartition complète : chaque transaction seule, sans reprendre ce qu'une autre a pris.
        # Celle dont la référence confirme un groupe passe d'abord.
        candidates = {}
        for transaction in transactions:
            subsets = _subsets(units, _cents(transaction), budget)
            candidates[transaction["id"]] = max((_agreement(s, refs[transaction["id"]]) for s in subsets), default=0)
        plan, taken = {}, set()
        # Les débits déjà justifiés (ou d'une autre période) passent en premier : ils gardent leurs factures.
        for transaction in sorted(transactions, key=lambda t: (not t.get("_consumer"), -candidates[t["id"]])):
            free = [u for u in units if id(u) not in taken]
            subsets = _subsets(free, _cents(transaction), budget)
            if len(subsets) > 1:
                best = max(_agreement(s, refs[transaction["id"]]) for s in subsets)
                subsets = [s for s in subsets if _agreement(s, refs[transaction["id"]]) == best]
            if not subsets:
                plan[transaction["id"]] = ("none", None)
            elif len(subsets) == 1:
                plan[transaction["id"]] = ("ok", list(subsets[0]))
                taken.update(id(u) for u in subsets[0])
            else:
                plan[transaction["id"]] = ("ambiguous", None)
        return plan
    except _TooMany:    # trop de combinaisons : règle par référence de paiement (spec 005)
        return {t["id"]: ("none", None) for t in transactions}


def plan_gap(transactions, units, summary, order, owners=None):
    """
    Spec 013, F-G1 : l'écart entre les factures et le total payé d'une commande est expliqué par le « Bon de réduction »
    du récapitulatif. `transactions` : TOUS les débits connus de la commande ; `units` : TOUTES ses factures (même déjà
    jointes) ; `owners` : {chemin de PDF: id du débit auquel il est joint} (une facture déjà jointe reste à son débit).
    Renvoie {"state": "ok" | "ambiguous" | "none", "gap": G en euros ou None, "plan": {id: (factures, absorbe l'écart)}}.
    Un seul débit reçoit des factures valant son montant + G, chaque autre son montant exact ; toutes les factures sont
    attribuées. Plusieurs répartitions (après départage par la référence de paiement) : "ambiguous".
    """
    none = {"state": "none", "gap": None, "plan": {}}
    units = [u for u in units if _type_ok(u.document, False)]
    if not units or not summary or summary.get("total") is None or summary.get("discount") is None:
        return none
    if len(units) > MAX_UNITS or any(u.cents is None or u.cents <= 0 for u in units):
        return none
    if any(u.loose and (not u.document.orders or order not in u.document.orders) for u in units):
        return none
    paid = int(round(summary["total"] * 100))
    if sum(_cents(t) for t in transactions) != paid:
        return none
    gap = sum(u.cents for u in units) - paid
    if gap <= 0 or gap > int(round(summary["discount"] * 100)):
        return none
    refs = {t["id"]: _payment_ref(t) for t in transactions}
    owners = owners or {}
    budget = [0]
    solutions = []
    try:
        for absorber in range(len(transactions)):
            def assign(index, free, chosen):
                if index == len(transactions):
                    solutions.append((absorber, list(chosen)))
                    return
                transaction = transactions[index]
                mine = [u for u in free if owners.get(u.path) in (None, transaction["id"])]
                target = _cents(transaction) + (gap if index == absorber else 0)
                for subset in _subsets(mine, target, budget):
                    if any(owners.get(u.path) == transaction["id"] and u not in subset for u in free):
                        continue
                    taken = {id(u) for u in subset}
                    assign(index + 1, [u for u in free if id(u) not in taken], chosen + [subset])
            assign(0, list(units), [])
    except _TooMany:
        return none
    if not solutions:
        return {"state": "none", "gap": gap / 100, "plan": {}}

    def score(solution):
        return sum(_agreement(s, refs[t["id"]]) for s, t in zip(solution[1], transactions))
    best = max(score(s) for s in solutions)
    solutions = [s for s in solutions if score(s) == best]
    if len(solutions) > 1:
        return {"state": "ambiguous", "gap": gap / 100, "plan": {}}
    absorber, chosen = solutions[0]
    return {"state": "ok", "gap": gap / 100,
            "plan": {t["id"]: (list(s), index == absorber) for index, (t, s) in enumerate(zip(transactions, chosen))}}


def _ok(order, units):
    files = []
    for unit in units:
        if unit.path not in files:
            files.append(unit.path)
    parts = [u.total for u in units]
    found = {"kind": "ok", "order": order, "file": files[0], "files": files, "total": sum(parts), "parts": parts,
             "units": [u.key for u in units]}
    if all(u.loose for u in units):
        found["seller"] = True
    return found


def find_invoice(transaction, invoices_for_order, used=(), siblings=None, used_units=(), gap_context=None):
    """
    Cherche la facture d'une transaction. Renvoie un dict :
    kind = ok | partial | none | noref | ambiguous | unknown, plus `file` (premier PDF), `files`
    (tous les PDF à joindre, une fois chacun), `total`, `order`.
    `invoices_for_order(order)` renvoie [Document ou (chemin, référence, total), ...].
    `used` : PDF déjà joints à une autre transaction (spec 005, E-F2) ; `used_units` : factures déjà jointes.
    `siblings` : les transactions de la même commande traitées dans l'exécution (spec 012, F-F1).
    `gap_context` : (lecteur de récapitulatif, débits connus de la commande, {PDF: débit}) pour F-G1 (spec 013) ;
    sans lui, la remise Amazon hors facture n'est jamais cherchée.
    """
    parsed = parse_reference(transaction.get("reference"))
    if not parsed:
        return {"kind": "unknown", "order": None}
    order, _, payment_ref = parsed
    documents = [as_document(d) for d in invoices_for_order(order)]
    if not documents:
        return {"kind": "none", "order": order}
    return match_order(transaction, order, payment_ref, documents, siblings, used, used_units, gap_context)


def match_order(transaction, order, payment_ref, documents, siblings=None, used=(), used_units=(), gap_context=None):
    """Rapproche une transaction des factures de sa commande (`payment_ref` None : commande retrouvée par l'historique)."""
    extra = {}
    found = _match_core(transaction, order, payment_ref, documents, siblings, used, used_units, gap_context, extra)
    if found["kind"] != "ok":
        found.update(extra)
    return found


def _try_gap(transaction, order, units, gap_context, extra):
    """Spec 013, F-G1 : renvoie un résultat « ok » enrichi (écart, récapitulatif) ou None ; note la remise lue dans `extra`."""
    read_summary, known, owners = gap_context
    candidates = [u for u in units if _type_ok(u.document, False)]
    if (not known or any(u.cents is None for u in candidates)
            or sum(u.cents for u in candidates) <= sum(_cents(t) for t in known)):
        return None             # pas d'écart possible : inutile de lire le récapitulatif
    summary = read_summary(order)
    if not summary:
        return None
    if summary.get("discount") and sum(_cents(t) for t in known) == int(round(summary["total"] * 100)):
        extra["discount"] = summary["discount"]
    result = plan_gap(known, units, summary, order, owners)
    if result["state"] != "ok" or transaction["id"] not in result["plan"]:
        return None
    chosen, absorbs = result["plan"][transaction["id"]]
    found = _ok(order, chosen)
    if absorbs:
        found.update(gap=result["gap"], summary=summary)
    return found


def _match_core(transaction, order, payment_ref, documents, siblings, used, used_units, gap_context, extra):
    amount = abs(float(transaction["amount"]))
    refund = transaction.get("side") == "credit"
    units = order_units(documents)
    eligible = _eligible(units, order, refund, used, used_units)

    group = [transaction]
    if payment_ref is not None:
        group = [t for t in (siblings or []) if t["id"] == transaction["id"] or (
            (t.get("side") == "credit") == refund and (parse_reference(t.get("reference")) or (None,))[0] == order)]
        if not any(t["id"] == transaction["id"] for t in group):
            group.append(transaction)
    taken = set()
    if len(eligible) <= MAX_UNITS:
        info = {}
        plan = plan_order(group, eligible, info)
        state, chosen = plan[transaction["id"]]
        if state == "ok":
            return _ok(order, chosen)
        if (info.get("incomplete") and gap_context and payment_ref is not None and not refund
                and len(units) <= MAX_UNITS):
            found = _try_gap(transaction, order, units, gap_context, extra)
            if found:
                return found
        taken = {id(u) for status, subset in plan.values() if status == "ok" for u in subset}
        if state == "ambiguous":
            return {"kind": "ambiguous", "order": order, "amount": amount,
                    "parts": [u.total for u in eligible if id(u) not in taken]}

    # Pas de somme exacte : les factures qui portent la référence de paiement (spec 005, E-F1),
    # plus les documents du vendeur sans référence qui citent la commande (spec 012, F-F2).
    mine = [u for u in units if id(u) not in taken and u.key not in used_units and _type_ok(u.document, refund) and (payment_ref is None or (
        u.reference and u.reference.upper() == payment_ref.upper()))]
    if mine:
        own = [u.total for u in mine]
        if None not in own and abs(sum(own) - amount) < 0.005:
            return _ok(order, mine)
        extras = [u for u in eligible if u.loose and id(u) not in taken and u not in mine] if payment_ref else []
        shown = mine + extras
        parts = [u.total for u in shown]
        total = None if None in parts else sum(parts)
        files = []
        for unit in shown:
            if unit.path not in files:
                files.append(unit.path)
        return {"kind": "partial", "order": order, "file": files[0], "files": files, "total": total, "parts": parts,
                "units": [u.key for u in shown], "detail": _parts_detail(parts, total, amount, refund)}

    # E-F2 : documents du vendeur sans référence de paiement, rapprochés par commande + montant exact.
    loose = [d for d in documents if not d.has_reference]
    for document in loose:
        if (document.orders and order in document.orders and document.path not in used
                and document.carries(amount, refund) and (document.credit == refund)):
            return {"kind": "ok", "order": order, "file": document.path, "files": [document.path],
                    "total": amount, "seller": True}
    found = {"kind": "noref", "order": order}
    if loose:
        def rank(d):   # cite la commande, du bon type (avoir/facture), pas encore joint
            return (not (d.orders and order in d.orders), d.credit != refund, d.path in used)
        candidate = min(loose, key=rank)
        found.update(file=candidate.path, files=[candidate.path],
                     why=_why_not(candidate, order, amount, refund, used))
    return found


def _why_not(document, order, amount, refund, used):
    """Pourquoi un document sans référence n'a pas été joint tout seul."""
    if not document.orders or order not in document.orders:
        return "le document ne cite pas le numéro de la commande"
    if document.path in used:
        return "le document est déjà joint à une autre transaction de la commande"
    if not document.carries(amount, refund):
        shown = document.amounts[:1] or [t for _, t in document.invoices if t is not None][:1]
        return (f"le montant du document ({euros(shown[0])}) diffère de {euros(amount)}" if shown
                else "le montant du document est illisible")
    if document.credit != refund:
        return "le document n'est pas " + ("un avoir" if refund else "une facture")
    return "le document ne correspond pas"


def decision_item(transaction, found):
    amount = euros(transaction["amount"])
    order = found.get("order")
    refund = transaction.get("side") == "credit"
    kind = found["kind"]
    if kind == "partial":
        what = "avoir" if refund else "facture"
        if found.get("detail"):
            cause = f"{found['detail']}. Un autre article n'a peut-être pas encore de {what}, ou le reste a été payé par chèque-cadeau."
        elif found.get("total") is not None and found["total"] < abs(float(transaction["amount"])):
            cause = f"{what.capitalize()} partielle : {euros(found['total'])} sur {amount} {'remboursés' if refund else 'débités'}. Un autre article n'a pas encore de {what}."
        else:
            cause = f"Montant différent : {what} de {euros(found['total']) if found.get('total') is not None else 'montant illisible'} pour {amount} {'remboursés' if refund else 'débités'}. Le reste a peut-être été payé par chèque-cadeau."
        choices = [decision.ATTACH, decision.RETRY]
    elif kind == "ok":
        what = "L'avoir" if refund else "La facture"
        cause = f"{what} a été trouvé{'' if refund else 'e'} ({euros(found['total']) if found.get('total') is not None else amount}), mais l'ajout dans Qonto a échoué en partie."
        choices = [decision.ATTACH, decision.RETRY]
    elif kind == "none":
        cause = "Aucun avoir pour cette commande sur Amazon." if refund else "Aucune facture pour cette commande sur Amazon."
        choices = [decision.RETRY]
    elif kind == "noref":
        cause = "Des factures existent pour cette commande, mais aucune ne porte la référence de paiement de cette transaction."
        choices = [decision.RETRY]
        if found.get("why"):
            cause += f" Document sans référence de paiement : {found['why']}."
        if found.get("file"):
            choices = [decision.ATTACH, decision.RETRY]
    elif kind == "ambiguous":
        cause = (f"Plusieurs combinaisons de factures de la commande donnent exactement {amount} : "
                 "rien n'est joint sans ton choix."
                 + (f" Factures restantes : {' + '.join(euros(t) for t in found['parts'])}." if found.get("parts") else ""))
        choices = [decision.RETRY]
    elif kind == "history":
        candidates = found.get("candidates") or []
        if candidates:
            shown = ", ".join(f"{c['order']} du {c['date'].strftime('%d/%m/%Y')} ({euros(c['total'])})" for c in candidates)
            cause = f"Référence Qonto sans numéro de commande. Plusieurs commandes Amazon ont ce montant : {shown}."
        else:
            cause = (f"Référence Qonto sans numéro de commande (« {normalize(transaction.get('reference')) or 'vide'} »). "
                     f"Aucune commande Amazon du {found['window'][0].strftime('%d/%m')} au "
                     f"{found['window'][1].strftime('%d/%m/%Y')} n'a un total de {amount}.")
        choices = [decision.RETRY]
    else:
        cause = f"Référence Qonto non reconnue : « {normalize(transaction.get('reference')) or 'vide'} » ({normalize(transaction.get('label'))}). Impossible de retrouver la commande."
        choices = [decision.RETRY]
    if found.get("discount") and kind in ("partial", "noref", "none", "ambiguous"):
        cause += (f" Le récapitulatif de la commande indique une remise de {euros(found['discount'])}, "
                  "mais elle ne permet pas de conclure.")
    item = {
        "id": transaction["id"],
        "source": "Amazon",
        "amount": ("+" if refund else "") + amount,
        "date": day(transaction),
        "order": order,
        "cause": cause,
        "severity": "partial" if kind == "partial" else "missing",
        "orderUrl": ORDER_URL.format(order) if order else ORDERS_URL,
        "askUrl": ASK_INVOICE_URL.format(order) if order and kind == "none" else None,
        "choices": choices,
    }
    if kind == "noref" and found.get("file"):
        item["attachLabel"] = "Joindre quand même"
    if found.get("inferred") and kind in ("partial", "noref", "none", "ambiguous"):
        item["cause"] = f"Commande {order} retrouvée par date et montant (référence Qonto sans numéro). " + item["cause"]
    return item


class AmazonStep(sources.Step):
    """Étape « Justificatifs Amazon » d'une société."""

    source = "Amazon"

    def __init__(self, society, year, month, attach, report, invoices_for_order=None,
                 ask=decision.ask, transactions=None, order_history=None, order_summary=None, summary_pdf=None):
        super().__init__(society, year, month, attach, report, ask=ask, transactions=transactions)
        self._invoices_for_order = invoices_for_order or self._download_invoices
        self._order_history = order_history or self._read_history      # (du, au) -> [{order, date, total}]
        self._order_summary = order_summary or self._read_order_summary    # order -> {total, discount} | None (spec 013)
        self._summary_pdf = summary_pdf or self._make_summary_pdf          # (order, chemin) -> écrit le PDF
        self._summaries = {}            # récapitulatifs déjà lus : une seule lecture par commande (spec 013)
        self._summary_files = {}        # PDF de récapitulatif déjà produits (ou None : impossible)
        self._summary_pdfs = {}         # PDF imprimé lors de la lecture du récapitulatif (une seule requête)
        self._cache = {}
        self._pages = {}                # pages de l'historique déjà lues : {(année, début): [textes]}
        self._done = set()              # transactions dont les factures sont jointes (spec 012)
        self._claimed = set()           # commandes jointes à un débit sans référence (spec 012, F-F5)
        self._used_units = set()        # factures déjà jointes dans cette exécution (spec 012)
        self._used = set()              # PDF déjà joints dans cette exécution (spec 005, E-F2)
        self._attached = {}             # {id de transaction: PDF déjà joints}, jamais deux fois le même
        self._tmp = tempfile.mkdtemp(prefix="qonto-amazon-")

    def _download_invoices(self, order):
        amazon = browser()
        try:
            links = amazon.invoice_links(order)
        except AmazonLoginRequired:
            amazon.open()
            links = amazon.invoice_links(order)
        invoices = []
        for index, url in enumerate(links, 1):
            path = os.path.join(self._tmp, f"Amazon_{order}_{index}.pdf")
            amazon.download(url, path)
            invoices.append(Document.from_text(path, pdf_text(path)))
        return invoices

    def _read_order_summary(self, order):
        amazon = browser()
        try:
            text, pdf = amazon.order_summary(order)
        except AmazonLoginRequired:
            amazon.open_summary(order)
            text, pdf = amazon.order_summary(order)
        self._summary_pdfs[order] = pdf
        return parse_order_summary(text, order)

    def _make_summary_pdf(self, order, dest):
        """Le PDF de la page lue par `_read_order_summary` : jamais une seconde requête."""
        data = self._summary_pdfs.get(order)
        if not data:
            raise IOError("Chrome n'a pas pu imprimer le récapitulatif")
        with open(dest, "wb") as handle:
            handle.write(data)

    def _summary(self, order):
        """Récapitulatif de la commande, lu une seule fois ; None (et erreur au rapport) s'il est illisible."""
        if order not in self._summaries:
            try:
                summary = self._order_summary(order)
                error = None if summary else "page illisible"
            except Exception as e:
                summary, error = None, f"{type(e).__name__}: {e}"
            if error:
                self.report.error("Récapitulatif de commande Amazon illisible", f"commande {order} ({error})")
            self._summaries[order] = summary
        return self._summaries[order]

    def _summary_file(self, order):
        """PDF du récapitulatif (un par commande) ; None si Chrome n'a pas pu le produire."""
        if order not in self._summary_files:
            path = os.path.join(self._tmp, f"Amazon_{order}_recapitulatif.pdf")
            try:
                self._summary_pdf(order, path)
            except Exception as e:
                self.report.warning("PDF du récapitulatif Amazon impossible à produire",
                                    f"commande {order} : factures jointes sans récapitulatif ({type(e).__name__}: {e})")
                path = None
            self._summary_files[order] = path
        return self._summary_files[order]

    def _gap_context(self, transaction, order):
        """Spec 013, F-G1 : tous les débits connus de la commande et les PDF déjà joints à chacun."""
        known = [t for t in self.transactions if t.get("side") != "credit" and t.get("amount")
                 and (parse_reference(t.get("reference")) or (None,))[0] == order]
        if not any(t["id"] == transaction["id"] for t in known):
            known.append(transaction)
        owners = {}
        for tid, paths in self._attached.items():
            for path in paths:
                owners[path] = tid if owners.get(path, tid) == tid else "?"
        return self._summary, known, owners

    def _history_page(self, year, start):
        if (year, start) not in self._pages:
            amazon = browser()
            try:
                texts = amazon.order_card_texts(year, start)
            except AmazonLoginRequired:
                amazon.open()
                texts = amazon.order_card_texts(year, start)
            self._pages[(year, start)] = texts
        return self._pages[(year, start)]

    def _read_history(self, date_from, date_to):
        return collect_history(self._history_page, date_from, date_to)

    def invoices(self, order, refresh=False):
        if refresh or order not in self._cache:
            self._cache[order] = self._invoices_for_order(order)
        return self._cache[order]

    # --- Contrat du socle ---
    def belongs(self, transaction):
        return is_amazon(transaction)

    def select(self, transactions):
        return split_by_period(transactions, self.year, self.month)

    def _siblings(self, transaction):
        """
        Débits (ou remboursements) de la même commande pour la répartition (spec 012, F-F1) : ceux de la période
        encore à justifier, plus les autres connus de Qonto (déjà justifiés, ou d'une autre période), marqués
        `_consumer` : ils gardent leur part des factures mais on ne leur joint rien ici.
        """
        parsed = parse_reference(transaction.get("reference"))
        if not parsed:
            return [transaction]
        refund = transaction.get("side") == "credit"
        inside = {t["id"] for t in self.inside}
        result = []
        for t in self.transactions:
            if (t["id"] in self._done or (t.get("side") == "credit") != refund or not t.get("amount")
                    or (parse_reference(t.get("reference")) or (None,))[0] != parsed[0]):
                continue
            result.append(t if t["id"] in inside or t["id"] == transaction["id"] else dict(t, _consumer=True))
        if not any(t["id"] == transaction["id"] for t in result):
            result.append(transaction)
        return result

    def _ordered_elsewhere(self):
        """Commandes déjà rapprochées par une référence Qonto, dans l'exécution."""
        return {parsed[0] for parsed in (parse_reference(t.get("reference")) for t in self.transactions) if parsed}

    def _find_without_reference(self, transaction, refresh):
        """Spec 012, F-F5 : débit sans n° de commande, cherché par date et montant dans l'historique."""
        if transaction.get("side") == "credit":
            return {"kind": "unknown", "order": None}
        date = datetime.date.fromisoformat(sources.transaction_date(transaction))
        window = (date - datetime.timedelta(days=HISTORY_BEFORE), date + datetime.timedelta(days=HISTORY_AFTER))
        if refresh:
            self._pages.clear()
        try:
            skipped = self._ordered_elsewhere() | self._claimed
            candidates = [o for o in self._order_history(*window)
                          if o["order"] not in skipped and sources.same_amount(o["total"], transaction["amount"])]
            unique = {o["order"]: o for o in candidates}
            candidates = sorted(unique.values(), key=lambda o: (o["date"], o["order"]))
            if len(candidates) != 1:
                return {"kind": "history", "order": None, "candidates": candidates if len(candidates) > 1 else [],
                        "window": window}
            order = candidates[0]["order"]
            documents = [as_document(d) for d in self.invoices(order, refresh=refresh)]
            if not documents:
                return {"kind": "none", "order": order, "inferred": True}
            found = match_order(transaction, order, None, documents, [transaction], self._used, self._used_units)
            return dict(found, inferred=True)
        except Exception as e:
            self.report.error("Historique des commandes Amazon illisible",
                              f"{euros(transaction['amount'])} le {day(transaction)} ({type(e).__name__}: {e})")
            return {"kind": "unknown", "order": None}

    def find(self, transaction, refresh=False):
        parsed = parse_reference(transaction.get("reference"))
        if not parsed:
            if history_candidate(transaction):
                return self._find_without_reference(transaction, refresh)
            return {"kind": "unknown", "order": None}
        if refresh:
            self.invoices(parsed[0], refresh=True)
            for cache in (self._summaries, self._summary_files, self._summary_pdfs):
                cache.pop(parsed[0], None)
        try:
            return find_invoice(transaction, self.invoices, self._used, self._siblings(transaction), self._used_units,
                                self._gap_context(transaction, parsed[0]))
        except Exception as e:  # Amazon injoignable ou page changée : jamais au hasard
            self.report.error("Factures Amazon illisibles",
                              f"{euros(transaction['amount'])} le {day(transaction)} ({type(e).__name__}: {e})")
            return {"kind": "none", "order": parsed[0] if parsed else None}

    def decision_item(self, transaction, found):
        return decision_item(transaction, found)

    def _attach(self, transaction, found):
        """Joint chaque PDF concerné une seule fois (une commande peut en compter plusieurs)."""
        files = list(found.get("files") or [found["file"]])
        summary = self._summary_file(found["order"]) if found.get("gap") else None
        attached = self._attached.setdefault(transaction["id"], set())
        for path in files + ([summary] if summary else []):
            if path not in attached and self.attach(transaction, path, os.path.basename(path)):
                attached.add(path)
        done = all(path in attached for path in files)     # le récapitulatif n'est qu'une trace : jamais bloquant
        if done:
            self._used.update(files)
            self._used_units.update(found.get("units") or [])
            self._done.add(transaction["id"])
            if found.get("inferred") and found.get("order"):
                self._claimed.add(found["order"])
            if found.get("gap"):
                # Récapitulatif joint : l'écart est justifié dans Qonto, rien à regarder → simple trace dans le log.
                # Sinon les factures jointes ne valent pas le débit sans explication : avertissement.
                detail = (f"{euros(transaction['amount'])} le {day(transaction)} (commande {found['order']}) : "
                          f"remise Amazon de {euros(found['gap'])} absente des factures")
                if summary and summary in attached:
                    print(f"[INFO] {self.society}: {detail}, récapitulatif joint", flush=True)
                else:
                    self.report.warning("Remise Amazon absente des factures", detail + ", récapitulatif non joint")
        return done

    def link(self, transaction, found):
        return ORDER_URL.format(found["order"]) if found.get("order") else normalize(transaction.get("label"))
