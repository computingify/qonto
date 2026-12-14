"""
FEC du mois pour ACD (spec 011, F2) : `<SIREN>FEC<AAAAMMJJ>.zip`.

Le FEC du mois (18 colonnes, tabulation, latin-1, CRLF) et un PDF par pièce, à importer dans ACD. Les comptes sont
appris UNIQUEMENT des FEC du cabinet, déposés dans `fec/<societe>/` (jamais versionnés, jamais mis dans le zip) :
le tiers Qonto est rapproché des lignes de banque du FEC (montant exact, date de valeur à ±7 jours).

Ce module est pur : aucun réseau (sauf `fetch_client_invoices`, appelé par l'orchestration), aucun accès à
`confidential.json`. Les données arrivent en paramètres.
"""

import base64
import datetime
import decimal
import hashlib
import io
import json
import os
import re
import unicodedata
import zlib
import zipfile

import releve

START = (2026, 12)                     # arbitrage 10 : premier mois exporté en FEC
FEC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fec")    # dossier ignoré par git
EXPORTS_FILE = "exports.json"
BANK = releve.BANK_ACCOUNT             # 51200000
WAITING = releve.WAITING_ACCOUNT       # 47100000
INTERCOMPANY = releve.INTERCOMPANY
SALES_ACCOUNT, SALES_VAT_ACCOUNT = "70600000", "44571200"
SURE_SHARE = 0.9                       # un compte est sûr s'il pèse au moins 90 % des imputations passées du tiers
MATCH_DAYS = 7
CODE_MAX = 13
SUFFIX_VERIF, SUFFIX_NEW = " (à vérifier)", " (nouveau compte)"
FEC_COLUMNS = ["JournalCode", "JournalLib", "EcritureNum", "EcritureDate", "CompteNum", "CompteLib", "CompAuxNum",
               "CompAuxLib", "PieceRef", "PieceDate", "EcritureLib", "Debit", "Credit", "EcritureLet", "DateLet",
               "ValidDate", "Montantdevise", "Idevise"]
JOURNALS = {"BQ": "QONTO", "AC": "ACHATS", "VT": "VENTES"}
JOURNAL_RANK = {"VT": 0, "AC": 1, "BQ": 2}
REIMBURSEMENT_DEFAULT = ()              # les noms viennent de confidential.json (fec.reimbursement-names), jamais du code


class FecError(Exception):
    """Le FEC ne peut pas être produit : rien n'est écrit, la cause est affichée."""


# --- Date de départ, mois déjà exportés (arbitrage 10) ----------------------------------------------------------------

def active(year, month):
    """F2 est active à partir de décembre 2026 ; jusqu'à novembre 2026 rien ne change."""
    return (year, month) >= START


def _exports_path(base=None):
    return os.path.join(base or FEC_DIR, EXPORTS_FILE)


def exported_months(society, base=None):
    try:
        with open(_exports_path(base), encoding="utf-8") as handle:
            return dict((json.load(handle).get(getattr(society, "value", society)) or {}))
    except (OSError, ValueError, AttributeError):
        return {}


def check_not_exported(society, year, month, base=None):
    done = exported_months(society, base).get(f"{year:04d}-{month:02d}")
    if done:
        raise FecError(f"le mois {year:04d}-{month:02d} a déjà été exporté en FEC le {done} : ACD ne détecte pas les "
                       f"doublons, un second import dédoublerait les écritures. Si le premier import n'a pas eu lieu, "
                       f"retire ce mois de {_exports_path(base)}.")


def mark_exported(society, year, month, base=None, today=None):
    path = _exports_path(base)
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        data = {}
    name = getattr(society, "value", society)
    data.setdefault(name, {})[f"{year:04d}-{month:02d}"] = (today or datetime.date.today()).strftime("%d/%m/%Y")
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=1, sort_keys=True)


# --- Codes de tiers (règle du cabinet, portée de la maquette resume-f2.html) -----------------------------------------

STOP = ("LE", "LA", "LES", "L", "DE", "DU", "DES", "D", "ET", "SAS", "SARL", "SA", "EURL", "SASU", "SCI", "SNC", "ETS",
        "STE", "SOCIETE", "M", "MME", "MR")
STOP_ORG = STOP + ("COMMUNE", "MAIRIE", "ASSOCIATION", "ASS", "VILLE")


def norm(text):
    """Sans accent, en capitales, tout ce qui n'est pas lettre ou chiffre devient une espace simple."""
    stripped = unicodedata.normalize("NFD", str(text or ""))
    stripped = "".join(c for c in stripped if not unicodedata.combining(c)).upper()
    return re.sub(r"[^A-Z0-9]+", " ", stripped).strip()


def _significant(name, stop):
    return [w for w in norm(name).split(" ") if w and w not in stop]


def _label_key(label, stop):
    return " ".join(_significant(label, stop))


def build_code(kind, name, existing):
    """
    Code d'un tiers nouveau. `kind` : « f » fournisseur, « v » client personne (nom de famille), « o » client
    organisme. `existing` : [(code, libellé)] des comptes connus (FEC + codes déjà créés pendant cette génération).
    Renvoie {code, state, steps} : `code` None si aucun nom exploitable (la ligne va en 47100000) ; `state`
    « new » (nouveau compte), « verif » (compte existant repris d'après son nom) ou « red ».
    """
    n = norm(name)
    if not n:
        return {"code": None, "state": "red", "steps": []}
    if kind == "v":
        return {"code": "C" + n.replace(" ", "")[:6], "state": "new", "steps": []}
    stop = STOP_ORG if kind == "o" else STOP
    words = _significant(n, stop)
    if not words:
        return {"code": None, "state": "red", "steps": []}
    prefix = "C" if kind == "o" else "F"
    code = (prefix + words[0])[:CODE_MAX]
    key = " ".join(words)
    pool = [(c, l) for c, l in existing if c.startswith(prefix)]
    for c, label in pool:
        l = _label_key(label, stop)
        if l and (l == key or f" {l} " in f" {key} " or f" {key} " in f" {l} "):
            return {"code": c, "state": "verif", "steps": []}
    if any(c == code for c, _ in pool):
        k = 2
        while True:
            candidate = code[:CODE_MAX - len(str(k))] + str(k)
            if not any(c == candidate for c, _ in pool):
                return {"code": candidate, "state": "new", "steps": []}
            k += 1
    return {"code": code, "state": "new", "steps": []}


