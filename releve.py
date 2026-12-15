"""
Relevé du mois pour la comptable (spec 011, F1) : `Releve_<SOCIETE>_AAAA-MM.html`.

Un seul fichier autonome (aucune ressource distante) : une ligne par opération Qonto du mois, avec son n° de
pièce, un compte proposé, la TVA, le détail GuestFlow des crédits SOLIO, et les justificatifs INTÉGRÉS. Chaque
justificatif est rangé dans son propre `<script type="application/octet-stream">` en base64, décodé seulement au
clic. Les justificatifs ne sont plus dans le zip (arbitrage 4) : si le relevé ne peut pas être produit, ou si un
justificatif téléchargé n'y figure pas, `ReleveError` empêche le zip.

Ce module est pur : aucun réseau, aucun accès à `confidential.json`. Les données arrivent en paramètres.
"""

import base64
import datetime
import hashlib
import html
import io
import json
import os
import re
import shutil
import subprocess
import unicodedata

import guestflow

TEMPLATE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "templates", "releve.html")
TEMPLATE_FEC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "templates", "releve_acd.html")   # spec 011, F2
WORK_SUFFIX = "_justificatifs"
BANK_ACCOUNT = "51200000"
WAITING_ACCOUNT = "47100000"
PIECE_LIMIT_CENTS = 50000          # 500 € HT : en dessous, un petit équipement est une charge
MONTHS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet",
          "août", "septembre", "octobre", "novembre", "décembre"]


class ReleveError(Exception):
    """Le relevé ne peut pas être produit ou vérifié : la société passe en rouge, le zip n'est pas produit."""


def work_dir(directory):
    """Dossier de travail des justificatifs, À CÔTÉ du dossier zippé (jamais dedans)."""
    return directory.rstrip("/\\") + WORK_SUFFIX


# --- Comptes (plan comptable général, avant le FEC) ------------------------------------------------------------

# catégorie Qonto -> (compte, libellé) ; un 3e élément optionnel donne le compte d'un crédit.
CATEGORY_ACCOUNTS = {
    "other_service": ("62880000", "Autres services extérieurs"),
    "transport": ("62510000", "Voyages et déplacements"),
    "food_and_grocery": ("60680000", "Alimentation et fournitures"),
    "marketing": ("62300000", "Publicité et communication"),
    "tax": ("63500000", "Impôts et taxes"),
    "restaurant_and_bar": ("62570000", "Réceptions et restaurants"),
    "salary": ("64110000", "Salaires"),
    "hotel_and_lodging": ("62560000", "Missions et hébergement"),
    "online_service": ("62600000", "Services en ligne, télécom"),
    "it_and_electronics": ("60630000", "Petit équipement informatique"),
    "hardware_and_equipment": ("60630000", "Petit équipement"),
    "fees": ("62780000", "Frais bancaires"),
    "subscription": ("61350000", "Abonnements, locations"),
    "finance": ("66110000", "Intérêts et frais financiers", ("76800000", "Produits financiers")),
    "gas_station": ("60614000", "Carburant"),
    "legal_and_accounting": ("62260000", "Honoraires"),
    "insurance": ("61600000", "Assurances"),
    "utility": ("60610000", "Énergie, eau"),
    "office_rent": ("61320000", "Loyers"),
    "logistics": ("62410000", "Transports de biens"),
}
# Débits dont la catégorie ne dit pas la nature comptable : un virement « finance » vers un courtier (Bourse Direct)
# est un placement, pas une charge financière. Le compte reste proposé, mais à vérifier.
AMBIGUOUS_DEBITS = {"finance": "Placement ou frais financiers ?"}
GENERAL_CATEGORIES = ("other_expense", "other_income")     # trop larges pour proposer un compte
OPERATION_ACCOUNTS = {
    "qonto_fee": ("62780000", "Frais bancaires Qonto"),
    "account_remuneration": ("76800000", "Rémunération du compte"),
}
INTERCOMPANY = ("45500000", "Compte courant (société du groupe)")
FIXED_ASSET = ("21830000", "Immobilisation : matériel")
FIXED_ASSET_CATEGORIES = ("hardware_and_equipment", "it_and_electronics")
EXTRA_LABELS = {BANK_ACCOUNT: "Banque Qonto", WAITING_ACCOUNT: "Compte d'attente",
                "44566000": "TVA déductible sur biens et services",
                "44562000": "TVA déductible sur immobilisations"}

OPERATION_LABELS = {"card": "Carte", "transfer": "Virement", "income": "Virement reçu", "direct_debit": "Prélèvement",
                    "qonto_fee": "Frais Qonto", "cheque": "Chèque", "swift_income": "Virement international reçu",
                    "swift_transfer": "Virement international", "account_remuneration": "Rémunération du compte",
                    "card_acquirer_payout": "Versement TPE", "card_acquirer_online_payout": "Versement paiements en ligne",
                    "recall": "Rappel", "financing_installment": "Échéance de financement"}


def _normalize(text):
    return "".join(str(text or "").split()).upper()


