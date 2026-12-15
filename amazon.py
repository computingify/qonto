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

import os
import re
import tempfile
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

PROFILE_DIR = chrome.PROFILE_DIR


# --- F1 : reconnaître et trier --------------------------------------------

def parse_reference(reference):
    """(n° de commande, canal, référence de paiement) ou None."""
    match = REFERENCE_RE.match(normalize(reference))
    if not match:
        return None
    return match.group(1).upper(), match.group(2), match.group(3)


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
    r"|Invoice Total|Invoice amount)\s*:?\s*" + AMOUNT,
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
    return Document(path, [(reference, total)], amounts=[total] if total is not None else [])


# --- F4 : amazon.fr ---------------------------------------------------------

class AmazonLoginRequired(Exception):
    pass


class AmazonBrowser(chrome.SiteBrowser):
    """amazon.fr dans la session Chrome commune."""

    name = "Amazon"
    home_url = ORDERS_URL

    def _logged_in(self):
        url = self._page.url
        return "/ap/" not in url and ("order-history" in url or "/your-orders" in url)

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

    def _after_login(self):
        self._page.goto(self.home_url, wait_until="domcontentloaded")
        return True

    def invoice_links(self, order_id):
        links = self._page.evaluate("""async (order) => {
            const r = await fetch('/your-orders/invoice/popover?orderId=' + order, { credentials: 'include' });
            if (r.url.includes('/ap/signin')) return null;
            const d = new DOMParser().parseFromString(await r.text(), 'text/html');
            return [...d.querySelectorAll('a')].map(a => a.getAttribute('href'))
                .filter(h => h && h.includes('/documents/download/'));
        }""", order_id)
        if links is None:
            raise AmazonLoginRequired()
        return ["https://www.amazon.fr" + h if h.startswith("/") else h for h in links]

    def download(self, url, dest):
        response = self.context.request.get(url, timeout=60000)
        body = response.body()
        if not response.ok or not body.startswith(b"%PDF"):
            raise IOError(f"téléchargement refusé ({response.status})")
        with open(dest, "wb") as handle:
            handle.write(body)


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


# --- F2 / F3 : associer, joindre, décider ------------------------------------

def _parts_detail(parts, total, amount, refund):
    shown = " + ".join(euros(t) if t is not None else "illisible" for t in parts)
    word = "remboursés" if refund else "débités"
    if len(parts) == 1:
        return None
    return (f"{len(parts)} {'avoirs' if refund else 'factures'} : {shown} = "
            f"{euros(total) if total is not None else 'montant illisible'} sur {euros(amount)} {word}")


def find_invoice(transaction, invoices_for_order, used=()):
    """
    Cherche la facture d'une transaction. Renvoie un dict :
    kind = ok | partial | none | noref | unknown, plus `file` (premier PDF), `files`
    (tous les PDF à joindre, une fois chacun), `total`, `order`.
    `invoices_for_order(order)` renvoie [Document ou (chemin, référence, total), ...].
    `used` : PDF déjà joints à une autre transaction (spec 005, E-F2).
    """
    parsed = parse_reference(transaction.get("reference"))
    if not parsed:
        return {"kind": "unknown", "order": None}
    order, _, payment_ref = parsed
    documents = [as_document(d) for d in invoices_for_order(order)]
    if not documents:
        return {"kind": "none", "order": order}
    amount = abs(float(transaction["amount"]))
    refund = transaction.get("side") == "credit"

    # E-F1 : toutes les factures qui portent la référence de paiement, tous PDF confondus.
    # Une même facture listée deux fois (même n°) ne compte qu'une fois.
    parts, files, seen = [], [], set()
    for document in documents:
        mine = []
        for index, (reference, total) in enumerate(document.invoices):
            if not reference or reference.upper() != payment_ref.upper():
                continue
            number = document.numbers[index] if index < len(document.numbers) else None
            if number and number in seen:
                continue
            seen.add(number or (document.path, index))
            mine.append(total)
        if mine:
            parts += mine
            if document.path not in files:
                files.append(document.path)
    if files:
        total = None if any(t is None for t in parts) else sum(parts)
        found = {"order": order, "file": files[0], "files": files, "total": total, "parts": parts}
        if total is not None and abs(total - amount) < 0.005:
            return dict(found, kind="ok")
        detail = _parts_detail(parts, total, amount, refund)
        return dict(found, kind="partial", detail=detail)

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
    else:
        cause = f"Référence Qonto non reconnue : « {normalize(transaction.get('reference')) or 'vide'} » ({normalize(transaction.get('label'))}). Impossible de retrouver la commande."
        choices = [decision.RETRY]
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
    return item


class AmazonStep(sources.Step):
    """Étape « Justificatifs Amazon » d'une société."""

    source = "Amazon"

    def __init__(self, society, year, month, attach, report, invoices_for_order=None,
                 ask=decision.ask, transactions=None):
        super().__init__(society, year, month, attach, report, ask=ask, transactions=transactions)
        self._invoices_for_order = invoices_for_order or self._download_invoices
        self._cache = {}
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

    def invoices(self, order, refresh=False):
        if refresh or order not in self._cache:
            self._cache[order] = self._invoices_for_order(order)
        return self._cache[order]

    # --- Contrat du socle ---
    def belongs(self, transaction):
        return is_amazon(transaction)

    def select(self, transactions):
        return split_by_period(transactions, self.year, self.month)

    def find(self, transaction, refresh=False):
        parsed = parse_reference(transaction.get("reference"))
        if parsed and refresh:
            self.invoices(parsed[0], refresh=True)
        try:
            return find_invoice(transaction, self.invoices, self._used)
        except Exception as e:  # Amazon injoignable ou page changée : jamais au hasard
            self.report.error("Factures Amazon illisibles",
                              f"{euros(transaction['amount'])} le {day(transaction)} ({type(e).__name__}: {e})")
            return {"kind": "none", "order": parsed[0] if parsed else None}

    def decision_item(self, transaction, found):
        return decision_item(transaction, found)

    def _attach(self, transaction, found):
        """Joint chaque PDF concerné une seule fois (une commande peut en compter plusieurs)."""
        files = found.get("files") or [found["file"]]
        attached = self._attached.setdefault(transaction["id"], set())
        for path in files:
            if path not in attached and self.attach(transaction, path, os.path.basename(path)):
                attached.add(path)
        done = all(path in attached for path in files)
        if done:
            self._used.update(files)
        return done

    def link(self, transaction, found):
        return ORDER_URL.format(found["order"]) if found.get("order") else normalize(transaction.get("label"))
