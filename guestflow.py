"""
Relevé des encaissements tiré de GuestFlow (spec 010).

GuestFlow rapproche chaque crédit Qonto d'une réservation ou d'une vente ; il expose le résultat en
lecture seule (`GET /connector/accounting/v1/receipts?month=AAAA-MM`). Pendant « Générer le mois », ce
module :

  1. appelle l'export (clé + signature HMAC, délai de 30 s) pour les sociétés configurées
     (`confidential.json` → `guestflow.<société>.{url,key,secret}`) ; les autres n'appellent rien ;
  2. vérifie le contrat v1 (version, structure, sommes) ;
  3. compare les crédits de GuestFlow aux crédits du mois lus sur Qonto (contrôle croisé) ;
  4. écrit `Encaissements_<SOCIÉTÉ>_AAAA-MM.pdf` et `.csv` dans le dossier du mois, avant le zip ;
  5. publie l'état : tout échec ou crédit non rapproché/absent = avertissement (orange), le zip est
     toujours produit (spec 010, R2/R3), et une ligne de compteurs structurée pour l'interface.

Rien n'est écrit dans GuestFlow ni dans Qonto. Aucune donnée personnelle hors nom du client, objet et pièce.
"""

import csv
import datetime
import hashlib
import hmac
import html
import json
import os
import re
import time
from urllib.parse import urlparse

import requests

import decision
import extInfoAccess

try:
    from zoneinfo import ZoneInfo
    PARIS = ZoneInfo("Europe/Paris")
except Exception:  # pragma: no cover - Python < 3.9 ou base de fuseaux absente
    PARIS = None

CONTRACT_VERSION = 1
TIMEOUT_SECONDS = 30
RECEIPTS_PATH = "/connector/accounting/v1/receipts"
SALES_PATH = "/connector/accounting/v1/sales"      # spec 011, F2 : ventes du mois (route côté GuestFlow à venir)
EMPTY_BODY_SHA256 = hashlib.sha256(b"").hexdigest()
SOURCE = "Encaissements"

STATES = ("reconciled", "partial", "unmatched", "outside")
ABSENT = "absent"      # crédit Qonto que GuestFlow n'a pas encore lu (état interne, absent du contrat)
KINDS = ("stay", "standalone_sale")
BREAKDOWN_KINDS = ("lodging", "tourist_tax", "services", "commission")

MONTHS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet",
          "août", "septembre", "octobre", "novembre", "décembre"]
LEDGER_LABELS = {"deposit": "Acompte", "balance": "Solde", "complement": "Complément",
                 "payment_link": "Lien de paiement"}
ONLINE_LABELS = {"card_acquirer_payout": "Paiements en personne",
                 "card_acquirer_online_payout": "Paiements en ligne"}


class GuestFlowError(Exception):
    """Échec de l'export : `title` dit ce qui s'est passé, `detail` la cause exacte."""

    def __init__(self, title, detail=""):
        super().__init__(f"{title} — {detail}" if detail else title)
        self.title = title
        self.detail = detail


# --- Configuration ---------------------------------------------------------------

def load_config(society, path=None):
    """{url, key, secret} de la société, ou None si elle n'a pas d'entrée complète (aucun appel)."""
    try:
        with open(path or extInfoAccess.CONFIDENTIAL_FILE, "r") as handle:
            entry = json.load(handle)["guestflow"][getattr(society, "value", society)]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if not isinstance(entry, dict):
        return None
    # Nettoyés comme le fait GuestFlow (`String(env.X).trim()`) : un retour à la ligne collé avec la clé
    # donnerait une fausse 401, ou un en-tête invalide dont le message recopierait la clé.
    config = {k: entry.get(k).strip() if isinstance(entry.get(k), str) else None for k in ("url", "key", "secret")}
    return config if all(config.values()) else None


def insecure_url(url):
    """La clé circule en clair hors HTTPS : refusé, sauf sur la machine elle-même (essais)."""
    parsed = urlparse(url)
    return parsed.scheme != "https" and not (parsed.scheme == "http" and parsed.hostname in ("localhost", "127.0.0.1"))


# --- Signature (contrat v1, identique à `gate-access`) --------------------------------

def canonical_string(path_with_query, timestamp, body=b""):
    return "\n".join(["GET", path_with_query, str(timestamp), hashlib.sha256(body).hexdigest()])


def sign(secret, path_with_query, timestamp):
    return hmac.new(secret.encode("utf-8"), canonical_string(path_with_query, timestamp).encode("utf-8"),
                    hashlib.sha256).hexdigest()


def month_param(year, month):
    return f"{year:04d}-{month:02d}"


def request_headers(config, path_with_query, timestamp):
    return {"Authorization": f"Bearer {config['key']}",
            "X-Accounting-Timestamp": str(timestamp),
            "X-Accounting-Signature": sign(config["secret"], path_with_query, timestamp)}


# --- Appel -------------------------------------------------------------------------