def account_labels():
    labels = dict(EXTRA_LABELS)
    for entry in list(CATEGORY_ACCOUNTS.values()) + list(OPERATION_ACCOUNTS.values()) + [INTERCOMPANY, FIXED_ASSET]:
        labels[entry[0]] = entry[1]
        if len(entry) > 2:
            labels[entry[2][0]] = entry[2][1]
    return labels


def is_intercompany(transaction, other_ibans=(), other_names=()):
    """Virement entre nos sociétés : IBAN d'une autre société dans le texte de l'opération, ou son nom
    (ADN DEV, ADN GROUP, SOLIO). Jamais une opération par carte."""
    if transaction.get("operation_type") == "card":
        return False
    texts = [str(transaction.get(key) or "") for key in ("label", "clean_counterparty_name", "reference", "note")]
    counterparty = [json.dumps(value, ensure_ascii=False) for key, value in transaction.items()
                    if key.startswith("counterparty") or key in ("beneficiary", "iban", "counterparty_iban")]
    flat = _normalize(" ".join(texts + counterparty))
    if any(_normalize(iban) and _normalize(iban) in flat for iban in other_ibans if iban):
        return True
    name_text = " ".join(texts[:2])
    return any(re.search(pattern, name_text, re.IGNORECASE) for pattern in other_names)


def society_name_patterns(society):
    """Motifs des NOMS des autres sociétés (le nom de la société elle-même n'en est pas un)."""
    patterns = {"adn-dev": r"ADN[\s_-]*DEV", "adn-group": r"ADN[\s_-]*GROUP", "solio": r"\bSOLIO\b"}
    own = getattr(society, "value", society)
    return [pattern for key, pattern in patterns.items() if key != own]


def client_account(name):
    """Règle 14 de l'export GuestFlow : « C » + 6 premiers caractères du nom de famille (dernier mot), en
    majuscules, sans accent ni caractère non alphanumérique ; nom absent : CXXXXX."""
    words = str(name or "").split()
    last = words[-1] if words else ""
    stripped = unicodedata.normalize("NFKD", last)
    letters = re.sub(r"[^A-Z0-9]", "", "".join(c for c in stripped if not unicodedata.combining(c)).upper())
    return "C" + letters[:6] if letters else "CXXXXX"


def euros(cents):
    return guestflow.eur(cents).replace(" ", " ")


# --- Dates, montants ------------------------------------------------------------------------------------------

def paris(text):
    """Horodatage Qonto (UTC) → datetime en heure de Paris, ou None."""
    if not text:
        return None
    try:
        value = datetime.datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=datetime.timezone.utc)
    return value.astimezone(guestflow.PARIS) if guestflow.PARIS else value


def month_of(transaction):
    """(année, mois) d'une transaction, en heure de Paris, d'après la date de valeur."""
    stamp = paris(transaction.get("settled_at") or transaction.get("emitted_at"))
    return (stamp.year, stamp.month) if stamp else None


def cents_of(transaction, key="amount"):
    value = transaction.get(key + "_cents")
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    raw = transaction.get(key)
    if raw is None:
        return None
    return int(round(float(raw) * 100))


def signed_cents(transaction):
    cents = abs(cents_of(transaction) or 0)
    return -cents if transaction.get("side") == "debit" else cents


def day(stamp):
    return stamp.strftime("%d/%m") if stamp else ""


def full_day(stamp):
    return stamp.strftime("%d/%m/%Y") if stamp else ""


def mask_iban(iban):
    text = _normalize(iban)
    return f"{text[:4]} •••• {text[-4:]}" if len(text) >= 8 else ""


def rate_label(rate):
    if rate is None or rate == "":
        return ""
    try:
        number = float(rate)
    except (TypeError, ValueError):
        return ""
    text = f"{number:g}".replace(".", ",")
    return text + " %"


def slug(text, limit=40):
    stripped = unicodedata.normalize("NFKD", str(text or ""))
    ascii_text = "".join(c for c in stripped if not unicodedata.combining(c)).encode("ascii", "ignore").decode()
    return re.sub(r"[^A-Za-z0-9]+", "_", ascii_text).strip("_")[:limit].strip("_") or "operation"


# --- Rapprochement GuestFlow --------------------------------------------------------------------------------------

def gf_detail(credit):
    """Lignes [client, détail, centimes] du détail GuestFlow d'un crédit rapproché."""
    rows = []
    for allocation in credit.get("allocations") or []:
        subs = [guestflow.LEDGER_LABELS.get(allocation.get("ledgerKey"))]
        invoice = allocation.get("invoice") or {}
        if invoice.get("number"):
            subs.append(f"facture {invoice['number']} du {guestflow.full_date(invoice.get('date'))}")
        if allocation.get("paymentId"):
            subs.append(f"paiement {allocation['paymentId']}")
        parts = [allocation.get("object")] + [s for s in subs if s]
        text = " · ".join(str(p) for p in parts if p)
        breakdown = " · ".join(f"{b.get('label') or b.get('kind')} {euros(b['amountCents'])}"
                               for b in allocation.get("breakdown") or [])
        if breakdown:
            text += f" — {breakdown}"
        rows.append([allocation.get("client") or "Client inconnu", text, allocation["amountCents"]])
    return rows