def upper_name(name):
    """CompAuxLib : le nom en capitales, sans accent."""
    return re.sub(r"\s+", " ", "".join(c for c in unicodedata.normalize("NFD", str(name or "")).upper()
                                       if not unicodedata.combining(c))).strip()


# --- Lecture des FEC du cabinet ---------------------------------------------------------------------------------------

def cents_from_text(text):
    text = str(text or "").replace(" ", "").replace(" ", "").replace(",", ".")
    if not text:
        return 0
    return int((decimal.Decimal(text) * 100).to_integral_value(rounding=decimal.ROUND_HALF_UP))


def money_cents(value):
    """Montant d'une API (nombre, texte, ou {value: "12.30", currency}) en centimes ; None si absent."""
    if isinstance(value, dict):
        value = value.get("value")
    if value is None or value == "":
        return None
    return cents_from_text(value)


def _decode(data):
    for encoding in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1", "replace")


def parse_fec(data):
    """Lignes d'un FEC (octets) : liste de dicts par nom de colonne. Séparateur : tabulation, barre verticale ou ;."""
    text = _decode(data).replace("\r\n", "\n").replace("\r", "\n")
    lines = [l for l in text.split("\n") if l.strip()]
    if not lines:
        return []
    head = lines[0]
    sep = "\t" if "\t" in head else "|" if "|" in head else ";"
    names = [c.strip().lstrip("﻿") for c in head.split(sep)]
    if "JournalCode" not in names:
        raise FecError("en-tête de FEC introuvable (colonne JournalCode)")
    rows = []
    for line in lines[1:]:
        cells = line.split(sep)
        cells += [""] * (len(names) - len(cells))
        rows.append(dict(zip(names, (c.strip() for c in cells))))
    return rows


def _fec_date(text):
    try:
        return datetime.datetime.strptime(str(text).strip()[:8], "%Y%m%d").date()
    except ValueError:
        return None


class Ledger:
    """Le contenu des FEC du cabinet : écritures par fichier (le plus récent en dernier) et comptes de tiers."""

    def __init__(self):
        self.files = []        # [{name, entries: [Entry]}] du plus ancien au plus récent
        self.aux = {}          # code auxiliaire -> libellé (CompAuxLib)
        self.invoice_aux = {}  # n° de pièce de vente -> code client

    @property
    def empty(self):
        return not any(f["entries"] for f in self.files)

    def bank_dates(self):
        dates = [e["date"] for f in self.files for e in f["entries"] if e["journal"] == "BQ"]
        return (min(dates), max(dates)) if dates else None


def _entries(rows):
    grouped, order = {}, []
    for row in rows:
        date = _fec_date(row.get("EcritureDate"))
        if not date:
            continue
        key = (row.get("JournalCode", ""), row.get("EcritureNum") or f"{row.get('PieceRef')}|{date}")
        if key not in grouped:
            grouped[key] = {"journal": key[0], "num": key[1], "date": date, "piece": row.get("PieceRef", ""), "lines": []}
            order.append(key)
        debit, credit = cents_from_text(row.get("Debit")), cents_from_text(row.get("Credit"))
        grouped[key]["lines"].append({"compte": row.get("CompteNum", ""), "complib": row.get("CompteLib", ""),
                                      "aux": row.get("CompAuxNum", ""), "auxlib": row.get("CompAuxLib", ""),
                                      "net": debit - credit})
    return [grouped[k] for k in order]


def load_dir(path):
    """Lit tous les FEC de `path` (hors `exports.json`). Un fichier plus récent (dernière écriture) passe après."""
    ledger = Ledger()
    if not os.path.isdir(path):
        return ledger
    loaded = []
    for name in sorted(os.listdir(path)):
        full = os.path.join(path, name)
        if name.startswith(".") or name == EXPORTS_FILE or not os.path.isfile(full):
            continue
        with open(full, "rb") as handle:
            entries = _entries(parse_fec(handle.read()))
        if entries:
            loaded.append((max(e["date"] for e in entries), name, entries))
    for _, name, entries in sorted(loaded, key=lambda item: (item[0], item[1])):
        ledger.files.append({"name": name, "entries": entries})
        for entry in entries:
            for line in entry["lines"]:
                if line["aux"]:
                    ledger.aux[line["aux"]] = line["auxlib"] or ledger.aux.get(line["aux"], "")
                    if entry["journal"] == "VT" and line["compte"].startswith("411") and entry["piece"]:
                        ledger.invoice_aux[entry["piece"]] = line["aux"]
    return ledger


# --- Apprentissage : FEC <-> Qonto -------------------------------------------------------------------------------------

def third_name(transaction):
    return (transaction.get("clean_counterparty_name") or transaction.get("label") or "").strip()


def third_key(transaction):
    return norm(third_name(transaction))


def _value_date(transaction):
    stamp = releve.paris(transaction.get("settled_at") or transaction.get("emitted_at"))
    return stamp.date() if stamp else None


def _is_bank(line):
    return line["compte"].startswith("512")


def _main_counterpart(entry):
    others = [l for l in entry["lines"] if not _is_bank(l)]
    if not others:
        return None
    return max(others, key=lambda l: abs(l["net"]))


class Knowledge:
    """Ce que l'outil a appris des FEC : imputations passées par tiers, derniers achats par fournisseur."""

    def __init__(self, ledger, history):
        self.ledger = ledger
        self.history = history        # (clé de tiers, sens) -> [imputation par date croissante]
        self.purchases = {}           # code fournisseur -> dernière écriture d'achat
        self.existing = [(code, label) for code, label in ledger.aux.items()]
        for f in ledger.files:
            for entry in sorted((e for e in f["entries"] if e["journal"] == "AC"), key=lambda e: e["date"]):
                supplier = next((l for l in entry["lines"] if l["aux"] and l["compte"].startswith("401")), None)
                if supplier:
                    self.purchases[supplier["aux"]] = entry

    def last_imputation(self, key, side):
        items = self.history.get((key, side))
        if not items:
            return None
        last = items[-1]
        same = [i for i in items if (i["compte"], i["aux"]) == (last["compte"], last["aux"])]
        counts = {}
        for i in items:
            counts[(i["compte"], i["aux"])] = counts.get((i["compte"], i["aux"]), 0) + 1
        return {"last": last, "n": len(items), "share": len(same) / len(items), "counts": counts, "items": items}