def fetch_receipts(config, year, month, http_get=None, now_ms=None):
    """Réponse JSON validée (version et structure) de l'export, ou GuestFlowError avec la cause."""
    http_get = http_get or requests.get
    path = f"{RECEIPTS_PATH}?month={month_param(year, month)}"
    timestamp = int(now_ms if now_ms is not None else time.time() * 1000)
    base = config["url"].rstrip("/")
    host = urlparse(base).hostname or base
    try:
        response = http_get(base + path, headers=request_headers(config, path, timestamp), timeout=TIMEOUT_SECONDS)
    except requests.Timeout:
        raise GuestFlowError("GuestFlow injoignable", f"délai de {TIMEOUT_SECONDS} s dépassé sur {host}")
    except requests.RequestException as e:
        raise GuestFlowError("GuestFlow injoignable", f"{type(e).__name__} sur {host} : {str(e)[:150]}")

    code = response.status_code
    if code == 401:
        raise GuestFlowError("GuestFlow refuse la clé ou la signature",
                             f"réponse {code} (clé, secret ou heure de l'ordinateur à vérifier)")
    if code == 404:
        raise GuestFlowError("Export absent", "GuestFlow pas encore à jour (réponse 404)")
    if code == 400:
        raise GuestFlowError("GuestFlow a refusé la demande", f"réponse 400 : {_snippet(response)}")
    if code != 200:
        raise GuestFlowError(f"GuestFlow a répondu {code}", _snippet(response))
    try:
        data = response.json()
    except ValueError:
        raise GuestFlowError("Réponse GuestFlow illisible", "JSON invalide")
    return check_structure(data, year, month)


def fetch_sales(config, year, month, http_get=None, now_ms=None):
    """
    Ventes du mois pour le FEC (spec 011, F2) : `GET /connector/accounting/v1/sales?month=AAAA-MM`, même signature que
    les encaissements. Contrat v1 tel que livré par GuestFlow (avenant du 15/12/2026) : {version: 1, month, entries:
    [{journal, pieceRef, date, label, client: {account, label}, reservationId (nombre|null), reservationNumber
    (affichage seulement), ledgerKey, paymentIds: [...], lines: [{account, aux, debitCents, creditCents}],
    invoice: {number, hasPdf} | null}]}. Aucun PDF de vente. Erreurs : 400, 401, 503 (export indisponible), autre.
    Renvoie {"sales": [...], "warnings": [...]} au format interne du FEC. Toute erreur : GuestFlowError, le FEC sort
    alors sans le journal des ventes de SOLIO (jamais pris pour un mois sans ventes).
    """
    http_get = http_get or requests.get
    path = f"{SALES_PATH}?month={month_param(year, month)}"
    timestamp = int(now_ms if now_ms is not None else time.time() * 1000)
    base = config["url"].rstrip("/")
    host = urlparse(base).hostname or base
    try:
        response = http_get(base + path, headers=request_headers(config, path, timestamp), timeout=TIMEOUT_SECONDS)
    except requests.Timeout:
        raise GuestFlowError("GuestFlow injoignable", f"délai de {TIMEOUT_SECONDS} s dépassé sur {host}")
    except requests.RequestException as e:
        raise GuestFlowError("GuestFlow injoignable", f"{type(e).__name__} sur {host} : {str(e)[:150]}")
    code = response.status_code
    if code == 404:
        raise GuestFlowError("Route des ventes absente", "GuestFlow pas encore à jour (réponse 404)")
    if code == 401:
        raise GuestFlowError("GuestFlow refuse la clé ou la signature",
                             f"réponse {code} (clé, secret ou heure de l'ordinateur à vérifier)")
    if code == 503:
        raise GuestFlowError("Export des ventes GuestFlow indisponible",
                             f"export des ventes indisponible (plugin comptabilité coupé) : {_snippet(response)}")
    if code == 400:
        raise GuestFlowError("GuestFlow a refusé la demande", f"réponse 400 : {_snippet(response)}")
    if code != 200:
        raise GuestFlowError(f"GuestFlow a répondu {code}", _snippet(response))
    try:
        data = response.json()
    except ValueError:
        raise GuestFlowError("Réponse GuestFlow illisible", "JSON invalide")
    if not isinstance(data, dict) or data.get("version") != CONTRACT_VERSION:
        raise GuestFlowError("Version du contrat des ventes inconnue", f"version {data.get('version') if isinstance(data, dict) else '?'}")
    if data.get("month") != month_param(year, month) or not isinstance(data.get("entries"), list):
        raise GuestFlowError("Réponse des ventes inattendue", "mois ou liste des écritures incorrects")
    sales, warnings = [], []
    for entry in data["entries"]:
        if not isinstance(entry, dict):
            raise GuestFlowError("Réponse des ventes inattendue", "écriture illisible")
        problem = _sale_problem(entry)
        if problem:
            warnings.append(f"vente GuestFlow {entry.get('pieceRef') or '?'} ignorée : {problem}")
            continue
        client = entry.get("client") or {}
        invoice = entry.get("invoice") or {}
        lines = []
        for line in entry["lines"]:
            aux = line.get("aux") or ""
            lines.append({"account": line.get("account"), "aux": aux,
                          "auxLabel": (client.get("label") or "") if aux and aux == client.get("account") else "",
                          "debitCents": int(line.get("debitCents") or 0), "creditCents": int(line.get("creditCents") or 0)})
        sales.append({"piece": entry.get("pieceRef") or "", "date": entry.get("date"), "label": entry.get("label") or "",
                      "journal": entry["journal"], "ledgerKey": entry.get("ledgerKey"),
                      "reservationId": entry.get("reservationId"), "reservationNumber": entry.get("reservationNumber"),
                      "invoiceNumber": invoice.get("number"), "paymentIds": list(entry.get("paymentIds") or []),
                      "lines": lines, "pdf": None})
    return {"version": data["version"], "month": data["month"], "sales": sales, "warnings": warnings}