def propose_for_credit_gf(transaction, gf_credit):
    """Compte d'un crédit SOLIO d'après GuestFlow (règle 14), ou compte d'attente avec la raison."""
    state = gf_credit.get("state")
    if state == "reconciled" and gf_credit.get("allocations"):
        accounts = []
        for allocation in gf_credit["allocations"]:
            account = client_account(allocation.get("client"))
            if account not in accounts:
                accounts.append(account)
        return {"acct": " · ".join(accounts), "lbl": "Client · GuestFlow", "src": "GuestFlow", "why": ""}
    cents = abs(cents_of(transaction) or 0)
    if state == "partial":
        done = sum(a["amountCents"] for a in gf_credit.get("allocations") or [])
        why = f"Rapproché en partie dans GuestFlow ({euros(done)} sur {euros(cents)})"
    elif state == "outside":
        why = "Marqué « hors activité » dans GuestFlow"
    else:
        why = "Non rapproché dans GuestFlow"
    return {"acct": WAITING_ACCOUNT, "lbl": "Compte d'attente", "src": None, "why": why}


def propose_account(transaction, side_cents, society, gf_credits, other_ibans, other_names):
    """Compte proposé pour une opération : {acct, lbl, src, why}. `src` vaut « GuestFlow » pour un compte client."""
    credit = side_cents > 0
    if is_intercompany(transaction, other_ibans, other_names):
        return {"acct": INTERCOMPANY[0], "lbl": INTERCOMPANY[1] + " · PCG", "src": None, "why": ""}
    operation = transaction.get("operation_type")
    if operation in OPERATION_ACCOUNTS:
        account, label = OPERATION_ACCOUNTS[operation]
        return {"acct": account, "lbl": label + " · PCG", "src": None, "why": ""}
    name = getattr(society, "value", society)
    if credit and name == "solio":
        if gf_credits is None:
            return {"acct": WAITING_ACCOUNT, "lbl": "Compte d'attente", "src": None,
                    "why": "Rapprochement GuestFlow indisponible pour ce crédit"}
        found = gf_credits.get(transaction.get("id"))
        if found is None:
            return {"acct": WAITING_ACCOUNT, "lbl": "Compte d'attente", "src": None,
                    "why": "GuestFlow n'a pas encore lu ce crédit"}
        return propose_for_credit_gf(transaction, found)
    category = transaction.get("category")
    if not category or category in GENERAL_CATEGORIES:
        return {"acct": WAITING_ACCOUNT, "lbl": "Compte d'attente", "src": None, "why": "Catégorie Qonto trop générale"}
    entry = CATEGORY_ACCOUNTS.get(category)
    if entry is None:
        return {"acct": WAITING_ACCOUNT, "lbl": "Compte d'attente", "src": None,
                "why": f"Catégorie Qonto inconnue ({category})"}
    if credit and len(entry) > 2:
        account, label = entry[2]
    else:
        account, label = entry[0], entry[1]
    if not credit and category in FIXED_ASSET_CATEGORIES:
        vat = cents_of(transaction, "vat_amount") or 0
        if abs(side_cents) - vat > PIECE_LIMIT_CENTS:
            return {"acct": FIXED_ASSET[0], "lbl": FIXED_ASSET[1] + " · PCG", "src": None,
                    "why": "Plus de 500 € HT : immobilisation ou charge ?"}
    if not credit and category in AMBIGUOUS_DEBITS:
        return {"acct": account, "lbl": label + " · PCG", "src": None, "why": AMBIGUOUS_DEBITS[category]}
    return {"acct": account, "lbl": label + " · PCG", "src": None, "why": ""}


# --- Modèle du relevé ------------------------------------------------------------------------------------------

def order_ties(transactions, opening):
    """Trie par date de valeur ; à date égale, enchaîne les soldes (solde précédent + montant = solde après)."""
    ordered = sorted(transactions, key=lambda t: (str(t.get("settled_at") or t.get("emitted_at") or ""),
                                                  str(t.get("emitted_at") or "")))
    result, balance, index = [], opening, 0
    while index < len(ordered):
        stamp = ordered[index].get("settled_at") or ordered[index].get("emitted_at")
        end = index
        while end < len(ordered) and (ordered[end].get("settled_at") or ordered[end].get("emitted_at")) == stamp:
            end += 1
        group = ordered[index:end]
        while group:
            pick = None
            if balance is not None:
                for item in group:
                    after = _balance(item)
                    if after is not None and balance + signed_cents(item) == after:
                        pick = item
                        break
            pick = pick or group[0]
            group.remove(pick)
            result.append(pick)
            balance = _balance(pick) if _balance(pick) is not None else (
                balance + signed_cents(pick) if balance is not None else None)
        index = end
    return result


def _balance(transaction):
    return cents_of(transaction, "settled_balance")


def unique_transactions(transactions):
    """Une transaction par id, dans l'ordre d'arrivée : la pagination Qonto peut renvoyer deux fois la même quand
    une opération arrive pendant la lecture."""
    seen, result = set(), []
    for transaction in transactions:
        key = transaction.get("id") or transaction.get("transaction_id") or id(transaction)
        if key not in seen:
            seen.add(key)
            result.append(transaction)
    return result