def learn(ledger, transactions):
    """Rapproche les lignes de banque (journal BQ) des transactions Qonto : montant exact et date de valeur ±7 jours."""
    txs = [(t, releve.signed_cents(t), _value_date(t)) for t in releve.unique_transactions(transactions)]
    matched = {}                       # id de transaction -> imputation (le FEC le plus récent l'emporte)
    for f in ledger.files:
        used = set()
        for entry in sorted((e for e in f["entries"] if e["journal"] == "BQ"), key=lambda e: e["date"]):
            net = sum(l["net"] for l in entry["lines"] if _is_bank(l))
            counterpart = _main_counterpart(entry)
            if not net or counterpart is None:
                continue
            best = None
            for t, cents, when in txs:
                if t.get("id") in used or cents != net or when is None:
                    continue
                gap = abs((when - entry["date"]).days)
                if gap <= MATCH_DAYS and (best is None or gap < best[0]):
                    best = (gap, t, when)
            if best:
                _, t, when = best
                used.add(t.get("id"))
                matched[t.get("id")] = {"compte": counterpart["compte"], "aux": counterpart["aux"],
                                        "auxlib": counterpart["auxlib"], "complib": counterpart["complib"],
                                        "date": when, "key": third_key(t), "side": "credit" if net > 0 else "debit"}
    history = {}
    for item in sorted(matched.values(), key=lambda i: i["date"]):
        if item["key"]:
            history.setdefault((item["key"], item["side"]), []).append(item)
    return Knowledge(ledger, history)


# --- Imputation d'une opération ------------------------------------------------------------------------------------

def _line(compte, cents, aux="", auxlib="", complib="", ref=None):
    return {"compte": compte, "aux": aux, "auxlib": auxlib, "complib": complib, "cents": cents, "ref": ref}


def _tiers_lib(compte):
    return "Fournisseurs" if compte.startswith("401") else "Clients" if compte.startswith("411") else ""


def sum_state(states):
    return "new" if "new" in states else "verif" if "verif" in states else "sure"