JOURNAL_PATTERN = re.compile(r"[A-Za-z0-9]{2,4}")


def fetch_neighbor_payouts(config, year, month, http_get=None, now_ms=None):
    """Écritures MOLV (versements Mollie reçus) du mois précédent et du suivant : un versement du 31 peut arriver sur
    Qonto le 2. Elles ne servent qu'à reconnaître ce crédit, jamais écrites. Mois illisible ou pas encore ouvert : ignoré."""
    payouts = []
    for y, m in ((year - (month == 1), 12 if month == 1 else month - 1), (year + (month == 12), 1 if month == 12 else month + 1)):
        try:
            sales = fetch_sales(config, y, m, http_get=http_get, now_ms=now_ms)["sales"]
        except Exception:
            continue
        payouts += [s for s in sales if str(s.get("piece") or "").startswith("MOLV-")]
    return payouts


def _sale_problem(entry):
    """Raison pour laquelle une écriture de vente est inutilisable (None si elle est valide)."""
    journal = entry.get("journal")
    if not isinstance(journal, str) or not JOURNAL_PATTERN.fullmatch(journal):
        return f"journal invalide ({journal!r})"
    if journal in ("BQ", "AC"):
        return f"journal {journal} réservé à la banque ou aux achats"
    if not isinstance(entry.get("pieceRef"), str) or not entry["pieceRef"].strip():
        return "pièce sans référence"
    reservation = entry.get("reservationId")
    if reservation is not None and (isinstance(reservation, bool) or not isinstance(reservation, int)):
        return f"reservationId invalide ({reservation!r})"
    for key in ("ledgerKey", "reservationNumber"):
        if entry.get(key) is not None and not isinstance(entry[key], str):
            return f"{key} invalide ({entry[key]!r})"
    payments = entry.get("paymentIds")
    if payments is not None and (not isinstance(payments, list) or not all(isinstance(p, str) for p in payments)):
        return "paymentIds illisible"
    date = entry.get("date")
    try:
        if not isinstance(date, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
            raise ValueError
        datetime.date.fromisoformat(date)
    except ValueError:
        return f"date invalide ({date!r})"
    lines = entry.get("lines")
    if not isinstance(lines, list) or not lines:
        return "aucune ligne"
    for line in lines:
        if not isinstance(line, dict) or not isinstance(line.get("account"), str) or not line["account"].strip():
            return "ligne sans compte"
        for key in ("debitCents", "creditCents"):
            value = line.get(key, 0)
            if value is None:
                value = 0
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                return f"montant invalide ({key} = {value!r})"
    return None


def _snippet(response):
    return " ".join((getattr(response, "text", "") or "").split())[:150] or "sans détail"


# --- Contrat v1 -------------------------------------------------------------------------

def check_structure(data, year, month):
    """Version et champs indispensables ; une erreur ici empêche tout relevé."""
    if not isinstance(data, dict):
        raise GuestFlowError("Réponse GuestFlow illisible", "objet JSON attendu")
    if data.get("version") != CONTRACT_VERSION:
        raise GuestFlowError("Version d'export GuestFlow inconnue",
                             f"version {data.get('version')!r} reçue, l'outil comprend la version {CONTRACT_VERSION} (mettre l'outil à jour)")
    if data.get("month") != month_param(year, month):
        raise GuestFlowError("Réponse GuestFlow pour un autre mois",
                             f"{data.get('month')!r} reçu, {month_param(year, month)} demandé")
    for key in ("credits", "paidLater", "knownTransactionIds"):
        if not isinstance(data.get(key), list):
            raise GuestFlowError("Réponse GuestFlow inattendue", f"champ « {key} » manquant")
    for index, credit in enumerate(data["credits"]):
        if not isinstance(credit, dict):
            raise GuestFlowError("Réponse GuestFlow inattendue", f"crédit {index} illisible")
        for key, kind in (("transactionId", str), ("settledAt", str), ("amountCents", int), ("label", str)):
            if not isinstance(credit.get(key), kind) or isinstance(credit.get(key), bool):
                raise GuestFlowError("Réponse GuestFlow inattendue", f"crédit {index} : champ « {key} » manquant ou invalide")
        if credit.get("state") not in STATES:
            raise GuestFlowError("Réponse GuestFlow inattendue", f"crédit {index} : état {credit.get('state')!r} inconnu")
        if not isinstance(credit.get("allocations"), list):
            raise GuestFlowError("Réponse GuestFlow inattendue", f"crédit {index} : champ « allocations » manquant")
        for position, allocation in enumerate(credit["allocations"]):
            if not isinstance(allocation, dict) or not isinstance(allocation.get("amountCents"), int):
                raise GuestFlowError("Réponse GuestFlow inattendue",
                                     f"crédit {index}, affectation {position} : montant manquant ou invalide")
            breakdown = allocation.get("breakdown")
            if breakdown is not None and (not isinstance(breakdown, list) or any(
                    not isinstance(b, dict) or not isinstance(b.get("amountCents"), int) for b in breakdown)):
                raise GuestFlowError("Réponse GuestFlow inattendue",
                                     f"crédit {index}, affectation {position} : ventilation illisible")
    for index, sale in enumerate(data["paidLater"]):
        if not isinstance(sale, dict) or not isinstance(sale.get("amountCents"), int):
            raise GuestFlowError("Réponse GuestFlow inattendue", f"vente encaissée plus tard {index} illisible")
    return data


def check_invariants(data):
    """Incohérences de sommes : liste de messages (avertissements), jamais d'exception."""
    problems = []
    for credit in data["credits"]:
        who = f"{eur(credit['amountCents'])} du {short_date(credit['settledAt'])} · {credit_name(credit)}"
        total = sum(a["amountCents"] for a in credit["allocations"])
        if credit["state"] == "reconciled" and total != credit["amountCents"]:
            problems.append(f"Export GuestFlow incohérent : {who}, affectations {eur(total)} pour un crédit rapproché de {eur(credit['amountCents'])}")
        if credit["state"] == "partial" and total >= credit["amountCents"]:
            problems.append(f"Export GuestFlow incohérent : {who}, crédit partiel mais affectations {eur(total)} sur {eur(credit['amountCents'])}")
        for allocation in credit["allocations"]:
            breakdown = allocation.get("breakdown") or []
            if breakdown and sum(b["amountCents"] for b in breakdown) != allocation["amountCents"]:
                problems.append(f"Export GuestFlow incohérent : {who}, ventilation de « {allocation.get('client') or '?'} » "
                                f"{eur(sum(b['amountCents'] for b in breakdown))} pour une affectation de {eur(allocation['amountCents'])}")
    return problems


# --- Formats ----------------------------------------------------------------------------

def eur(cents):
    """30,00 € · 1 732,20 € · −95,42 €"""
    sign_ = "−" if cents < 0 else ""
    whole, fraction = divmod(abs(int(cents)), 100)
    return f"{sign_}{whole:,}".replace(",", " ") + f",{fraction:02d} €"


def csv_amount(cents):
    sign_ = "-" if cents < 0 else ""
    whole, fraction = divmod(abs(int(cents)), 100)
    return f"{sign_}{whole},{fraction:02d}"


def full_date(iso):
    iso = (iso or "")[:10]
    return f"{iso[8:10]}/{iso[5:7]}/{iso[:4]}" if len(iso) == 10 else ""


def short_date(iso):
    iso = (iso or "")[:10]
    return f"{iso[8:10]}/{iso[5:7]}" if len(iso) == 10 else ""


def month_title(year, month):
    return f"{MONTHS[month - 1]} {year}"


def credit_name(credit):
    """Nom lisible d'un crédit : les lots CB portent « Paiements en personne/en ligne »."""
    return ONLINE_LABELS.get(credit.get("operationType")) or credit.get("label") or "Crédit"


def paris_iso(text):
    """Horodatage Qonto (UTC, « Z ») → ISO en heure de Paris."""
    value = datetime.datetime.fromisoformat(text.replace("Z", "+00:00"))
    if value.tzinfo is None:
        value = value.replace(tzinfo=datetime.timezone.utc)
    return value.astimezone(PARIS).isoformat() if PARIS else value.isoformat()


# --- Contrôle croisé ------------------------------------------------------------------------

def qonto_credits_of_month(transactions, year, month):
    """Crédits Qonto du mois (R4 : date de versement en heure de Paris), au format d'un crédit du contrat."""
    credits = []
    for transaction in transactions:
        if transaction.get("side") != "credit":
            continue
        stamp = transaction.get("settled_at") or transaction.get("emitted_at")
        if not stamp:
            continue
        try:
            paris = paris_iso(stamp)
        except ValueError:
            continue
        if (int(paris[:4]), int(paris[5:7])) != (year, month):
            continue
        cents = transaction.get("amount_cents")
        if not isinstance(cents, int):
            cents = int(round(float(transaction.get("amount") or 0) * 100))
        credits.append({"transactionId": transaction.get("id"), "settledAt": paris, "amountCents": cents,
                        "label": transaction.get("label") or transaction.get("clean_counterparty_name") or "Crédit",
                        "reference": transaction.get("reference") or "", "operationType": transaction.get("operation_type"),
                        "state": ABSENT, "allocations": []})
    return credits


def absent_credits(data, qonto_credits):
    known = set(data["knownTransactionIds"]) | {c["transactionId"] for c in data["credits"]}
    return [c for c in qonto_credits if c["transactionId"] not in known]


def reverse_check(data, qonto_credits):
    """Sens inverse : ce que GuestFlow met dans le mois sans que le relevé Qonto du mois le porte, et les crédits
    que GuestFlow dit connaître sans les détailler. Sans ce contrôle, le total pourrait diverger en silence."""
    on_statement = {c["transactionId"] for c in qonto_credits}
    detailed = {c["transactionId"] for c in data["credits"]}
    problems = [f"{eur(c['amountCents'])} du {short_date(c['settledAt'])} · {credit_name(c)} : "
                f"dans le relevé GuestFlow mais pas sur le relevé Qonto du mois"
                for c in data["credits"] if c["transactionId"] not in on_statement]
    problems += [f"Crédit {tid} connu de GuestFlow mais absent de son relevé du mois"
                 for tid in data["knownTransactionIds"] if tid not in detailed]
    return problems


# --- Rendu ----------------------------------------------------------------------------------

def merged_credits(data, absent):
    credits = list(data["credits"]) + list(absent)
    return sorted(credits, key=lambda c: c["settledAt"])


def classify(credits):
    """(rapprochés, à vérifier) : « hors activité » est une décision prise dans GuestFlow, donc rien à faire."""
    done = sum(1 for c in credits if c["state"] in ("reconciled", "outside"))
    return done, len(credits) - done


def to_check(credit):
    """Cause exacte pour un crédit à vérifier, ou None."""
    who = f"{eur(credit['amountCents'])} du {short_date(credit['settledAt'])} · {credit_name(credit)}"
    state = credit["state"]
    if state == "unmatched":
        return f"{who} : non rapproché dans GuestFlow"
    if state == "partial":
        done = sum(a["amountCents"] for a in credit["allocations"])
        return f"{who} : rapproché en partie dans GuestFlow ({eur(done)} sur {eur(credit['amountCents'])})"
    if state == ABSENT:
        return f"{who} : GuestFlow n'a pas encore lu ce crédit, actualise le rapprochement"
    return None


def _esc(value):
    return html.escape(str(value if value is not None else ""), quote=True)


def _money(cents):
    return eur(cents).replace(" ", " ")


def ventilation(allocation):
    return " · ".join(f"{_esc(b.get('label') or b.get('kind'))} {_money(b['amountCents'])}"
                      for b in (allocation.get("breakdown") or []))


def _earlier_month(credit, allocation):
    sale = ((allocation.get("invoice") or {}).get("date") or allocation.get("saleDate") or "")[:7]
    return bool(sale) and sale < credit["settledAt"][:7]


STATE_TAGS = {"reconciled": ("ok", "rapproché"), "partial": ("warn", "en partie"), "unmatched": ("warn", "à vérifier"),
              "outside": ("out", "hors activité"), ABSENT: ("warn", "absent de GuestFlow")}

PDF_CSS = """
@page { size: A4; margin: 16mm 14mm 18mm; @bottom-right { content: "Page " counter(page) " / " counter(pages); font-family: -apple-system, "Helvetica Neue", Helvetica, Arial, sans-serif; font-size: 8pt; color: #6e6e73; } }
* { box-sizing: border-box; }
body { margin: 0; font-family: "Helvetica Neue", Helvetica, Arial, sans-serif; font-size: 9.5pt; line-height: 1.4; color: #1d1d1f; }
h1 { font-size: 17pt; margin: 0; letter-spacing: -.01em; }
.meta { color: #6e6e73; margin: 2pt 0 0; }
h2 { font-size: 10.5pt; margin: 18pt 0 4pt; padding-bottom: 3pt; border-bottom: 1.2pt solid #1d1d1f; break-after: avoid; }
.cr { border-bottom: .6pt solid #e3e3e8; padding: 5pt 0; break-inside: avoid; }
.head { display: flex; justify-content: space-between; gap: 10pt; }
.head .l { font-weight: 600; overflow-wrap: anywhere; }
.head .d { color: #6e6e73; margin-right: 6pt; }
.head .a, .al .m, .tot span:last-child, .row .a { font-variant-numeric: tabular-nums; white-space: nowrap; font-weight: 600; }
.ref { color: #6e6e73; font-size: 8pt; overflow-wrap: anywhere; }
.alloc { margin: 3pt 0 0 28pt; }
.al { display: flex; justify-content: space-between; gap: 10pt; padding: 1.5pt 0; }
.al .who { overflow-wrap: anywhere; }
.al small, .vent, .note { color: #6e6e73; font-size: 8.5pt; }
.vent { margin: 0 0 2pt 28pt; }
.note { margin: 2pt 0 0 28pt; }
.st { font-size: 7.5pt; font-weight: 600; border-radius: 3pt; padding: 0 4pt; margin-left: 5pt; }
.st.ok { color: #1d7f37; background: #e3f6e8; } .st.warn { color: #a95600; background: #fdeccf; } .st.out { color: #6e6e73; background: #ececf0; }
.tot { display: flex; justify-content: space-between; padding: 7pt 0 0; font-weight: 700; break-inside: avoid; }
.row { display: flex; justify-content: space-between; gap: 10pt; padding: 4pt 0; border-bottom: .6pt solid #e3e3e8; break-inside: avoid; }
.row .t { overflow-wrap: anywhere; }
.row small { display: block; color: #6e6e73; font-size: 8.5pt; }
.none { color: #6e6e73; padding: 4pt 0; }
"""


def render_html(society_name, year, month, data, absent=(), problems=()):
    """Le relevé en HTML autonome (aucune ressource externe) : c'est ce que WeasyPrint met en PDF."""
    credits = merged_credits(data, absent)
    total = sum(c["amountCents"] for c in credits)
    rows = []
    for credit in credits:
        css, tag = STATE_TAGS[credit["state"]]
        block = [f'<div class="cr"><div class="head"><span class="l"><span class="d">{_esc(short_date(credit["settledAt"]))}</span>'
                 f'{_esc(credit.get("label"))}<span class="st {css}">{tag}</span></span><span class="a">{_money(credit["amountCents"])}</span></div>']
        if credit.get("reference"):
            block.append(f'<div class="ref">Réf. {_esc(credit["reference"])}</div>')
        allocations = credit["allocations"]
        if allocations:
            block.append('<div class="alloc">')
            for allocation in allocations:
                subs = [LEDGER_LABELS.get(allocation.get("ledgerKey"))]
                if allocation.get("paymentId"):
                    subs.append(f"paiement {allocation['paymentId']}")
                invoice = allocation.get("invoice") or {}
                if invoice.get("number"):
                    subs.append(f"facture {invoice['number']} du {full_date(invoice.get('date'))}")
                if _earlier_month(credit, allocation):
                    subs.append("vente du " + full_date((invoice.get("date") or allocation.get("saleDate"))) + " (mois précédent)")
                subs = " · ".join(_esc(s) for s in subs if s)
                block.append(f'<div class="al"><span class="who"><b>{_esc(allocation.get("client"))}</b> · {_esc(allocation.get("object"))}'
                             f'{f"<br><small>{subs}</small>" if subs else ""}</span><span class="m">{_money(allocation["amountCents"])}</span></div>')
                if ventilation(allocation):
                    block.append(f'<div class="vent">{ventilation(allocation)}</div>')
            block.append("</div>")
        if credit["state"] == "partial":
            rest = credit["amountCents"] - sum(a["amountCents"] for a in allocations)
            block.append(f'<div class="note">Reste à rapprocher dans GuestFlow : {_money(rest)}</div>')
        elif credit["state"] == "unmatched":
            block.append('<div class="note">Non rapproché dans GuestFlow : client et objet inconnus.</div>')
        elif credit["state"] == "outside":
            block.append('<div class="note">Marqué « hors activité » dans GuestFlow.</div>')
        elif credit["state"] == ABSENT:
            block.append("<div class=\"note\">GuestFlow n'a pas encore lu ce crédit.</div>")
        block.append("</div>")
        rows.append("".join(block))
    if not rows:
        rows.append('<div class="none">Aucun crédit ce mois-ci.</div>')

    later = []
    for sale in data["paidLater"]:
        invoice = sale.get("invoice") or {}
        head = " · ".join(_esc(x) for x in (invoice.get("number"), sale.get("client"), sale.get("object")) if x)
        if sale.get("settledAt"):
            where = f" ({_esc(sale['label'])})" if sale.get("label") else ""
            status_text = f"encaissée le {full_date(sale['settledAt'])}{where}"
        else:
            status_text = "pas encore encaissé"
        sub = f"Facture du {full_date(invoice['date'])} · " if invoice.get("date") else ""
        later.append(f'<div class="row"><span class="t">{head}<small>{sub}{status_text}</small></span><span class="a">{_money(sale["amountCents"])}</span></div>')
    if not later:
        later.append('<div class="none">Aucune.</div>')

    checks = [f'<div class="row"><span class="t">{_esc(text)}</span></div>' for text in
              (to_check(c) for c in credits) if text]
    checks += [f'<div class="row"><span class="t">{_esc(p)}</span></div>' for p in problems]
    check_section = f"<h2>À vérifier</h2>{''.join(checks)}" if checks else ""

    read = data.get("bankReadAt") or data.get("generatedAt") or ""
    read_text = f"données GuestFlow lues le {full_date(read)} à {read[11:16]}" if len(read) >= 16 else ""
    return (f'<!DOCTYPE html><html lang="fr"><head><meta charset="utf-8"><title>Encaissements {_esc(society_name)} — {_esc(month_title(year, month))}</title>'
            f"<style>{PDF_CSS}</style></head><body>"
            f'<h1>Encaissements {_esc(society_name)} — {_esc(month_title(year, month))}</h1>'
            f'<p class="meta">Compte Qonto · {_esc(read_text)}</p>'
            f'<h2>Encaissements du mois</h2>{"".join(rows)}'
            f'<div class="tot"><span>Total des crédits ({len(credits)})</span><span>{_money(total)}</span></div>'
            f'<h2>Ventes du mois encaissées plus tard</h2>{"".join(later)}{check_section}</body></html>')


CSV_COLUMNS = ["Date du versement", "Libellé Qonto", "Référence", "Montant du crédit", "État", "Client", "Objet",
               "Échéance", "Montant affecté", "Pièce", "Paiement", "Date de la vente", "Hébergement",
               "Taxe de séjour", "Prestations", "Commission"]
STATE_NAMES = {"reconciled": "Rapproché", "partial": "Rapproché en partie", "unmatched": "Non rapproché",
               "outside": "Hors activité", ABSENT: "Absent de GuestFlow"}


def _cell(text):
    """Texte libre : une cellule qui commencerait par = + - @ (ou tabulation, retour chariot : OWASP) serait lue
    comme une formule par un tableur."""
    text = "" if text is None else str(text)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def csv_rows(data, absent=()):
    rows = []
    for credit in merged_credits(data, absent):
        head = [full_date(credit["settledAt"]), _cell(credit.get("label")), _cell(credit.get("reference")),
                csv_amount(credit["amountCents"]), STATE_NAMES[credit["state"]]]
        if not credit["allocations"]:
            rows.append(head + [""] * (len(CSV_COLUMNS) - len(head)))
            continue
        # Le montant du crédit n'est porté que par sa première ligne : la somme de la colonne dans un tableur
        # reste celle du relevé bancaire. Un crédit rapproché en partie reçoit une ligne pour le reste.
        rest = credit["amountCents"] - sum(a["amountCents"] for a in credit["allocations"])
        first = len(rows)
        for allocation in credit["allocations"]:
            parts = {}
            for item in allocation.get("breakdown") or []:
                parts[item.get("kind")] = parts.get(item.get("kind"), 0) + item["amountCents"]
            invoice = allocation.get("invoice") or {}
            rows.append(head + [
                _cell(allocation.get("client")), _cell(allocation.get("object")),
                LEDGER_LABELS.get(allocation.get("ledgerKey")) or _cell(allocation.get("ledgerKey")),
                csv_amount(allocation["amountCents"]), _cell(invoice.get("number")), _cell(allocation.get("paymentId")),
                full_date(invoice.get("date") or allocation.get("saleDate"))
            ] + [csv_amount(parts[k]) if k in parts else "" for k in BREAKDOWN_KINDS])
        if credit["state"] == "partial" and rest > 0:
            rows.append(head + ["", "Reste à rapprocher", "", csv_amount(rest)] + [""] * (len(CSV_COLUMNS) - len(head) - 4))
        for row in rows[first + 1:]:
            row[3] = ""
    return rows


def write_csv(path, data, absent=()):
    """UTF-8 avec BOM, « ; », virgule décimale : s'ouvre tel quel dans Excel."""
    with open(path, "w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle, delimiter=";", lineterminator="\r\n")
        writer.writerow(CSV_COLUMNS)
        writer.writerows(csv_rows(data, absent))


DYLD_DEFAULT_FALLBACK = ("~/lib", "/usr/local/lib", "/lib", "/usr/lib")


def _import_weasyprint():
    """WeasyPrint charge Pango via dlopen. Si macOS ne le trouve pas, on ajoute Homebrew au chemin de repli le
    temps de l'import seulement, chemins par défaut compris, puis on rend la variable telle qu'elle était : les
    processus lancés ensuite (navigateurs, impression) ne doivent pas en hériter."""
    try:
        from weasyprint import HTML
        return HTML
    except OSError:
        pass
    before = os.environ.get("DYLD_FALLBACK_LIBRARY_PATH")
    folders = [f for f in ("/opt/homebrew/lib", "/usr/local/lib") if os.path.isdir(f)]
    current = before.split(":") if before else [os.path.expanduser(p) for p in DYLD_DEFAULT_FALLBACK]
    os.environ["DYLD_FALLBACK_LIBRARY_PATH"] = ":".join(current + [f for f in folders if f not in current])
    try:
        from weasyprint import HTML
        return HTML
    finally:
        if before is None:
            os.environ.pop("DYLD_FALLBACK_LIBRARY_PATH", None)
        else:
            os.environ["DYLD_FALLBACK_LIBRARY_PATH"] = before


def render_pdf(html_text, path):
    """HTML → PDF avec WeasyPrint (isolé ici : la CI ne l'installe pas, les tests injectent un faux rendu)."""
    _import_weasyprint()(string=html_text).write_pdf(path)


# --- Orchestration --------------------------------------------------------------------------------

def file_stem(society, year, month):
    return f"Encaissements_{getattr(society, 'value', society).upper()}_{month_param(year, month)}"


def _publish(society, text, **counters):
    decision.summary(society, text, source=SOURCE, extra=counters)


def produce(society, year, month, directory, report, qonto_transactions, config=None,
            http_get=None, pdf_renderer=None, now_ms=None, details=None):
    """
    Appelé par `processSociety` entre les justificatifs et le zip (mode complet seulement).
    `qonto_transactions` : fonction sans argument qui renvoie les transactions Qonto (contrôle croisé).
    Ne lève jamais : tout problème devient un avertissement du rapport, le zip est produit quand même.
    Renvoie la liste des fichiers écrits. `details` (dict, optionnel) reçoit sous « credits » les crédits du mois
    tels que GuestFlow les a rendus ({id de transaction Qonto: crédit du contrat v1}) : le relevé HTML (spec 011) les
    réutilise sans second appel réseau.
    """
    config = config if config is not None else load_config(society)
    if not config:
        return []                      # société sans entrée `guestflow` : aucun appel
    try:
        return _produce(society, year, month, directory, report, qonto_transactions, config,
                        http_get, pdf_renderer, now_ms, details)
    except Exception as e:  # filet (R2/R3) : le zip doit sortir quoi qu'il arrive
        report.warning("Relevé des encaissements interrompu",
                       f"{_safe_error(e)} ; relevé des encaissements absent ou incomplet")
        _publish(society, "Encaissements : relevé indisponible", unavailable=1)
        return []


def _safe_error(error):
    """Type et message, sauf quand le message peut recopier un en-tête (donc la clé)."""
    if isinstance(error, (ValueError, UnicodeError)) and not isinstance(error, json.JSONDecodeError):
        return type(error).__name__
    return f"{type(error).__name__}: {error}"


def _produce(society, year, month, directory, report, qonto_transactions, config, http_get, pdf_renderer, now_ms,
             details=None):
    name = getattr(society, "value", society).upper()

    if insecure_url(config["url"]):
        report.warning("Adresse GuestFlow refusée",
                       "l'adresse doit commencer par https:// (la clé circulerait en clair) ; relevé des encaissements absent du zip")
        _publish(society, "Encaissements : adresse GuestFlow refusée", unavailable=1)
        return []
    if PARIS is None:
        report.warning("Fuseau Europe/Paris introuvable", "les bornes du mois sont calculées en UTC")

    try:
        data = fetch_receipts(config, year, month, http_get=http_get, now_ms=now_ms)
    except GuestFlowError as e:
        report.warning(e.title, f"{e.detail} ; relevé des encaissements absent du zip")
        _publish(society, "Encaissements : " + _short_failure(e), unavailable=1)
        return []
    except Exception as e:
        report.warning("Erreur inattendue pendant l'appel à GuestFlow", f"{_safe_error(e)} ; relevé des encaissements absent du zip")
        _publish(society, "Encaissements : relevé indisponible", unavailable=1)
        return []

    problems = list(check_invariants(data))

    absent = []
    try:
        qonto_month = qonto_credits_of_month(qonto_transactions(), year, month)
    except Exception as e:
        report.warning("Contrôle croisé des crédits impossible", f"lecture Qonto échouée ({_safe_error(e)})")
    else:
        absent = absent_credits(data, qonto_month)
        problems += reverse_check(data, qonto_month)
    for problem in problems:
        report.warning(problem)

    credits = merged_credits(data, absent)
    if details is not None:
        details["credits"] = {c["transactionId"]: c for c in data["credits"]}
    seen = set()
    for credit in credits:
        cause = to_check(credit)
        if cause:
            if cause in seen:          # deux crédits identiques : deux causes, pas une (le rapport déduplique)
                cause += f" (réf. {credit.get('reference') or str(credit.get('transactionId'))[:8]})"
            seen.add(cause)
            report.warning(cause)

    written = []
    stem = os.path.join(directory, file_stem(society, year, month))
    try:
        write_csv(stem + ".csv", data, absent)
        written.append(stem + ".csv")
    except Exception as e:
        report.warning("CSV des encaissements non produit", f"{type(e).__name__}: {e}")
    try:
        (pdf_renderer or render_pdf)(render_html(name, year, month, data, absent, problems), stem + ".pdf")
        written.append(stem + ".pdf")
    except Exception as e:
        report.warning("PDF des encaissements non produit", f"{type(e).__name__}: {e}")

    done, check = classify(credits)
    text = f"Encaissements : {done} rapproché{'s' if done > 1 else ''}" + (f" · {check} à vérifier" if check else "")
    _publish(society, text, reconciled=done, toCheck=check)
    return written


def _short_failure(error):
    return error.title