def closing_balance(transactions):
    """Solde après la dernière opération. À horodatage égal, la dernière est celle dont le solde n'est le solde de
    départ d'aucune autre du même instant (solde après − montant)."""
    if not transactions:
        return None
    stamp = lambda t: str(t.get("settled_at") or t.get("emitted_at") or "")
    last = max(stamp(t) for t in transactions)
    group = [t for t in transactions if stamp(t) == last]
    starts = {_balance(t) - signed_cents(t) for t in group}
    finals = [t for t in group if _balance(t) not in starts] or group
    return _balance(finals[0])


def missing_downloads(transactions, attachments, year, month):
    """Opérations du mois qui ont plus de justificatifs sur Qonto (`attachment_ids`) que de fichiers récupérés :
    un téléchargement a échoué. Le zip ne contenant plus les fichiers, ce trou serait invisible pour la comptable."""
    problems = []
    for t in unique_transactions(transactions):
        if month_of(t) != (year, month):
            continue
        expected = len(t.get("attachment_ids") or [])
        got = len((attachments or {}).get(t.get("id")) or [])
        if got < expected:
            problems.append(f"{day(paris(t.get('settled_at') or t.get('emitted_at')))} {t.get('label') or ''} "
                            f"{euros(signed_cents(t))} : {expected} justificatif(s) sur Qonto, {got} récupéré(s)")
    return problems


def build_model(society, year, month, transactions, attachments=None, left_ids=None, gf_credits=None,
                iban="", other_ibans=(), other_names=(), now=None, docs=None, planner=None):
    """
    Modèle du relevé (JSON). `transactions` : toutes celles autour du mois (le tri par mois se fait ici, en
    heure de Paris). `attachments` : {id de transaction: [{name, sha256, ...}]}. `gf_credits` : {id: crédit
    GuestFlow} ou None si GuestFlow n'a rien rendu. `docs` : callable(record) -> (id du document) fourni par
    l'intégration des justificatifs.
    """
    attachments = attachments or {}
    left_ids = left_ids or {}
    name = getattr(society, "value", society)
    transactions = unique_transactions(transactions)
    month_ops = [t for t in transactions if month_of(t) == (year, month)]
    before = [t for t in transactions if (month_of(t) or (9999, 0)) < (year, month) and _balance(t) is not None]
    opening = closing_balance(before)
    ordered = order_ties(month_ops, opening)
    if opening is None and ordered and _balance(ordered[0]) is not None:
        opening = _balance(ordered[0]) - signed_cents(ordered[0])
    labels = account_labels()
    code = f"{year % 100:02d}{month:02d}"
    # Spec 011, F2 : imputation d'après les FEC du cabinet. Le planificateur voit les opérations dans l'ordre du relevé.
    planned = None
    if planner:
        try:
            planned = planner.plan(ordered, planner.bank_pieces(len(ordered), code), attachments)
            planner.prepare()                  # PieceRef et PDF du FEC figés avant le rendu : le relevé montre ce que le zip contient
        except Exception as e:      # jamais bloquant : le relevé sort sans imputation, l'appelant signale l'échec
            planner.failure = f"{type(e).__name__}: {e}"
            planner = None

    ops, credits, debits = [], 0, 0
    for index, transaction in enumerate(ordered, start=1):
        cents = signed_cents(transaction)
        credits += cents if cents > 0 else 0
        debits += cents if cents < 0 else 0
        piece = f"BQ-{code}-{index:03d}"
        proposal = propose_account(transaction, cents, society, gf_credits, other_ibans, other_names)
        if planned is not None:
            acct, lbl = planner.display(planned[index - 1])
            proposal = {"acct": acct, "lbl": lbl, "src": "GuestFlow" if planned[index - 1]["gf"] else None,
                        "why": planned[index - 1]["why"] if planned[index - 1]["state"] != "sure" else ""}
        vat_cents = cents_of(transaction, "vat_amount")
        vat = [rate_label(transaction.get("vat_rate")), vat_cents] if vat_cents is not None else None
        third = (transaction.get("clean_counterparty_name") or transaction.get("label") or "Opération").strip()
        operation = transaction.get("operation_type") or ""
        digits = transaction.get("card_last_digits")
        kind = OPERATION_LABELS.get(operation, operation.replace("_", " ").capitalize())
        sub = [f"Carte •{digits}" if operation == "card" and digits else kind]
        if transaction.get("note"):
            sub.append(str(transaction["note"]))
        if transaction.get("reference"):
            sub.append("réf. " + str(transaction["reference"]))
        emitted, settled = paris(transaction.get("emitted_at")), paris(transaction.get("settled_at"))
        files = []
        for number, record in enumerate(attachments.get(transaction.get("id"), []), start=1):
            ext = os.path.splitext(record.get("name") or "")[1].lstrip(".").lower()
            files.append({"doc": docs(record) if docs else None, "f": record.get("name") or "",
                          "ext": ext, "n": number})
        entry = {
            "id": index - 1, "txid": transaction.get("id"), "piece": piece, "d": day(emitted or settled),
            "dv": full_day(settled or emitted), "do": full_day(emitted or settled),
            "t": third, "s": " · ".join(sub), "a": cents, "acct": proposal["acct"], "lbl": proposal["lbl"],
            "src": proposal["src"], "why": proposal["why"], "vat": vat,
            "pay": f"Carte •{digits}" if operation == "card" and digits else kind,
            "after": _balance(transaction), "ref": transaction.get("transaction_id") or transaction.get("id") or "",
            "files": files, "miss": "",
        }
        if not files and transaction.get("id") in left_ids:
            entry["miss"] = f"Laissé sans justificatif à la génération du mois ({left_ids[transaction['id']]})."
        if gf_credits and proposal["src"] == "GuestFlow" and transaction.get("id") in gf_credits:
            entry["gf"] = gf_detail(gf_credits[transaction["id"]])
        if planned is not None:
            op = planned[index - 1]
            entry["st"] = op["state"]
            entry["ent"] = [fec_entry(e, labels, planner.piece_ref(e)) for e in op["entries"]]
            if op["entries"]:
                entry["piece"] = planner.piece_ref(op["entries"][0])
            entry["pdfs"] = op["pdfs"]
            entry["cplt"] = (entry["pay"] if not entry.get("gf") else f"{len(entry['gf'])} client(s)").upper()
        ops.append(entry)

    closing = (opening + credits + debits) if opening is not None else None
    qonto_closing = _balance(ordered[-1]) if ordered else None
    if closing is not None and qonto_closing is not None and closing != qonto_closing:
        same = [t for t in ordered if (t.get("settled_at") or t.get("emitted_at")) ==
                (ordered[-1].get("settled_at") or ordered[-1].get("emitted_at"))]
        if any(_balance(t) == closing for t in same):
            qonto_closing = closing
    first = datetime.date(year, month, 1)
    last = (first.replace(day=28) + datetime.timedelta(days=4)).replace(day=1) - datetime.timedelta(days=1)
    now = now or datetime.datetime.now()
    result = {
        "society": name.upper(), "badge": {"adn-dev": "AD", "adn-group": "AG", "solio": "SO"}.get(name, name[:2].upper()),
        "month": f"{year:04d}-{month:02d}", "monthLabel": f"{MONTHS[month - 1]} {year}", "monthName": MONTHS[month - 1],
        "firstDay": "1er " + MONTHS[month - 1], "lastDay": f"{last.day} {MONTHS[month - 1]}",
        "generated": f"{now.day}{'er' if now.day == 1 else ''} {MONTHS[now.month - 1]} {now.year}",
        "iban": mask_iban(iban), "opening": opening, "credits": credits, "debits": debits,
        "closing": closing, "qontoClosing": qonto_closing,
        "bank": BANK_ACCOUNT, "labels": labels, "ops": ops, "recap": recap(ops, labels),
    }
    if planner:
        result["fec"] = True
        result["counts"] = planner.counts()
    return result