class Planner:
    """
    Imputation et écritures du mois. Créé par l'orchestration, appelé par `releve.build_model` avec les opérations du
    mois dans l'ordre du relevé, puis `write()` produit le zip une fois le relevé vérifié.
    """

    def __init__(self, society, year, month, knowledge, gf_credits=None, invoices=None, sales=None,
                 reimbursement=None, other_ibans=(), other_names=(), read=None, sales_problem=""):
        self.society = getattr(society, "value", society)
        self.year, self.month = year, month
        self.knowledge = knowledge
        self.gf_credits = gf_credits
        self.invoices = prepare_invoices(invoices)
        self.sales = list(sales or [])
        self.reimbursement = [norm(n) for n in (reimbursement or REIMBURSEMENT_DEFAULT) if norm(n)]
        self.other_ibans, self.other_names = other_ibans, other_names
        self.read = read or releve._read
        self.sales_problem = sales_problem
        self.existing = list(knowledge.existing)       # + codes créés pendant cette génération
        self.created = {}                              # (type, clé de tiers) -> imputation
        self.entries, self.ops, self.problems = [], [], []
        self.attachments = {}
        self.letters = 0
        self.failure = ""                              # erreur du planificateur : le relevé retombe sur F1, pas de FEC
        self.blocked = ""                              # mois déjà exporté : relevé imputé, mais aucun zip FEC
        self._labels = {}
        self.pieces_pdf = {}                           # nom de PDF -> (enregistrement Qonto | octets, nom d'origine)

    # -- codes ----------------------------------------------------------------------------------------------------------

    def _new_code(self, kind, name):
        key = (kind, norm(name))
        if key in self.created:
            return self.created[key]
        result = build_code(kind, name, self.existing)
        if result["code"] and result["state"] == "new":
            self.existing.append((result["code"], upper_name(name)))
        self.created[key] = result
        return result

    # -- imputation -----------------------------------------------------------------------------------------------------

    def impute(self, transaction, cents):
        """{state, why, lines, ref} d'une opération. Ordre de la spec (étapes 1 à 6)."""
        credit = cents > 0
        side = "credit" if credit else "debit"
        name = third_name(transaction)
        key = third_key(transaction)
        solio_credit = self.society == "solio" and credit
        unreliable = ""

        # 1. Encaissement SOLIO : un compte client par client, d'après GuestFlow.
        if solio_credit and self.gf_credits is not None:
            found = self.gf_credits.get(transaction.get("id"))
            if found and found.get("state") == "reconciled" and found.get("allocations"):
                result = self._from_guestflow(cents, found)
                if result is not None:
                    return result
                unreliable = "Détail GuestFlow incohérent (allocations supérieures au crédit) : montants à revoir dans GuestFlow"

        # 2. Encaissement d'une facture ADN-Dev émise dans Qonto.
        if credit and self.invoices:
            paid = self._paid_invoice(transaction, cents)
            if paid:
                return paid

        reimbursement = bool(key) and any(r in key for r in self.reimbursement)

        # 3. Tiers déjà imputé dans les FEC : le dernier compte utilisé.
        # (jamais pour un crédit SOLIO : le dernier voyageur n'est pas le payeur, 47100000 plus bas)
        learned = self.knowledge.last_imputation(key, side) if key and not solio_credit else None
        if learned:
            return self._from_history(learned, reimbursement)

        # 4. Remboursement à Adrien, jamais vu : à vérifier.
        if reimbursement:
            return {"state": "verif", "lines": [_line(WAITING, abs(cents), complib="Compte d'attente")],
                    "why": "Remboursement à Adrien : le vrai fournisseur est sur la facture jointe, pas dans Qonto.",
                    "ref": None}

        # Opérations qui ne sont pas un tiers (virement interne, frais Qonto) : compte du plan comptable, à vérifier.
        special = self._non_third(transaction, cents)
        if special:
            return special

        if solio_credit:
            why = "Crédit SOLIO non rapproché dans GuestFlow"
            if unreliable:
                why = unreliable
            elif self.gf_credits is not None and transaction.get("id") in self.gf_credits:
                why = {"partial": "Rapproché en partie dans GuestFlow", "outside": "Marqué « hors activité » dans GuestFlow"}.get(
                    self.gf_credits[transaction["id"]].get("state"), "Non rapproché dans GuestFlow")
            elif self.gf_credits is None:
                why = "Rapprochement GuestFlow indisponible pour ce crédit"
            return {"state": "verif", "lines": [_line(WAITING, abs(cents), complib="Compte d'attente")], "why": why,
                    "ref": None}

        # 6. Aucun nom exploitable.
        if not norm(name):
            return {"state": "verif", "lines": [_line(WAITING, abs(cents), complib="Compte d'attente")],
                    "why": "Aucun nom de tiers exploitable : 47100000.", "ref": None}

        # 5. Tiers nouveau : code construit comme le cabinet le fait.
        kind = "f" if not credit else "o"
        result = self._new_code(kind, name)
        if result["code"] is None:
            return {"state": "verif", "lines": [_line(WAITING, abs(cents), complib="Compte d'attente")],
                    "why": "Aucun nom de tiers exploitable : 47100000.", "ref": None}
        compte = "411" if credit else "401"
        auxlib = self._aux_label(result["code"], name)
        if result["state"] == "verif":
            return {"state": "verif", "lines": [_line(compte, abs(cents), result["code"], auxlib, _tiers_lib(compte))],
                    "why": f"Compte existant {result['code']} repris d'après le nom du tiers : jamais vu sous ce nom "
                           f"dans Qonto.", "ref": None}
        return {"state": "new", "lines": [_line(compte, abs(cents), result["code"], upper_name(name), _tiers_lib(compte))],
                "why": "Tiers jamais vu dans les FEC : code construit comme le cabinet le fait.", "ref": None,
                "new_code": result["code"]}

    def _aux_label(self, code, name):
        return self.knowledge.ledger.aux.get(code) or upper_name(name)

    def _non_third(self, transaction, cents):
        operation = transaction.get("operation_type")
        if releve.is_intercompany(transaction, self.other_ibans, self.other_names):
            return {"state": "verif", "lines": [_line(INTERCOMPANY[0], abs(cents), complib=INTERCOMPANY[1])],
                    "why": "Virement entre sociétés du groupe : compte courant à confirmer.", "ref": None}
        if operation in releve.OPERATION_ACCOUNTS:
            account, label = releve.OPERATION_ACCOUNTS[operation]
            return {"state": "verif", "lines": [_line(account, abs(cents), complib=label)],
                    "why": "Opération bancaire jamais vue dans les FEC : compte du plan comptable.", "ref": None}
        return None

    def _sale_client(self, allocation):
        """(code, libellé) du client de la vente du mois qui porte le paiement ou la facture de cette allocation."""
        keys = [k for k in ((allocation.get("invoice") or {}).get("number"), allocation.get("paymentId")) if k]
        for sale in self.sales:
            own = set(sale.get("paymentIds") or ()) | ({sale["invoiceNumber"]} if sale.get("invoiceNumber") else set())
            if own & set(keys):
                line = next((l for l in sale.get("lines") or [] if str(l.get("account") or "").startswith("411") and l.get("aux")), None)
                if line:
                    return line["aux"], line.get("auxLabel") or ""
        return None

    def _from_guestflow(self, cents, credit):
        """Imputation d'un crédit SOLIO d'après GuestFlow ; None si le détail est incohérent (allocation négative ou
        total supérieur au crédit) : l'appelant l'envoie alors en 47100000, à vérifier."""
        grouped, order = {}, []
        for allocation in credit["allocations"]:
            amount = allocation.get("amountCents")
            if not isinstance(amount, int) or amount < 0:
                return None
            if amount == 0:
                continue
            sale_client = self._sale_client(allocation)
            code = sale_client[0] if sale_client else releve.client_account(allocation.get("client"))
            if code not in grouped:
                grouped[code] = {"cents": 0, "name": (sale_client[1] if sale_client and sale_client[1] else allocation.get("client")),
                                 "ref": None}
                order.append(code)
            grouped[code]["cents"] += amount
            number = (allocation.get("invoice") or {}).get("number") or allocation.get("paymentId")
            grouped[code]["ref"] = grouped[code]["ref"] or number
        if not order:
            return None
        lines, states = [], []
        for code in order:
            known = code in self.knowledge.ledger.aux
            states.append("sure" if known else "new")
            lines.append(_line("411", grouped[code]["cents"], code,
                               self.knowledge.ledger.aux.get(code) or upper_name(grouped[code]["name"] or "Client"),
                               "Clients", grouped[code]["ref"]))
        total = sum(l["cents"] for l in lines)
        if total > abs(cents):
            return None
        why = ""
        if any(s == "new" for s in states):
            why = "Un client de GuestFlow n'a pas encore de compte dans les FEC : son compte est créé."
        if total < abs(cents):
            lines.append(_line(WAITING, abs(cents) - total, complib="Compte d'attente"))
            states.append("verif")
            why = "Le détail GuestFlow ne couvre pas tout le crédit : le reste va en 47100000."
        for line in lines:
            line["new"] = bool(line["aux"]) and line["aux"] not in self.knowledge.ledger.aux
        return {"state": sum_state(states), "lines": lines, "why": why, "ref": None, "gf": True}

    def _client_for_invoice(self, invoice):
        """(code, libellé, état) du client d'une facture émise ; calculé une fois pour la vente et l'encaissement."""
        cache = self.__dict__.setdefault("_invoice_clients", {})
        key = invoice.get("number")
        if key in cache:
            return cache[key]
        number = invoice.get("number")
        known = self.knowledge.ledger.invoice_aux.get(number)
        if known:
            result = (known, self.knowledge.ledger.aux.get(known, ""), "sure")
        else:
            client = invoice.get("client") or {}
            person = client.get("type") == "individual" or (client.get("last_name") and not client.get("name"))
            if person:
                name = client.get("last_name") or client.get("name") or ""
                built = self._new_code("v", name)
            else:
                name = client.get("name") or ""
                built = self._new_code("o", name)
            display = (" ".join(x for x in (client.get("first_name"), client.get("last_name")) if x)
                       if person else name) or name
            if built["code"] is None:
                result = (None, upper_name(display), "red")
            elif built["state"] == "verif":
                exact = norm(name) == norm(self.knowledge.ledger.aux.get(built["code"], ""))
                result = (built["code"], self.knowledge.ledger.aux.get(built["code"], upper_name(display)),
                          "sure" if exact else "verif")
            else:
                result = (built["code"], upper_name(display), "new")
        cache[key] = result
        return result

    def _paid_invoice(self, transaction, cents):
        candidates = [i for i in self.invoices if i.get("_ttc") == cents and i.get("status") == "paid"
                      and not i.get("_matched")]
        if not candidates:
            return None
        key = third_key(transaction)
        named = [i for i in candidates if key and norm((i.get("client") or {}).get("name") or "") and
                 (norm((i["client"]).get("name")) in key or key in norm((i["client"]).get("name")))]
        invoice = (named or candidates)[0]
        code, auxlib, state = self._client_for_invoice(invoice)
        if code is None:
            return None
        invoice["_matched"] = True
        sure = state == "sure" and (bool(named) or len(candidates) == 1)
        return {"state": "sure" if sure else state if state != "sure" else "verif",
                "lines": [_line("411", cents, code, auxlib, "Clients", invoice.get("number"))],
                "why": "" if sure else "Facture émise retrouvée par son montant : client à confirmer.", "ref": invoice.get("number")}

    def _from_history(self, learned, reimbursement):
        last = learned["last"]
        sure = learned["share"] >= SURE_SHARE and not reimbursement
        line = _line(last["compte"], None, last["aux"], last["auxlib"], last["complib"])
        if sure:
            return {"state": "sure", "lines": [line], "ref": None,
                    "why": f"Vu {learned['n']} fois dans les FEC" + (", toujours sur ce compte." if learned["share"] == 1 else
                                                                      f", dans {round(learned['share'] * 100)} % des cas sur ce compte.")}
        if reimbursement:
            why = "Remboursement à Adrien : le vrai fournisseur est sur la facture jointe, pas dans Qonto."
        else:
            order = sorted(learned["counts"].items(), key=lambda kv: -kv[1])
            others = ", ".join(f"{(aux or compte)} ({n} fois)" for (compte, aux), n in order
                               if (compte, aux) != (last["compte"], last["aux"]))
            why = (f"Ce tiers a eu plusieurs comptes : {last['aux'] or last['compte']} en dernier, puis {others}. "
                   f"On propose le dernier.")
        return {"state": "verif", "lines": [line], "why": why, "ref": None}

    # -- écritures ------------------------------------------------------------------------------------------------------

    def _next_letter(self):
        self.letters += 1
        n = self.letters - 1
        return chr(65 + (n // 26) % 26) + chr(65 + n % 26)

    def plan(self, ordered, pieces, attachments):
        """
        Imputation et écritures de chaque opération du mois. `ordered` : transactions dans l'ordre du relevé,
        `pieces` : n° de pièce BQ-AAMM-NNN de chacune. Renvoie une liste de dicts (un par opération) pour le relevé.
        """
        self.attachments = attachments or {}
        self.entries, self.ops = [], []
        sale_refs = {}
        overlays = []
        for transaction, piece in zip(ordered, pieces):
            cents = releve.signed_cents(transaction)
            imputation = self.impute(transaction, cents)
            when = _value_date(transaction) or datetime.date(self.year, self.month, 1)
            name = upper_name(third_name(transaction)) or "OPERATION"
            bank = {"journal": "BQ", "date": when, "piece": piece, "lib": name, "lines": [], "txid": transaction.get("id"),
                    "op": len(self.ops)}
            bank["lines"].append(self._entry_line(BANK, "Banque Qonto", "debit" if cents > 0 else "credit", abs(cents)))
            counterparts = []
            for line in imputation["lines"]:
                cp = self._entry_line(line["compte"], line["complib"], "credit" if cents > 0 else "debit",
                                      abs(cents) if line["cents"] is None else line["cents"],
                                      line["aux"], line["auxlib"])
                cp["ref"] = line.get("ref")
                cp["new"] = bool(line.get("new")) or (imputation["state"] == "new" and bool(line["aux"]))
                counterparts.append(cp)
                bank["lines"].append(cp)
            self._check_balanced(bank)
            purchase, doubt = self._purchase(transaction, cents, piece, when, name, imputation, counterparts)
            if doubt and imputation["state"] == "sure":
                imputation["state"] = "verif"
                imputation["why"] = doubt
            suffix = SUFFIX_NEW if imputation["state"] == "new" else SUFFIX_VERIF if imputation["state"] == "verif" else ""
            bank["lib"] = name + suffix
            if purchase:
                purchase["lib"] = name + (SUFFIX_VERIF if doubt else "")
            self.entries.append(bank)
            op = {"txid": transaction.get("id"), "state": imputation["state"], "why": imputation["why"],
                  "lines": imputation["lines"], "entries": [bank], "pdfs": [], "gf": bool(imputation.get("gf"))}
            if purchase:
                self.entries.append(purchase)
                op["entries"].append(purchase)
            for cp in counterparts:
                if cp.get("ref"):
                    sale_refs.setdefault(cp["ref"], []).append(cp)
            self.ops.append(op)
            overlays.append(op)
        self._sales_entries()
        self._letter_sales(sale_refs)
        for op, transaction, piece in zip(self.ops, ordered, pieces):
            records = self.attachments.get(transaction.get("id")) or []
            for number, record in enumerate(records, start=1):
                name = f"{piece}.pdf" if number == 1 else f"{piece}_{number}.pdf"
                op["pdfs"].append(name)
                self.pieces_pdf[name] = ("record", record)
        for entry in self.entries:
            entry["pdf"] = entry.get("pdf") or (entry["piece"] + ".pdf" if entry["piece"] + ".pdf" in self.pieces_pdf else "")
        return overlays

    @staticmethod
    def _entry_line(compte, complib, side, cents, aux="", auxlib=""):
        return {"compte": compte, "complib": complib or "", "aux": aux, "auxlib": auxlib,
                "debit": cents if side == "debit" else 0, "credit": cents if side == "credit" else 0, "let": "", "new": False}

    @staticmethod
    def _check_balanced(entry):
        debit = sum(l["debit"] for l in entry["lines"])
        credit = sum(l["credit"] for l in entry["lines"])
        if debit != credit:
            raise FecError(f"écriture déséquilibrée ({entry['piece']}) : débit {debit} ≠ crédit {credit}")

    def _purchase(self, transaction, cents, piece, when, name, imputation, counterparts):
        """Écriture d'achat (AC) : un débit avec justificatif, fournisseur 401 déjà connu avec un achat dans les FEC.
        Renvoie (écriture ou None, raison du doute ou « »)."""
        if cents >= 0 or not (self.attachments.get(transaction.get("id")) or []):
            return None, ""
        supplier = next((c for c in counterparts if c["compte"].startswith("401") and c["aux"]), None)
        if supplier is None or imputation["state"] == "new":
            return None, ""
        last = self.knowledge.purchases.get(supplier["aux"])
        if not last:
            return None, ""
        charges = [l for l in last["lines"] if not l["aux"] and not l["compte"].startswith("445") and l["net"] > 0]
        vats = [l for l in last["lines"] if l["compte"].startswith("445") and l["net"] > 0]
        if not charges:
            return None, ""
        ttc = abs(cents)
        doubt = ""
        vat = releve.cents_of(transaction, "vat_amount")
        if not vats:
            vat = 0
        elif vat is None:
            vat, doubt = 0, "TVA inconnue de Qonto : écriture d'achat sans TVA, à confirmer."
        vat = min(max(vat, 0), ttc)
        if len({l["compte"] for l in charges}) > 1 or len({l["compte"] for l in vats}) > 1:
            doubt = doubt or "La dernière facture de ce fournisseur avait plusieurs comptes ou taux : on propose le premier."
        charge = charges[0]
        lines = [self._entry_line(supplier["compte"], supplier["complib"], "credit", ttc, supplier["aux"], supplier["auxlib"]),
                 self._entry_line(charge["compte"], charge["complib"], "debit", ttc - vat)]
        if vat:
            lines.append(self._entry_line(vats[0]["compte"], vats[0]["complib"], "debit", vat))
        entry = {"journal": "AC", "date": when, "piece": piece, "lib": name, "lines": lines,
                 "txid": transaction.get("id"), "op": len(self.ops)}
        self._check_balanced(entry)
        letter = self._next_letter()
        supplier["let"] = letter
        lines[0]["let"] = letter
        return entry, doubt

    def _sales_entries(self):
        """Journal VT : factures émises dans Qonto (ADN-Dev) ou ventes GuestFlow (SOLIO)."""
        for invoice in self.invoices:
            issue = _fec_iso(invoice.get("issue_date"))
            if issue is None or (issue.year, issue.month) != (self.year, self.month):
                continue
            if invoice.get("status") in ("canceled", "cancelled", "draft"):
                continue
            ttc = invoice.get("_ttc")
            if ttc is None:
                continue
            vat = min(max(money_cents(invoice.get("vat_amount")) or 0, 0), ttc)
            code, auxlib, state = self._client_for_invoice(invoice)
            if code is None:
                self.problems.append(f"facture {invoice.get('number')} : client sans nom exploitable, écriture de vente non produite")
                continue
            suffix = SUFFIX_NEW if state == "new" else SUFFIX_VERIF if state == "verif" else ""
            lines = [self._entry_line("411", "Clients", "debit", ttc, code, auxlib),
                     self._entry_line(SALES_ACCOUNT, "Location", "credit", ttc - vat)]
            lines[0]["new"] = state == "new"
            if vat:
                lines.append(self._entry_line(SALES_VAT_ACCOUNT, "TVA collectée", "credit", vat))
            entry = {"journal": "VT", "date": issue, "piece": str(invoice.get("number") or ""),
                     "lib": upper_name(f"{invoice.get('number')} {auxlib}") + suffix, "lines": lines, "txid": None, "op": None,
                     "pdf_bytes": invoice.get("pdf"), "pdf": ""}
            self._check_balanced(entry)
            self.entries.append(entry)
        for sale in self.sales:
            lines = []
            for l in sale.get("lines") or []:
                account = str(l.get("account"))
                line = self._entry_line(account, l.get("label") or self._account_label(account),
                                        "debit" if l.get("debitCents") else "credit",
                                        int(l.get("debitCents") or l.get("creditCents") or 0), l.get("aux") or "",
                                        l.get("auxLabel") or "")
                if line["aux"] and account.startswith("411") and line["aux"] not in self.knowledge.ledger.aux:
                    line["new"] = True
                    line["auxlib"] = line["auxlib"] or upper_name(sale.get("label") or line["aux"])
                else:
                    line["auxlib"] = line["auxlib"] or self.knowledge.ledger.aux.get(line["aux"], "")
                lines.append(line)
            suffix = SUFFIX_NEW if any(l["new"] for l in lines) else ""
            entry = {"journal": "VT", "date": _fec_iso(sale.get("date")) or datetime.date(self.year, self.month, 1),
                     "piece": str(sale.get("piece") or ""), "lib": upper_name(sale.get("label") or sale.get("piece")) + suffix,
                     "lines": lines, "txid": None, "op": None, "invoice": sale.get("invoiceNumber"),
                     "paymentIds": list(sale.get("paymentIds") or []),
                     "pdf_bytes": _sale_pdf(sale), "pdf": ""}
            try:
                self._check_balanced(entry)
            except FecError as e:
                self.problems.append(f"vente GuestFlow {sale.get('piece')} ignorée : {e}")
                continue
            self.entries.append(entry)

    def _account_label(self, account):
        """CompteLib d'un compte sans libellé : celui des FEC du cabinet, puis le plan comptable de l'outil, puis un
        libellé générique (location, TVA collectée, clients)."""
        if account not in self._labels:
            found = ""
            for f in self.knowledge.ledger.files:
                for entry in f["entries"]:
                    for l in entry["lines"]:
                        if l["compte"] == account and l["complib"]:
                            found = l["complib"]
            found = found or releve.account_labels().get(account) or (
                "Clients" if account.startswith("411") else "TVA collectée" if account.startswith("445")
                else "Location" if account.startswith("706") else "")
            self._labels[account] = found
        return self._labels[account]

    def _letter_sales(self, refs):
        """Même lettre sur l'encaissement et la vente d'une même facture, quand les deux sont dans ce FEC."""
        sales = {}
        for entry in self.entries:
            if entry["journal"] == "VT":
                sales[entry.get("invoice") or entry["piece"]] = entry
                for payment in entry.get("paymentIds") or ():
                    sales[payment] = entry
        # Une vente peut être payée en plusieurs fois : tous les encaissements qui visent la même vente sont lettrés
        # ensemble, et seulement si leur somme égale la ligne 411 de la vente ; sinon rien n'est lettré.
        groups = {}
        for ref, cps in refs.items():
            entry = sales.get(ref)
            if entry is None:
                continue
            group = groups.setdefault(id(entry), (entry, []))
            for cp in cps:
                if not any(cp is other for other in group[1]):
                    group[1].append(cp)
        for entry, cps in groups.values():
            client = next((l for l in entry["lines"] if l["compte"].startswith("411")), None)
            if client is None:
                continue
            mine = [cp for cp in cps if cp["aux"] == client["aux"]]
            if not mine or sum(cp["credit"] - cp["debit"] for cp in mine) != client["debit"] - client["credit"]:
                continue
            letter = self._next_letter()
            client["let"] = letter
            for cp in mine:
                cp["let"] = letter

    # -- chiffres -----------------------------------------------------------------------------------------------------

    def counts(self):
        counts = {"sure": 0, "verif": 0, "new": 0}
        for op in self.ops:
            counts[op["state"]] += 1
        return counts

    def display(self, op):
        """(compte affiché, libellé du compte) d'une opération pour le relevé."""
        lines = op["lines"]
        first = lines[0]
        shown = first["aux"] or first["compte"]
        if len(lines) > 1:
            shown += f" +{len(lines) - 1}"
        label = first["complib"] or _tiers_lib(first["compte"])
        return (f"{first['compte'][:3]} · {shown}" if first["aux"] else shown), label

    # -- écriture du zip --------------------------------------------------------------------------------------------------

    def _pdfs(self):
        """{nom: octets} des pièces jointes, converties en PDF ; avertissements pour celles qui ne le sont pas."""
        out = {}
        for name, (kind, record) in self.pieces_pdf.items():
            try:
                data = self.read(record["path"])
                pdf = to_pdf(data, record.get("name") or "")
            except Exception as e:                            # une pièce illisible ne bloque pas le FEC
                pdf, why = None, f"{type(e).__name__}: {e}"
            else:
                why = "format non pris en charge" if pdf is None else ""
            if pdf is None:
                self.problems.append(f"justificatif « {record.get('name')} » non converti en PDF ({why}) : absent du zip FEC")
            else:
                out[name] = pdf
        for entry in self.entries:
            raw = entry.get("pdf_bytes")
            if raw:
                name = re.sub(r"[^A-Za-z0-9._-]+", "_", entry["piece"]) + ".pdf"
                out[name] = raw
                entry["pdf"] = name
        return out

    def rows(self):
        """Lignes du FEC, dans l'ordre : date, journal (VT, AC, BQ), pièce."""
        ordered = sorted(self.entries, key=lambda e: (e["date"], JOURNAL_RANK[e["journal"]], e["piece"]))
        rows = []
        letter_dates = {}
        for entry in ordered:
            for line in entry["lines"]:
                if line.get("let"):
                    letter_dates[line["let"]] = max(letter_dates.get(line["let"], entry["date"]), entry["date"])
        for number, entry in enumerate(ordered, start=1):
            self._check_balanced(entry)
            date = entry["date"].strftime("%Y%m%d")
            piece = entry["piece"]
            for line in sorted(entry["lines"], key=lambda l: l["credit"] > 0):
                letter = line.get("let") or ""
                rows.append([entry["journal"], JOURNALS[entry["journal"]], str(number), date, line["compte"],
                             line["complib"] or _tiers_lib(line["compte"]) or "", line["aux"], line["auxlib"], piece, date,
                             entry["lib"], fec_amount(line["debit"]), fec_amount(line["credit"]), letter,
                             letter_dates[letter].strftime("%Y%m%d") if letter else "", date, "", ""])
        return rows

    def fec_bytes(self):
        text = "\r\n".join("\t".join(_clean(c) for c in row) for row in [FEC_COLUMNS] + self.rows()) + "\r\n"
        return text.encode("latin-1", "replace")

    def write(self, directory, siren, today=None):
        """Écrit `<SIREN>FEC<AAAAMMJJ>.zip` dans `directory`. Renvoie le chemin."""
        siren = re.sub(r"\D", "", str(siren or ""))
        if len(siren) != 9:
            raise FecError("SIREN absent ou invalide dans la configuration (9 chiffres attendus)")
        last = (datetime.date(self.year, self.month, 28) + datetime.timedelta(days=4)).replace(day=1) - datetime.timedelta(days=1)
        stem = f"{siren}FEC{last.strftime('%Y%m%d')}"
        pdfs = self._pdfs()
        data = self.fec_bytes()
        path = os.path.join(directory, stem + ".zip")
        os.makedirs(directory, exist_ok=True)
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr(stem + ".txt", data)
            for name, content in pdfs.items():
                archive.writestr(name, content)
        return path


LATIN1_FALLBACK = {"œ": "oe", "Œ": "OE", "’": "'", "‘": "'", "“": '"', "”": '"', "–": "-", "—": "-", "…": "...", "€": "EUR",
                   "\u202f": " ", "\u2009": " "}


def _clean(cell):
    """Une cellule du FEC : jamais de tabulation ni de saut de ligne, et uniquement des caractères latin-1."""
    text = re.sub(r"[\t\r\n]+", " ", str(cell))
    out = []
    for char in text:
        try:
            char.encode("latin-1")
            out.append(char)
        except UnicodeEncodeError:
            plain = LATIN1_FALLBACK.get(char) or "".join(
                c for c in unicodedata.normalize("NFKD", char) if not unicodedata.combining(c)).encode("ascii", "ignore").decode()
            out.append(plain)
    return "".join(out)


def fec_amount(cents):
    if cents < 0:
        raise FecError(f"montant négatif refusé dans le FEC ({cents} centimes)")
    return f"{cents // 100},{cents % 100:02d}"


def _fec_iso(text):
    try:
        return datetime.date.fromisoformat(str(text)[:10])
    except ValueError:
        return None


def _sale_pdf(sale):
    pdf = sale.get("pdf")
    if isinstance(pdf, (bytes, bytearray)):
        return bytes(pdf)
    if isinstance(pdf, dict) and pdf.get("base64"):
        try:
            return base64.b64decode(pdf["base64"], validate=True)
        except ValueError:
            return None
    return None


def prepare_invoices(invoices):
    """Ajoute `_ttc` (centimes) à chaque facture émise lue dans Qonto."""
    out = []
    for invoice in invoices or []:
        invoice = dict(invoice)
        invoice["_ttc"] = money_cents(invoice.get("total_amount"))
        out.append(invoice)
    return out


# --- Justificatif -> PDF (sans réencodage des pixels) ---------------------------------------------------------------------

def _pdf_document(width, height, stream, filters, colorspace, extra="", rotate=0):
    scale = min(595.0 / width, 842.0 / height, 1.0) if max(width, height) > 842 else 1.0
    page_w, page_h = width * scale, height * scale
    content = f"q {page_w:.2f} 0 0 {page_h:.2f} 0 0 cm /Im0 Do Q".encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {page_w:.2f} {page_h:.2f}] /Contents 4 0 R "
         f"/Resources << /XObject << /Im0 5 0 R >> >>" + (f" /Rotate {rotate}" if rotate else "") + " >>").encode(),
        b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream",
        (f"<< /Type /XObject /Subtype /Image /Width {width} /Height {height} /ColorSpace {colorspace} "
         f"/BitsPerComponent 8 /Filter {filters} {extra}/Length {len(stream)} >>\nstream\n").encode() + stream + b"\nendstream",
    ]
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(out.tell())
        out.write(f"{number} 0 obj\n".encode() + body + b"\nendobj\n")
    xref = out.tell()
    out.write(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode())
    for offset in offsets:
        out.write(f"{offset:010d} 00000 n \n".encode())
    out.write(f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    return out.getvalue()


EXIF_ROTATE = {1: 0, 3: 180, 6: 90, 8: 270}


def _pil():
    from PIL import Image
    return Image


def jpeg_to_pdf(data):
    """PDF d'une photo JPEG : les octets du JPEG sont embarqués tels quels (DCTDecode), mêmes pixels."""
    Image = _pil()
    image = Image.open(io.BytesIO(data))
    if image.format != "JPEG":
        return None
    orientation = 1
    try:
        orientation = int(image.getexif().get(274, 1))
    except Exception:
        pass
    if orientation not in EXIF_ROTATE or image.mode not in ("L", "RGB", "CMYK"):
        return pixels_to_pdf(data)           # orientation en miroir ou mode rare : repassage par les pixels, sans perte
    space = {"L": "/DeviceGray", "RGB": "/DeviceRGB", "CMYK": "/DeviceCMYK"}[image.mode]
    extra = "/Decode [1 0 1 0 1 0 1 0] " if image.mode == "CMYK" else ""
    width, height = image.size
    if EXIF_ROTATE[orientation] in (90, 270):
        return _pdf_document(width, height, data, "/DCTDecode", space, extra, EXIF_ROTATE[orientation])
    return _pdf_document(width, height, data, "/DCTDecode", space, extra, 0)


def pixels_to_pdf(data):
    """PDF d'une image décodée : pixels RVB compressés sans perte (Flate), orientation EXIF appliquée."""
    Image = _pil()
    from PIL import ImageOps
    image = Image.open(io.BytesIO(data))
    image = ImageOps.exif_transpose(image)
    if image.mode in ("RGBA", "LA") or "transparency" in image.info:
        rgba = image.convert("RGBA")
        base = Image.new("RGB", rgba.size, (255, 255, 255))
        base.paste(rgba, mask=rgba.split()[3])
        image = base
    image = image.convert("RGB")
    width, height = image.size
    return _pdf_document(width, height, zlib.compress(image.tobytes()), "/FlateDecode", "/DeviceRGB")


def to_pdf(data, name=""):
    """PDF d'un justificatif : PDF inchangé, photo/image intégrée sans perte ; None si le format n'est pas pris en charge."""
    kind = releve.sniff(data, name)
    if kind == "pdf":
        return data
    if kind == "jpeg":
        return jpeg_to_pdf(data)
    if kind in ("png", "gif", "webp"):
        return pixels_to_pdf(data)
    if kind in ("heic", "tiff"):
        png = releve.convert_to_png(data)
        return pixels_to_pdf(png) if png else None
    return None


# --- Lecture des factures émises dans Qonto --------------------------------------------------------------------------------

def fetch_client_invoices(base_url, headers, http_get=None):
    """Factures clients émises dans Qonto (`client_invoices`), toutes pages, avec leur PDF quand le lien répond."""
    import requests
    http_get = http_get or requests.get
    out, page = [], 1
    while page:
        response = http_get(base_url + "client_invoices", headers=headers, timeout=60,
                            params={"per_page": 100, "current_page": page})
        response.raise_for_status()
        data = response.json()
        out += data.get("client_invoices") or []
        page = (data.get("meta") or {}).get("next_page")
    for invoice in out:
        url = invoice.get("invoice_url") or invoice.get("pdf_url")
        if url:
            try:
                answer = http_get(url, headers=headers, timeout=60)
                if answer.status_code == 200 and answer.content[:4] == b"%PDF":
                    invoice["pdf"] = answer.content
            except Exception:
                pass
    return out