def fec_entry(entry, labels, piece=None):
    """Une écriture générée pour le relevé : lignes [compte, auxiliaire, intitulé, débit, crédit, lettre, nouveau]."""
    return {"j": entry["journal"], "dt": entry["date"].strftime("%d/%m"), "piece": piece or entry["piece"], "lib": entry["lib"],
            "lines": [[l["compte"], l["aux"], l["auxlib"] or l["complib"] or labels.get(l["compte"], ""), l["debit"],
                       l["credit"], l.get("let") or "", bool(l.get("new"))] for l in entry["lines"]]}


def vat_account(account):
    return "44562000" if str(account)[:1] == "2" else "44566000"


def recap(ops, labels):
    """TVA déductible par taux, et totaux par compte (en contrepartie du compte banque)."""
    rates, accounts = {}, {}
    for op in ops:
        vat_cents = op["vat"][1] if op["vat"] else 0
        ht = abs(op["a"]) - vat_cents
        if op["a"] < 0 and op["vat"] and vat_cents:
            row = rates.setdefault(op["vat"][0], [0, 0])
            row[0] += ht
            row[1] += vat_cents
        key = "Clients (GuestFlow)" if op["src"] else op["acct"]
        row = accounts.setdefault(key, [0, 0])
        if op["a"] < 0:
            row[0] += ht if op["vat"] else -op["a"]
        else:
            row[1] += op["a"]
        if op["a"] < 0 and op["vat"] and vat_cents:
            tax = accounts.setdefault(vat_account(op["acct"]), [0, 0])
            tax[0] += vat_cents
    return {"vat": [[rate, base, tva] for rate, (base, tva) in sorted(rates.items())],
            "accounts": [[key, labels.get(key, "Comptes clients C…" if key == "Clients (GuestFlow)" else ""), row[0], row[1]]
                         for key, row in sorted(accounts.items())]}


# --- Justificatifs : formats, optimisation, conversion --------------------------------------------------------------

MIME = {"pdf": "application/pdf", "jpeg": "image/jpeg", "png": "image/png", "gif": "image/gif", "webp": "image/webp",
        "heic": "image/heic", "tiff": "image/tiff", "text": "text/plain", "none": "application/octet-stream"}
EXTENSIONS = {"pdf": "pdf", "jpeg": "jpg", "png": "png", "gif": "gif", "webp": "webp", "heic": "heic",
              "tiff": "tiff", "text": "txt", "none": "bin"}
HEIC_BRANDS = (b"heic", b"heix", b"hevc", b"hevx", b"heim", b"heis", b"mif1", b"msf1")
TEXT_EXTENSIONS = ("txt", "xml", "csv", "log", "json", "md", "svg", "eml")


def sniff(data, name=""):
    """Format réel d'un justificatif d'après ses premiers octets : pdf, jpeg, png, gif, webp, heic, tiff, text, none."""
    if data[:5] == b"%PDF-":
        return "pdf"
    if data[:3] == b"\xff\xd8\xff":
        return "jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    if data[:4] in (b"II*\x00", b"MM\x00*"):
        return "tiff"
    if data[4:8] == b"ftyp" and data[8:12] in HEIC_BRANDS:
        return "heic"
    extension = os.path.splitext(name or "")[1].lstrip(".").lower()
    head = data[:200].lstrip(b"\xef\xbb\xbf").lstrip()
    if (extension in TEXT_EXTENSIONS or head.startswith(b"<?xml")) and b"\x00" not in data[:4096]:
        try:
            data.decode("utf-8")
            return "text"
        except UnicodeDecodeError:
            return "none"
    return "none"


def _pillow():
    try:
        from PIL import Image
        return Image
    except ImportError:
        return None


def _register_heif():
    try:
        import pillow_heif
        pillow_heif.register_heif_opener()
        return True
    except Exception:
        return False


def _same_image(first, second, orientation=True):
    """Même taille, même mode, mêmes pixels (et même rendu RGBA, donc même transparence) ; et même orientation EXIF."""
    Image = _pillow()
    if Image is None:
        return False
    try:
        with Image.open(io.BytesIO(first)) as a, Image.open(io.BytesIO(second)) as b:
            a.load()
            b.load()
            if a.size != b.size or a.mode != b.mode or a.tobytes() != b.tobytes():
                return False
            if a.convert("RGBA").tobytes() != b.convert("RGBA").tobytes():
                return False
            if orientation and a.getexif().get(0x0112) != b.getexif().get(0x0112):
                return False
            return True
    except Exception:
        return False


JPEG_MIN_RATIO = 0.8


def optimize_jpeg(data):
    """jpegtran sans perte, EXIF conservé. Renvoie les octets d'origine si l'outil manque, échoue, n'allège pas
    ou change le moindre pixel."""
    tool = shutil.which("jpegtran")
    if not tool:
        return data
    try:
        done = subprocess.run([tool, "-copy", "all", "-optimize", "-progressive"], input=data,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)
    except (OSError, subprocess.SubprocessError):
        return data
    if done.returncode != 0:
        return data
    if b"MPF\x00" in data[:65536] or len(done.stdout) < len(data) * JPEG_MIN_RATIO:
        # Une image secondaire après la première (MPF, photo animée) est retirée par jpegtran : le gain sans perte
        # attendu est de quelques %, une baisse plus forte trahit des données jetées.
        return data
    return accept_if_lossless(data, done.stdout)


PNG_SAFE_CHUNKS = {b"IHDR", b"PLTE", b"IDAT", b"IEND", b"tRNS", b"pHYs", b"tEXt", b"zTXt", b"iTXt", b"tIME"}


def png_chunks(data):
    """[(type, contenu)] des blocs d'un PNG, ou None s'il est illisible."""
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    chunks, pos = [], 8
    while pos + 8 <= len(data):
        length = int.from_bytes(data[pos:pos + 4], "big")
        kind = data[pos + 4:pos + 8]
        chunks.append((kind, data[pos + 8:pos + 8 + length]))
        pos += 12 + length
        if kind == b"IEND":
            break
    return chunks


def png_header(data):
    """(largeur, hauteur, profondeur, type de couleur) lus dans l'IHDR, ou None."""
    chunks = png_chunks(data)
    if not chunks or chunks[0][0] != b"IHDR" or len(chunks[0][1]) < 10:
        return None
    ihdr = chunks[0][1]
    return ihdr[0:4], ihdr[4:8], ihdr[8], ihdr[9]


def optimize_png(data):
    """Ré-enregistrement Pillow `optimize=True`, gardé seulement s'il est plus léger et identique. Jamais tenté sur
    un PNG 16 bits (Pillow le réécrirait en 8 bits) ni sur un PNG porteur d'un bloc qui agit sur le rendu (gAMA,
    cHRM, sRGB, iCCP, sBIT, animation…) : ces blocs disparaîtraient alors que les pixels décodés sont identiques."""
    Image = _pillow()
    if Image is None:
        return data
    chunks = png_chunks(data)
    header = png_header(data)
    if not chunks or not header or header[2] == 16 or any(kind not in PNG_SAFE_CHUNKS for kind, _ in chunks):
        return data
    try:
        with Image.open(io.BytesIO(data)) as image:
            if getattr(image, "is_animated", False):
                return data
            options = {"optimize": True}
            for key in ("icc_profile", "transparency", "dpi"):
                if key in image.info:
                    options[key] = image.info[key]
            buffer = io.BytesIO()
            image.save(buffer, "PNG", **options)
    except Exception:
        return data
    candidate = buffer.getvalue()
    if png_header(candidate) != header:
        return data
    return accept_if_lossless(data, candidate)


def accept_if_lossless(original, candidate):
    """Garde-fou : le candidat n'est retenu que s'il est plus léger ET décodé à l'identique de l'original."""
    if not candidate or len(candidate) >= len(original):
        return original
    return candidate if _same_image(original, candidate) else original


def convert_to_png(data):
    """HEIC, HEIF, TIFF → PNG sans perte (première image). None si impossible (pas de lecteur, mode non
    convertible sans perte, pixels différents) : l'original est alors intégré seul."""
    Image = _pillow()
    if Image is None:
        return None
    _register_heif()
    try:
        from PIL import ImageOps
        with Image.open(io.BytesIO(data)) as image:
            if getattr(image, "n_frames", 1) > 1:
                return None          # multipage : un PNG n'en montrerait que la première page
            bits = image.tag_v2.get(258) if hasattr(image, "tag_v2") else None
            if bits is not None and max(bits if isinstance(bits, tuple) else (bits,)) > 8 and image.mode != "I;16":
                return None          # TIFF 16 bits décodé en 8 bits par Pillow : perte
            if (image.info.get("bit_depth") or 8) > 8:
                return None          # HEIC 10/12 bits : idem
            image.load()
            source = ImageOps.exif_transpose(image) or image
            if source.mode not in ("1", "L", "LA", "P", "RGB", "RGBA", "I;16"):
                return None
            buffer = io.BytesIO()
            source.save(buffer, "PNG", optimize=True)
            expected = (source.size, source.mode, source.tobytes())
    except Exception:
        return None
    png = buffer.getvalue()
    try:
        with Image.open(io.BytesIO(png)) as back:
            back.load()
            if (back.size, back.mode, back.tobytes()) != expected:
                return None
    except Exception:
        return None
    return png


class Bundle:
    """Justificatifs intégrés : chaque octet distinct (SHA-256) n'est rangé qu'une fois."""

    def __init__(self):
        self.blobs = {}        # id -> {"data": bytes, "mime": str, "sha": str}
        self._blob_by_sha = {}
        self.documents = {}    # id -> métadonnées
        self._doc_by_sha = {}

    def blob(self, data, mime):
        sha = hashlib.sha256(data).hexdigest()
        key = (sha, mime)
        if key not in self._blob_by_sha:
            blob_id = f"b{len(self.blobs) + 1}"
            self.blobs[blob_id] = {"data": data, "mime": mime, "sha": sha, "size": len(data)}
            self._blob_by_sha[key] = blob_id
        return self._blob_by_sha[key]

    def add(self, data, name=""):
        """Intègre un justificatif ; renvoie l'id de son document (le même pour un fichier identique)."""
        sha = hashlib.sha256(data).hexdigest()
        if sha in self._doc_by_sha:
            return self._doc_by_sha[sha]
        kind = sniff(data, name)
        mime = MIME[kind]
        shown = {"pdf": "pdf", "jpeg": "img", "png": "img", "gif": "img", "webp": "img", "text": "text"}.get(kind)
        optimized = False
        if kind == "jpeg":
            kept = optimize_jpeg(data)
        elif kind == "png":
            kept = optimize_png(data)
        else:
            kept = data
        optimized = kept is not data
        if kind in ("heic", "tiff"):
            png = convert_to_png(data)
            view = self.blob(png, "image/png") if png else None
            shown = "img" if png else "none"
            download = self.blob(data, mime)
        else:
            download = self.blob(kept, "text/plain;charset=utf-8" if kind == "text" else mime)
            view = download if shown else None
            shown = shown or "none"
        doc_id = f"d{len(self.documents) + 1}"
        self.documents[doc_id] = {"sha": sha, "size": len(data), "kind": shown, "view": view, "dl": download,
                                  "mime": mime, "optimized": optimized,
                                  "ext": os.path.splitext(name or "")[1].lstrip(".").lower() or EXTENSIONS[kind]}
        self._doc_by_sha[sha] = doc_id
        return doc_id


def download_names(model):
    """Nom de téléchargement `<pièce>_<tiers>.<ext>` de chaque justificatif (un suffixe _2, _3 si plusieurs)."""
    for op in model["ops"]:
        for number, entry in enumerate(op["files"], start=1):
            suffix = f"_{number}" if len(op["files"]) > 1 else ""
            entry["n"] = f"{op['piece']}_{slug(op['t'])}{suffix}.{entry.get('docExt') or entry['ext'] or 'bin'}"


# --- Rendu HTML --------------------------------------------------------------------------------------------------

def _json_script(value):
    text = json.dumps(value, ensure_ascii=True, separators=(",", ":"))
    return text.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


def render(model, bundle):
    """Le fichier HTML complet. Les justificatifs sont des blocs base64 distincts, décodés au clic."""
    with open(TEMPLATE_FEC if model.get("fec") else TEMPLATE, encoding="utf-8") as handle:
        template = handle.read()
    payload = dict(model)
    payload["docs"] = bundle.documents
    payload["blobs"] = {key: {"mime": blob["mime"], "size": blob["size"], "sha": blob["sha"]}
                        for key, blob in bundle.blobs.items()}
    blocks = "\n".join(
        f'<script type="application/octet-stream" id="{key}">{base64.b64encode(blob["data"]).decode("ascii")}</script>'
        for key, blob in bundle.blobs.items())
    title = f"Relevé {model['society']} — {model['monthLabel']}"
    return (template.replace("<!--TITLE-->", html.escape(title))
            .replace("<!--DATA-->", f'<script type="application/json" id="releve-data">{_json_script(payload)}</script>')
            .replace("<!--BLOBS-->", blocks))


# --- Vérification avant le zip --------------------------------------------------------------------------------------

DATA_PATTERN = re.compile(r'<script type="application/json" id="releve-data">(.*?)</script>', re.S)
BLOB_PATTERN = re.compile(r'<script type="application/octet-stream" id="(b\d+)">([A-Za-z0-9+/=]*)</script>')


def verify(html_text, expected):
    """
    Relit le HTML produit : chaque justificatif téléchargé (`expected` : {id de transaction: [SHA-256 des octets
    d'origine]}) y figure, au même nombre, et chaque bloc intégré se décode vers l'empreinte annoncée. Renvoie la
    liste des problèmes (vide si tout est conforme).
    """
    problems = []
    found = DATA_PATTERN.search(html_text)
    if not found:
        return ["données du relevé introuvables dans le fichier produit"]
    try:
        model = json.loads(found.group(1))
    except ValueError:
        return ["données du relevé illisibles dans le fichier produit"]
    embedded = {}
    for key, text in BLOB_PATTERN.findall(html_text):
        try:
            embedded[key] = hashlib.sha256(base64.b64decode(text, validate=True)).hexdigest()
        except ValueError:
            problems.append(f"bloc {key} illisible (base64 invalide)")
    for key, blob in model["blobs"].items():
        if key not in embedded:
            problems.append(f"bloc {key} absent du fichier")
        elif embedded[key] != blob["sha"]:
            problems.append(f"bloc {key} altéré (empreinte différente de celle annoncée)")
    docs = model["docs"]
    for key, doc in docs.items():
        if not doc["optimized"] and model["blobs"].get(doc["dl"], {}).get("sha") != doc["sha"]:
            problems.append(f"document {key} : octets intégrés différents de l'original sans optimisation déclarée")
    by_tx = {op["txid"]: [docs[f["doc"]]["sha"] for f in op["files"] if f["doc"] in docs] for op in model["ops"]}
    for txid, wanted in expected.items():
        if txid not in by_tx:
            problems.append(f"justificatif d'une opération absente du relevé du mois ({txid})")
            continue
        if sorted(wanted) != sorted(by_tx[txid]):
            problems.append(f"justificatifs de l'opération {txid} : {len(wanted)} téléchargé(s), "
                            f"{len(by_tx[txid])} dans le relevé, ou empreintes différentes")
    return problems


def expected_hashes(attachments):
    """{id de transaction: [SHA-256 des octets téléchargés]} d'après les enregistrements du client Qonto."""
    return {txid: [record["sha256"] for record in records] for txid, records in (attachments or {}).items() if records}


# --- Orchestration ----------------------------------------------------------------------------------------------------

def produce(society, year, month, directory, transactions, attachments, left_ids=None, gf_credits=None, iban="",
            other_ibans=(), other_names=(), now=None, read=None, planner=None):
    """
    Écrit `Releve_<SOCIETE>_AAAA-MM.html` dans `directory`, après vérification. `attachments` : {id de transaction:
    [{path, name, sha256}]}. `read` : lecteur de fichier (tests). Lève ReleveError si le relevé ne peut pas être
    produit ou si la vérification échoue : dans ce cas rien n'est écrit.
    """
    read = read or _read
    missing = missing_downloads(transactions, attachments, year, month)
    if missing:
        raise ReleveError("justificatif non récupéré depuis Qonto : " + " ; ".join(missing[:5])
                          + (" …" if len(missing) > 5 else ""))
    bundle = Bundle()
    cache = {}

    def document(record):
        key = record["path"]
        if key not in cache:
            data = read(key)
            if hashlib.sha256(data).hexdigest() != record["sha256"]:
                raise ReleveError(f"justificatif « {record.get('name')} » modifié depuis son téléchargement")
            cache[key] = bundle.add(data, record.get("name") or "")
        return cache[key]

    try:
        model = build_model(society, year, month, transactions, attachments, left_ids, gf_credits, iban,
                            other_ibans, other_names, now, document, planner)
        for op in model["ops"]:
            for entry in op["files"]:
                entry["docExt"] = bundle.documents[entry["doc"]]["ext"]
        download_names(model)
        text = render(model, bundle)
    except ReleveError:
        raise
    except Exception as e:
        raise ReleveError(f"{type(e).__name__}: {e}")
    problems = verify(text, expected_hashes(attachments))
    if problems:
        raise ReleveError("vérification échouée : " + " ; ".join(problems[:5]) + (" …" if len(problems) > 5 else ""))
    path = os.path.join(directory, file_name(society, year, month))
    try:
        os.makedirs(directory, exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text)
    except OSError as e:
        raise ReleveError(f"écriture impossible ({type(e).__name__}: {e})")
    return path


def file_name(society, year, month):
    return f"Releve_{getattr(society, 'value', society).upper()}_{year:04d}-{month:02d}.html"


def _read(path):
    with open(path, "rb") as handle:
        return handle.read()
