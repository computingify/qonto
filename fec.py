"""
FEC du mois pour ACD (spec 011, F2) : `<SIREN>FEC<AAAAMMJJ>.zip`.

Le FEC du mois (18 colonnes, tabulation, latin-1, CRLF) et un PDF par pièce, à importer dans ACD. Les comptes sont
appris UNIQUEMENT des FEC du cabinet, déposés dans `fec/<societe>/` (jamais versionnés, jamais mis dans le zip) :
le tiers Qonto est rapproché des lignes de banque du FEC (montant exact, date de valeur à ±7 jours).

Ce module est pur : aucun réseau (sauf `fetch_client_invoices`, appelé par l'orchestration), aucun accès à
`confidential.json`. Les données arrivent en paramètres.
"""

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
MOLLIE_LIB, MOLLIE_RANK = "MOLLIE", 0.5


class _Journals(dict):
    """Tout code de journal inconnu qui n'est ni VT, ni AC, ni BQ est le journal Mollie réglé dans GuestFlow."""

    def __init__(self, known, default):
        super().__init__(known)
        self.default = default

    def __missing__(self, key):
        return self.default


JOURNALS = _Journals({"BQ": "QONTO", "AC": "ACHATS", "VT": "VENTES"}, MOLLIE_LIB)
JOURNAL_RANK = _Journals({"VT": 0, "AC": 1, "BQ": 2}, MOLLIE_RANK)     # le journal Mollie se range entre VT et AC
MOLV_PREFIX = "MOLV-"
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


def build_code(kind, name, existing, limit=CODE_MAX):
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
        return {"code": ("C" + n.replace(" ", "")[:6])[:limit], "state": "new", "steps": []}
    stop = STOP_ORG if kind == "o" else STOP
    words = _significant(n, stop)
    if not words:
        return {"code": None, "state": "red", "steps": []}
    prefix = "C" if kind == "o" else "F"
    code = (prefix + words[0])[:limit]
    key = " ".join(words)
    pool = [(c, l) for c, l in existing if c.startswith(prefix)]
    for c, label in pool:
        l = _label_key(label, stop)
        if l and (l == key or f" {l} " in f" {key} " or f" {key} " in f" {l} "):
            return {"code": c, "state": "verif", "steps": []}
    if any(c == code for c, _ in pool):
        k = 2
        while True:
            candidate = code[:limit - len(str(k))] + str(k)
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
    text = str(text or "").replace(" ", "").replace(" ", "")
    if "," in text and "." in text:                       # « 1.234,56 » ou « 1,234.56 » : le dernier signe est la décimale
        text = text.replace(".", "").replace(",", ".") if text.rfind(",") > text.rfind(".") else text.replace(",", "")
    text = text.replace(",", ".")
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
    """Date d'un FEC du cabinet : AAAAMMJJ, ou la forme d'un autre export (JJ/MM/AAAA, AAAA-MM-JJ, JJ-MM-AAAA)."""
    text = str(text).strip()
    stamped = re.fullmatch(r"(\d{8})(?:[ T]?\d{2}:?\d{2}(?::?\d{2})?)", text)      # AAAAMMJJ suivi d'une heure
    if stamped:
        text = stamped.group(1)
    if re.fullmatch(r"\d{8}", text) or not text:
        formats = ("%Y%m%d", "%d%m%Y")
    else:
        formats = ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y")
    for form in formats:
        try:
            return datetime.datetime.strptime(text, form).date()
        except ValueError:
            continue
    return None


# --- Dialecte du cabinet : la forme exacte de ses FEC (exports d'ACD), reprise pour le FEC du mois -------------------------

NORMATIVE = {name.lower(): name for name in FEC_COLUMNS}
_DATE_PATTERNS = [(re.compile(r"^\d{4}-\d{2}-\d{2}$"), "%Y-%m-%d"), (re.compile(r"^\d{2}/\d{2}/\d{4}$"), "%d/%m/%Y"),
                  (re.compile(r"^\d{2}-\d{2}-\d{4}$"), "%d-%m-%Y"), (re.compile(r"^\d{2}\.\d{2}\.\d{4}$"), "%d.%m.%Y")]
AMOUNT_ZEROS = ("", "0", "0,00", "0.00", "0,0", "0.0")


def sanitize_piece(raw, limit=None):
    """PieceRef : lettres, chiffres et tirets seulement (ACD rattache le PDF par ce nom), sans accent."""
    text = unicodedata.normalize("NFKD", str(raw or ""))
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = re.sub(r"[^A-Za-z0-9-]+", "-", text)
    text = re.sub(r"-{2,}", "-", text).strip("-")
    return text[:limit].strip("-") if limit else text


class Dialect:
    """Forme d'un FEC : en-tête, séparateur, encodage, fins de ligne, dates, montants, comptes, codes, pièces.
    Les valeurs par défaut sont celles du FEC produit avant l'apprentissage (aucun FEC du cabinet)."""

    def __init__(self, **values):
        self.header = list(FEC_COLUMNS)
        self.sep = "\t"
        self.encoding = "latin-1"
        self.newline = "\r\n"
        self.final_newline = True
        self.date_format = "%Y%m%d"
        self.decimal = ","
        self.zero = "0,00"
        self.account_length = 8
        self.tier_length = None
        self.aux_max = CODE_MAX
        self.piece_max = None
        self.learned = False
        for key, value in values.items():
            setattr(self, key, value)

    def date(self, value):
        return value.strftime(self.date_format)

    def parse_date(self, text):
        """Date écrite exactement dans la forme du dialecte, sinon None."""
        try:
            parsed = datetime.datetime.strptime(str(text), self.date_format).date()
        except ValueError:
            return None
        return parsed if self.date(parsed) == str(text) else None

    def amount(self, cents):
        if cents < 0:
            raise FecError(f"montant négatif refusé dans le FEC ({cents} centimes)")
        if cents == 0:
            return self.zero
        return f"{cents // 100}{self.decimal}{cents % 100:02d}"

    def amount_pattern(self):
        return re.compile(r"^\d+" + re.escape(self.decimal) + r"\d{2}$")

    def fit_account(self, account, auxiliary=False):
        """Longueur des comptes du cabinet : complète par des zéros, ou coupe des zéros de queue ; sinon inchangé."""
        length = self.tier_length if auxiliary else self.account_length
        if not length or not account.isdigit() or len(account) == length:
            return account
        if len(account) < length:
            return account.ljust(length, "0")
        return account[:length] if not account[length:].strip("0") else account

    def summary(self):
        return {"sep": "tab" if self.sep == "\t" else self.sep, "encoding": self.encoding,
                "newline": {"\r\n": "CRLF", "\n": "LF", "\r": "CR"}.get(self.newline, self.newline),
                "dates": self.date_format, "decimal": self.decimal, "zero": self.zero,
                "account_length": self.account_length, "tier_length": self.tier_length, "aux_max": self.aux_max,
                "piece_max": self.piece_max}


def _most_common(values, default=None):
    counts = {}
    for value in values:
        counts[value] = counts.get(value, 0) + 1
    return max(counts, key=lambda v: (counts[v], str(v))) if counts else default


def detect_dialect(data):
    """Dialecte d'un FEC (octets). Ce qui ne se lit pas garde la valeur par défaut."""
    dialect = Dialect(learned=True)
    if data.startswith(b"\xef\xbb\xbf"):
        dialect.encoding = "utf-8-sig"
    else:
        try:
            data.decode("utf-8")
            if any(b > 127 for b in data):
                dialect.encoding = "utf-8"
        except UnicodeDecodeError:
            dialect.encoding = "cp1252" if any(0x80 <= b <= 0x9F for b in data) else "latin-1"
    text = _decode(data)
    dialect.newline = "\r\n" if "\r\n" in text else "\n" if "\n" in text else "\r" if "\r" in text else dialect.newline
    dialect.final_newline = text.endswith(("\n", "\r"))
    lines = [l for l in re.split(r"\r\n|\n|\r", text) if l.strip()]
    if not lines:
        return Dialect()
    head = lines[0].lstrip("﻿")
    dialect.sep = "\t" if "\t" in head else "|" if "|" in head else ";"
    names = [c.strip() for c in head.split(dialect.sep)]
    dialect.header = names
    index = {NORMATIVE[n.lower()]: i for i, n in enumerate(names) if n.lower() in NORMATIVE}
    records = []
    for line in lines[1:]:
        cells = line.split(dialect.sep)
        records.append({name: (cells[i].strip() if i < len(cells) else "") for name, i in index.items()})

    def column(name):
        return [r.get(name, "") for r in records]

    formats = []
    for cell in column("EcritureDate"):
        if re.fullmatch(r"\d{8}", cell):
            formats.append("%Y%m%d" if 1900 <= int(cell[:4]) <= 2200 else "%d%m%Y")
        else:
            formats += [f for p, f in _DATE_PATTERNS if p.match(cell)]
    dialect.date_format = _most_common(formats, dialect.date_format)
    amounts = column("Debit") + column("Credit")
    decimals = [m.group(1) for c in amounts for m in [re.match(r"^\d+([.,])\d+$", c)] if m]
    dialect.decimal = _most_common(decimals, dialect.decimal)
    dialect.zero = _most_common([c for c in amounts if c in AMOUNT_ZEROS], dialect.zero)
    plain = [len(r["CompteNum"]) for r in records if r.get("CompteNum", "").isdigit() and not r.get("CompAuxNum")
             and r["CompteNum"][:1] in "567"]
    dialect.account_length = _most_common(plain, dialect.account_length)
    tier = [len(r["CompteNum"]) for r in records if r.get("CompteNum", "").isdigit() and r.get("CompAuxNum")]
    dialect.tier_length = _most_common(tier, None)
    dialect.aux_max = max([len(x) for x in column("CompAuxNum") if x] + [CODE_MAX])    # jamais sous les 13 de la règle
    observed = max([len(p) for p in column("PieceRef")] or [0])
    dialect.piece_max = observed or None              # la limite apprise est respectée : l'outil raccourcit ses pièces
    return dialect


class Ledger:
    """Le contenu des FEC du cabinet : écritures par fichier (le plus récent en dernier) et comptes de tiers."""

    def __init__(self):
        self.files = []        # [{name, entries: [Entry]}] du plus ancien au plus récent
        self.dialect = Dialect()   # forme du FEC le plus récent du cabinet (valeurs par défaut sans FEC)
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
            raw = handle.read()
        entries = _entries(parse_fec(raw))
        if entries:
            loaded.append((max(e["date"] for e in entries), name, entries, raw))
    longest = 0
    for _, name, entries, raw in sorted(loaded, key=lambda item: (item[0], item[1])):
        ledger.files.append({"name": name, "entries": entries})
        ledger.dialect = detect_dialect(raw)           # le plus récent passe en dernier : c'est lui qui reste
        longest = max([longest] + [len(l["aux"]) for e in entries for l in e["lines"]])
        for entry in entries:
            for line in entry["lines"]:
                if line["aux"]:
                    ledger.aux[line["aux"]] = line["auxlib"] or ledger.aux.get(line["aux"], "")
                    if entry["journal"] == "VT" and line["compte"].startswith("411") and entry["piece"]:
                        ledger.invoice_aux[entry["piece"]] = line["aux"]
    ledger.dialect.aux_max = max(ledger.dialect.aux_max, longest)     # un code d'un ancien FEC reste valide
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
                 reimbursement=None, other_ibans=(), other_names=(), read=None, sales_problem="", neighbor_payouts=()):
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
        self.molv = {}                                 # id de transaction Qonto -> écriture MOLV reconnue
        # MOLV des mois voisins : un versement du 31 crédité le 2 du mois suivant reste un versement Mollie
        self.neighbor_payouts = [s for s in (neighbor_payouts or ()) if str(s.get("piece") or "").startswith(MOLV_PREFIX)]
        self.existing = list(knowledge.existing)       # + codes créés pendant cette génération
        self.dialect = getattr(knowledge.ledger, "dialect", None) or Dialect()
        self.code_limit = CODE_MAX                     # 13 caractères au plus (règle du cabinet)
        self._refs, self._ref_used = {}, {}            # pièce d'origine -> PieceRef (lettres, chiffres, tirets)
        self.created = {}                              # (type, clé de tiers) -> imputation
        self.entries, self.ops, self.problems = [], [], []
        self.attachments = {}
        self.letters = 0
        self.failure = ""                              # erreur du planificateur : le relevé retombe sur F1, pas de FEC
        self.blocked = ""                              # mois déjà exporté : relevé imputé, mais aucun zip FEC
        self._labels = {}
        self._pdf_cache = self._pdf_error = None
        self.pieces_pdf = {}                           # nom de PDF (<PieceRef>.pdf) -> justificatifs Qonto, dans l'ordre

    # -- codes ----------------------------------------------------------------------------------------------------------

    def _new_code(self, kind, name):
        key = (kind, norm(name))
        if key in self.created:
            return self.created[key]
        result = build_code(kind, name, self.existing, self.code_limit)
        if result["code"] and result["state"] == "new":
            self.existing.append((result["code"], upper_name(name)))
        self.created[key] = result
        return result

    # -- imputation -----------------------------------------------------------------------------------------------------

    def _is_reimbursement(self, transaction, key, cents):
        """
        Remboursement à l'exploitant : les trois conditions ensemble. Nom du tiers contenant tous les mots d'un nom
        configuré (mots entiers, ordre indifférent), justificatif joint (Qonto ou déposé), et référence sans « salaire »
        (« Salaires », « salairedirigeant » compris). Un crédit n'est jamais un remboursement.
        Sinon l'opération suit le chemin normal (un virement de salaire n'est pas un remboursement).
        """
        if cents >= 0 or not key or not self.reimbursement:
            return False
        words = set(key.split(" "))
        if not any(set(r.split(" ")) <= words for r in self.reimbursement):
            return False
        # self.attachments est posé par plan() avant chaque impute ; vide si impute est appelé seul.
        if not (transaction.get("attachment_ids") or (self.attachments or {}).get(transaction.get("id"))):
            return False
        return "SALAIRE" not in norm(transaction.get("reference"))

    def impute(self, transaction, cents):
        """{state, why, lines, ref} d'une opération. Ordre de la spec (étapes 1 à 6)."""
        credit = cents > 0
        side = "credit" if credit else "debit"
        name = third_name(transaction)
        key = third_key(transaction)
        solio_credit = self.society == "solio" and credit
        unreliable = ""

        # 0. Versement Mollie reconnu par son écriture MOLV : compte d'attente Mollie, jamais 411 par client.
        molv = self.molv.get(transaction.get("id")) if credit else None
        if molv is not None:
            return {"state": "sure", "lines": [_line(molv["account"], abs(cents), complib=molv["complib"])],
                    "why": f"Versement Mollie reconnu (écriture {molv['piece']} de GuestFlow).", "ref": None}
        # 0 bis. Crédit Mollie sans MOLV alors que le journal Mollie est exporté : son 411 est déjà crédité par
        # « lien payé », l'imputer en 411 d'après GuestFlow le créditerait deux fois.
        if credit and self._mollie_journal() and "MOLLIE" in norm(name).upper():
            return {"state": "verif", "lines": [_line(WAITING, abs(cents), complib="Compte d'attente")],
                    "why": "Versement Mollie sans écriture MOLV de GuestFlow en face : 47100000, à vérifier.", "ref": None}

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

        reimbursement = self._is_reimbursement(transaction, key, cents)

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
        keys = set(_allocation_keys(allocation, every=True))
        for sale in self.sales:
            if str(sale.get("piece") or "").startswith(MOLV_PREFIX):
                continue
            if keys & _sale_keys(sale):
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
                                 "ref": None, "keys": []}
                order.append(code)
            grouped[code]["cents"] += amount
            number = (allocation.get("invoice") or {}).get("number") or allocation.get("paymentId")
            grouped[code]["ref"] = grouped[code]["ref"] or number
            grouped[code]["keys"].extend(_allocation_keys(allocation))
        if not order:
            return None
        lines, states = [], []
        for code in order:
            known = code in self.knowledge.ledger.aux
            states.append("sure" if known else "new")
            lines.append(_line("411", grouped[code]["cents"], code,
                               self.knowledge.ledger.aux.get(code) or upper_name(grouped[code]["name"] or "Client"),
                               "Clients", grouped[code]["ref"]))
            lines[-1]["keys"] = grouped[code]["keys"]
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

    def bank_pieces(self, count, code):
        """N° de pièce des `count` opérations du mois (`code` = AAMM) : BQ-AAMM-NNN, raccourci (BQAAMMNNN, BQMMNNN, BQNNN) si
        les PieceRef du cabinet sont plus courtes ; FecError s'il n'y a pas de place pour numéroter les opérations."""
        limit = self.dialect.piece_max
        width = max(3, len(str(count)))
        forms = (f"BQ-{code}-{{:0{width}d}}", f"BQ{code}{{:0{width}d}}", f"BQ{code[2:]}{{:0{width}d}}", f"BQ{{:0{width}d}}")
        for form in forms:
            if not limit or len(form.format(count)) <= limit:
                return [form.format(n) for n in range(1, count + 1)]
        raise FecError(f"les pièces du cabinet font au plus {limit} caractères : impossible de numéroter {count} "
                       f"opération{'s' if count > 1 else ''} du mois (BQ + {width} chiffres au minimum)")

    def plan(self, ordered, pieces, attachments):
        """
        Imputation et écritures de chaque opération du mois. `ordered` : transactions dans l'ordre du relevé,
        `pieces` : n° de pièce BQ-AAMM-NNN de chacune. Renvoie une liste de dicts (un par opération) pour le relevé.
        """
        self.attachments = attachments or {}
        self.entries, self.ops = [], []
        sale_refs = []
        overlays = []
        self._pdf_cache = self._pdf_error = None
        self._match_molv(ordered)
        for transaction, piece in zip(ordered, pieces):
            cents = releve.signed_cents(transaction)
            if cents == 0:                                 # jamais de ligne nulle dans le FEC : l'opération reste au relevé
                line = _line(WAITING, 0, complib="Compte d'attente")
                self.ops.append({"txid": transaction.get("id"), "state": "verif", "lines": [line], "entries": [], "pdfs": [],
                                 "gf": False, "skipped": True, "why": "Opération de 0 € : non exportée dans le FEC."})
                overlays.append(self.ops[-1])
                continue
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
                cp["keys"] = list(line.get("keys") or ([("inv", line["ref"])] if line.get("ref") else []))
                cp["new"] = bool(line.get("new")) or (imputation["state"] == "new" and bool(line["aux"]))
                counterparts.append(cp)
                bank["lines"].append(cp)
            self._prune(bank)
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
                if cp.get("keys"):
                    sale_refs.append(cp)
            self.ops.append(op)
            overlays.append(op)
        self._sales_entries()
        self._letter_sales(sale_refs)
        for op, transaction, piece in zip(self.ops, ordered, pieces):
            records = self.attachments.get(transaction.get("id")) or []
            if records and op["entries"]:                                    # un seul PDF par pièce : plusieurs justificatifs y sont fusionnés
                name = self._ref(piece) + ".pdf"
                op["pdfs"].append(name)
                self.pieces_pdf[name] = list(records)
        for entry in self.entries:
            name = self._ref(entry["piece"], entry) + ".pdf"
            entry["pdf"] = entry.get("pdf") or (name if name in self.pieces_pdf else "")
        return overlays

    @staticmethod
    def _entry_line(compte, complib, side, cents, aux="", auxlib=""):
        return {"compte": compte, "complib": complib or "", "aux": aux, "auxlib": auxlib,
                "debit": cents if side == "debit" else 0, "credit": cents if side == "credit" else 0, "let": "", "new": False}

    @staticmethod
    def _prune(entry):
        """Retire d'une écriture les lignes sans débit ni crédit (jamais de ligne nulle dans le FEC)."""
        entry["lines"] = [l for l in entry["lines"] if l["debit"] or l["credit"]]
        return entry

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
        self._prune(entry)
        self._check_balanced(entry)
        letter = self._next_letter()
        supplier["let"] = letter
        lines[0]["let"] = letter
        return entry, doubt

    def _sales_entries(self):
        """Journal VT : factures émises dans Qonto (ADN-Dev) ; ventes GuestFlow (SOLIO) dans le journal donné par
        GuestFlow (VT, ou journal Mollie) ; les écritures MOLV ne sont jamais écrites."""
        for invoice in self.invoices:
            issue = _fec_iso(invoice.get("issue_date"))
            if issue is None or (issue.year, issue.month) != (self.year, self.month):
                continue
            if invoice.get("status") in ("canceled", "cancelled", "draft"):
                continue
            ttc = invoice.get("_ttc")
            if not ttc:                                    # sans montant ou à 0 € : aucune écriture de vente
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
                     "pdf_bytes": invoice.get("pdf"), "pdf": "", "keys": {("inv", str(invoice.get("number") or ""))}}
            self._prune(entry)
            self._check_balanced(entry)
            self.entries.append(entry)
        for sale in self.sales:
            journal = sale.get("journal")
            if not isinstance(journal, str) or not re.fullmatch(r"[A-Za-z0-9]{2,4}", journal):
                self.problems.append(f"vente GuestFlow {sale.get('piece')} ignorée : journal absent ou invalide")
                continue                                   # jamais de VT par défaut
            if str(sale.get("piece") or "").startswith(MOLV_PREFIX):
                continue                                   # versement reçu : sa ligne banque est déjà dans le journal Qonto
            lines = []
            for l in sale.get("lines") or []:
                if not int(l.get("debitCents") or l.get("creditCents") or 0):
                    continue                               # ligne de vente à 0 : jamais écrite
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
            if not lines:
                continue                                   # vente sans aucune ligne non nulle : rien à écrire
            suffix = SUFFIX_NEW if any(l["new"] for l in lines) else ""
            entry = {"journal": journal, "date": _fec_iso(sale.get("date")) or datetime.date(self.year, self.month, 1),
                     "piece": str(sale.get("piece") or ""), "lib": upper_name(sale.get("label") or sale.get("piece")) + suffix,
                     "lines": lines, "txid": None, "op": None, "invoice": sale.get("invoiceNumber"),
                     "paymentIds": list(sale.get("paymentIds") or []), "keys": _sale_keys(sale),
                     "pdf_bytes": None, "pdf": ""}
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

    def _mollie_journal(self):
        """Vrai si GuestFlow exporte un journal Mollie ce mois-ci (écriture hors VT)."""
        return any(str(s.get("journal") or "VT") != "VT" for s in self.sales)

    def _match_molv(self, ordered):
        """Reconnaît le crédit Qonto de chaque versement Mollie (écriture MOLV-…) : montant exact de la ligne banque
        (débit), date de valeur à ±MATCH_DAYS jours, chaque transaction une seule fois. Sans crédit en face : avertissement."""
        self.molv = {}
        own = [s for s in self.sales if str(s.get("piece") or "").startswith(MOLV_PREFIX)]
        if self._mollie_journal() and not own and not self.neighbor_payouts:
            self.problems.append("journal Mollie sans aucun versement (MOLV) : l'option GuestFlow « Exporter les "
                                 "versements Mollie reçus » doit rester cochée")
        payouts = own + self.neighbor_payouts
        if not payouts:
            return
        txs = [(t, releve.signed_cents(t), _value_date(t)) for t in ordered]
        used = set()
        for sale in sorted(payouts, key=lambda s: str(s.get("date") or "")):
            lines = [l for l in sale.get("lines") or [] if int(l.get("debitCents") or 0) or int(l.get("creditCents") or 0)]
            debits = [l for l in lines if int(l.get("debitCents") or 0)]
            credits = [l for l in lines if int(l.get("creditCents") or 0)]
            bank = next((l for l in debits if str(l.get("account")).startswith("512")), debits[0] if debits else None)
            waiting = max(credits, key=lambda l: int(l.get("creditCents") or 0)) if credits else None
            when = _fec_iso(sale.get("date"))
            if bank is None or waiting is None or when is None:
                self.problems.append(f"versement Mollie {sale.get('piece')} : écriture sans ligne banque ou sans compte d'attente, ignorée")
                continue
            cents = int(bank.get("debitCents") or 0)
            best = None
            for t, amount, day in txs:
                if t.get("id") in used or amount != cents or day is None:
                    continue
                gap = abs((day - when).days)
                rank = (gap, "MOLLIE" not in norm(third_name(t)).upper())      # à écart égal, le tiers Mollie d'abord
                if gap <= MATCH_DAYS and (best is None or rank < best[0]):
                    best = (rank, t)
            account = str(waiting.get("account"))
            if best is None:
                if not any(sale is o for o in own):
                    continue                               # MOLV d'un mois voisin : son crédit est dans l'autre mois
                self.problems.append(f"versement Mollie {sale.get('piece')} du {when.strftime('%d/%m/%Y')} "
                                     f"({cents // 100},{cents % 100:02d} €) : aucun crédit Qonto de ce montant à "
                                     f"±{MATCH_DAYS} jours")
                continue
            used.add(best[1].get("id"))
            self.molv[best[1].get("id")] = {"account": account, "piece": str(sale.get("piece")),
                                            "complib": waiting.get("label") or self._account_label(account) or "Compte d'attente"}

    def _letter_sales(self, cps):
        """
        Lettrage des ventes (tous journaux) avec les encaissements du mois. Un crédit relié à une allocation GuestFlow
        porte des clés (paiement, réservation + grand livre, facture) ; elles désignent toutes les écritures qui les
        portent. Crédits et écritures reliés forment un groupe ; par client, une seule lettre si la somme des lignes 411
        des écritures égale la somme des contreparties 411, sinon rien n'est lettré. Une écriture Mollie « lien payé » et
        la vente qui partage son paiement forment aussi un groupe (leurs lignes 411 doivent s'annuler).
        """
        sales = [e for e in self.entries if e["txid"] is None and e.get("keys") is not None]
        index = {}
        for entry in sales:
            for key in entry["keys"]:
                index.setdefault(key, []).append(entry)
        parent = {}

        def find(x):
            parent.setdefault(x, x)
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        def union(a, b):
            parent[find(a)] = find(b)

        nodes = {}
        for cp in cps:
            nodes[("cp", id(cp))] = cp
            for key in cp.get("keys") or ():
                for entry in index.get(key, ()):
                    nodes[("en", id(entry))] = entry
                    union(("cp", id(cp)), ("en", id(entry)))
        by_payment = {}
        for entry in sales:
            for payment in entry.get("paymentIds") or ():
                by_payment.setdefault(payment, []).append(entry)
        for entries in by_payment.values():
            if len(entries) > 1 and len({e["journal"] for e in entries}) > 1:
                for entry in entries:
                    nodes[("en", id(entry))] = entry
                    union(("en", id(entries[0])), ("en", id(entry)))
        groups = {}
        for node, obj in nodes.items():
            groups.setdefault(find(node), []).append((node[0], obj))
        for members in groups.values():
            entries = [o for kind, o in members if kind == "en"]
            payments = [o for kind, o in members if kind == "cp"]
            for aux in sorted({l["aux"] for e in entries for l in e["lines"] if l["compte"].startswith("411") and l["aux"]}):
                mine = [l for e in entries for l in e["lines"] if l["compte"].startswith("411") and l["aux"] == aux]
                paid = [cp for cp in payments if cp["aux"] == aux]
                if len(mine) + len(paid) < 2:
                    continue
                if sum(l["debit"] - l["credit"] for l in mine) != sum(cp["credit"] - cp["debit"] for cp in paid):
                    continue
                letter = self._next_letter()
                for line in mine + paid:
                    line["let"] = letter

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

    def _ref(self, raw, entry=None):
        """PieceRef d'une pièce : lettres, chiffres et tirets, au plus la longueur du cabinet, et unique par pièce."""
        key = raw if raw else ("", id(entry))
        if key in self._refs:
            return self._refs[key]
        limit = self.dialect.piece_max
        base = sanitize_piece(raw, limit) or sanitize_piece(f"{(entry or {}).get('journal', 'PIECE')}-{self.year % 100:02d}"
                                                            f"{self.month:02d}-{len(self._refs) + 1}", limit) or "PIECE"
        ref, k = base, 2
        while self._ref_used.get(ref.upper(), key) != key:
            suffix = f"-{k}"
            ref = (base[:limit - len(suffix)] if limit else base) + suffix
            k += 1
        self._ref_used[ref.upper()] = key
        self._refs[key] = ref
        return ref

    def _assign_refs(self):
        for entry in self.entries:
            self._ref(entry["piece"], entry)

    def piece_ref(self, entry):
        return self._ref(entry["piece"], entry)

    def _pdfs(self):
        """{<PieceRef>.pdf: octets} : un seul PDF par pièce, ses justificatifs fusionnés dans l'ordre. Un justificatif
        illisible ou non convertible est écarté avec un avertissement (il reste dans le relevé HTML). Calculé une seule
        fois : le relevé et le zip lisent le même résultat (`prepare`)."""
        if self._pdf_error is not None:
            raise self._pdf_error
        if self._pdf_cache is None:
            try:
                self._pdf_cache = self._build_pdfs()
            except FecError as e:
                self._pdf_error = e
                raise
        return self._pdf_cache

    def prepare(self):
        """Fige les PieceRef et l'ensemble des PDF avant le rendu du relevé : il montre ce que le zip contiendra. Une erreur
        (fusion impossible) n'est pas levée ici : `write()` la lèvera."""
        try:
            pdfs = self._pdfs()
        except FecError:
            return {}
        for op in self.ops:
            op["pdfs"] = [name for name in op["pdfs"] if name in pdfs]
        return pdfs

    def _build_pdfs(self):
        self._assign_refs()
        out = {}
        for name, records in self.pieces_pdf.items():
            good = []
            for record in records:
                try:
                    pdf = to_pdf(self.read(record["path"]), record.get("name") or "")
                except FecError:
                    raise
                except Exception as e:                        # une pièce illisible ne bloque pas le FEC
                    pdf, why = None, f"{type(e).__name__}: {e}"
                else:
                    why = "format non pris en charge" if pdf is None else ""
                if pdf is not None:
                    why = pdf_problem(pdf)
                    if why:
                        pdf = None
                if pdf is None:
                    self.problems.append(f"justificatif « {record.get('name')} » non converti en PDF ({why}) : absent du zip FEC")
                else:
                    good.append(pdf)
            if len(good) > 1:
                try:
                    good = [merge_pdfs(good)]
                except FecError:
                    raise
                except Exception as e:
                    self.problems.append(f"justificatifs de {name} non fusionnés ({type(e).__name__}: {e}) : absents du zip FEC")
                    good = []
            if good:
                out[name] = good[0]
        for entry in self.entries:
            raw = entry.get("pdf_bytes")
            if raw:
                name = self.piece_ref(entry) + ".pdf"
                why = pdf_problem(raw)
                if why:
                    entry["pdf"] = ""
                    self.problems.append(f"PDF de la pièce {entry['piece']} illisible ({why}) : absent du zip FEC")
                else:
                    out[name] = raw
                    entry["pdf"] = name
        for entry in self.entries:                     # un justificatif écarté ne laisse pas de lien vers un PDF absent
            if entry.get("pdf") and entry["pdf"] not in out:
                entry["pdf"] = ""
        return out

    def rows(self):
        """Lignes du FEC (dans l'ordre normatif des colonnes), triées par date, journal (VT, Mollie, AC, BQ), pièce.
        EcritureNum continu dans chaque journal, valeurs écrites dans la forme du cabinet."""
        self._assign_refs()
        d = self.dialect
        ordered = sorted(self.entries, key=lambda e: (e["date"], JOURNAL_RANK[e["journal"]], e["piece"]))
        rows = []
        letter_dates = {}
        for entry in ordered:
            for line in entry["lines"]:
                if line.get("let"):
                    letter_dates[line["let"]] = max(letter_dates.get(line["let"], entry["date"]), entry["date"])
        numbers = {}
        for entry in ordered:
            self._check_balanced(entry)
            numbers[entry["journal"]] = number = numbers.get(entry["journal"], 0) + 1
            date = d.date(entry["date"])
            piece = self.piece_ref(entry)
            for line in sorted(entry["lines"], key=lambda l: l["credit"] > 0):
                letter = line.get("let") or ""
                compte = d.fit_account(line["compte"], bool(line["aux"]))
                label = line["complib"] or _tiers_lib(line["compte"]) or self._account_label(line["compte"]) \
                    or f"Compte {line['compte']}"
                rows.append([entry["journal"], JOURNALS[entry["journal"]], str(number), date, compte, label,
                             line["aux"], line["auxlib"], piece, date, entry["lib"], d.amount(line["debit"]),
                             d.amount(line["credit"]), letter, d.date(letter_dates[letter]) if letter else "", date, "", ""])
        return rows

    def fec_bytes(self):
        d = self.dialect
        position = {name: i for i, name in enumerate(FEC_COLUMNS)}
        columns = [position.get(NORMATIVE.get(name.lower())) for name in d.header]
        table = [list(d.header)] + [[row[c] if c is not None else "" for c in columns] for row in self.rows()]
        text = d.newline.join(d.sep.join(_clean(c, d.encoding, d.sep) for c in row) for row in table)
        text += d.newline if d.final_newline else ""
        try:
            return text.encode(d.encoding)
        except UnicodeEncodeError as e:
            raise FecError(f"FEC non transcriptible en {d.encoding} : {e.reason}")

    def check(self, data=None):
        """Contrôle de conformité du FEC du mois (A47 A-1) : lève FecError, avec la ligne fautive, au moindre écart."""
        data = data if data is not None else self.fec_bytes()
        anomalies = validate_fec(data, self.dialect, self.year, self.month, self.knowledge.ledger.aux)
        if anomalies:
            shown = " ; ".join(f"ligne {n} : {m}" if n else m for n, m in anomalies[:5])
            more = f" (+ {len(anomalies) - 5} autre(s))" if len(anomalies) > 5 else ""
            raise FecError(f"contrôle de conformité du FEC, {len(anomalies)} anomalie(s) : {shown}{more}")
        return data

    def stem(self, siren):
        siren = re.sub(r"\D", "", str(siren or ""))
        if len(siren) != 9:
            raise FecError("SIREN absent ou invalide dans la configuration (9 chiffres attendus)")
        last = (datetime.date(self.year, self.month, 28) + datetime.timedelta(days=4)).replace(day=1) - datetime.timedelta(days=1)
        return f"{siren}FEC{last.strftime('%Y%m%d')}"

    def write(self, directory, siren, today=None):
        """Écrit `<SIREN>FEC<AAAAMMJJ>.zip` dans `directory`, après le contrôle de conformité : une anomalie lève
        FecError et rien n'est écrit. Le zip est écrit sous un nom temporaire puis renommé. Renvoie le chemin."""
        stem = self.stem(siren)
        data = self.check()
        pdfs = self._pdfs()
        refs = {self.piece_ref(e) for e in self.entries}
        stray = sorted(name for name in pdfs if name[:-4] not in refs)
        if stray:
            raise FecError(f"PDF sans pièce dans le FEC : {', '.join(stray)}")
        path = os.path.join(directory, stem + ".zip")
        os.makedirs(directory, exist_ok=True)
        temporary = path + f".{os.getpid()}.part"
        try:
            with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED) as archive:
                archive.writestr(stem + ".txt", data)
                for name, content in pdfs.items():
                    archive.writestr(name, content)
            os.replace(temporary, path)
        finally:
            if os.path.exists(temporary):
                os.remove(temporary)
        return path


LATIN1_FALLBACK = {"œ": "oe", "Œ": "OE", "’": "'", "‘": "'", "“": '"', "”": '"', "–": "-", "—": "-", "…": "...", "€": "EUR",
                   " ": " ", " ": " "}


def _clean(cell, encoding="latin-1", separator="\t"):
    """Une cellule du FEC : jamais de séparateur ni de saut de ligne, et uniquement des caractères de l'encodage."""
    text = re.sub(r"[\t\r\n]+", " ", str(cell)).replace(separator, " ")
    out = []
    for char in text:
        try:
            char.encode(encoding)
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


# --- Contrôle de conformité (article A47 A-1 du LPF, règles de Test Compta Démat) ---------------------------------------

REQUIRED = ("JournalCode", "JournalLib", "EcritureNum", "EcritureDate", "CompteNum", "CompteLib", "PieceRef", "PieceDate",
            "EcritureLib", "ValidDate")
PIECE_PATTERN = re.compile(r"^[A-Za-z0-9-]+$")
AUX_PATTERN = re.compile(r"^[A-Za-z0-9]+$")          # alphabet des codes créés par l'outil


def validate_fec(data, dialect, year=None, month=None, known_aux=()):
    """Anomalies d'un FEC (octets), au format du dialecte : liste de (n° de ligne, message), vide si conforme.
    `known_aux` : codes déjà présents dans les FEC du cabinet, acceptés tels quels (même hors de l'alphabet de l'outil)."""
    problems = []
    known_aux = set(known_aux)

    def bad(line_no, message, rec=None):
        where = f" [{rec.get('JournalCode', '')} {rec.get('PieceRef', '')} « {rec.get('EcritureLib', '')[:30]} »]" if rec else ""
        problems.append((line_no, message + where))

    try:
        text = data.decode(dialect.encoding)
    except UnicodeDecodeError as e:
        return [(0, f"fichier non transcriptible en {dialect.encoding} (octet {e.start})")]
    newline = dialect.newline
    if dialect.final_newline:
        if not text.endswith(newline):
            bad(0, "le fichier doit finir par un saut de ligne")
        else:
            text = text[:-len(newline)]
    lines = text.split(newline)
    for number, line in enumerate(lines, start=1):
        if "\r" in line or "\n" in line:
            bad(number, "fin de ligne parasite")
        if not line.strip():
            bad(number, "ligne vide")
    if problems:
        return problems
    names = lines[0].split(dialect.sep)
    canonical = [NORMATIVE.get(n.lower()) for n in names]
    if len(names) != 18 or sorted(c or "" for c in canonical) != sorted(FEC_COLUMNS):
        bad(1, f"l'en-tête doit porter les 18 colonnes du FEC ({len(names)} lues)")
        return problems
    if names != dialect.header:
        bad(1, "en-tête différent de celui des FEC du cabinet")
    amount_pattern = dialect.amount_pattern()
    entries, sequence, current = {}, {}, {}
    for number, line in enumerate(lines[1:], start=2):
        cells = line.split(dialect.sep)
        if len(cells) != 18:
            bad(number, f"{len(cells)} colonnes au lieu de 18")
            continue
        rec = dict(zip(canonical, cells))
        for name in REQUIRED:
            if not rec[name].strip():
                bad(number, f"{name} vide", rec)
        dates = {}
        for name in ("EcritureDate", "PieceDate", "ValidDate", "DateLet"):
            if rec[name]:
                dates[name] = dialect.parse_date(rec[name])
                if dates[name] is None:
                    bad(number, f"{name} « {rec[name]} » n'est pas une date valide ({dialect.date_format})", rec)
        written = dates.get("EcritureDate")
        if written and year and month and (written.year, written.month) != (year, month):
            bad(number, f"EcritureDate {rec['EcritureDate']} hors du mois {year:04d}-{month:02d}", rec)
        if rec["CompteNum"] and not rec["CompteNum"].isdigit():
            bad(number, f"CompteNum « {rec['CompteNum']} » non numérique", rec)
        if bool(rec["CompAuxNum"]) != bool(rec["CompAuxLib"]):
            bad(number, "CompAuxNum et CompAuxLib vont ensemble", rec)
        aux = rec["CompAuxNum"]
        if aux and aux in known_aux:
            if re.search(r"[\t\r\n]", aux) or dialect.sep in aux:
                bad(number, f"CompAuxNum « {aux} » : séparateur ou saut de ligne interdit", rec)
        elif aux and (not AUX_PATTERN.match(aux) or len(aux) > dialect.aux_max):
            bad(number, f"CompAuxNum « {aux} » : lettres et chiffres, {dialect.aux_max} caractères au plus", rec)
        if bool(rec["EcritureLet"]) != bool(rec["DateLet"]):
            bad(number, "EcritureLet et DateLet vont ensemble", rec)
        if rec["Montantdevise"] or rec["Idevise"]:
            bad(number, "Montantdevise et Idevise doivent être vides", rec)
        if rec["PieceRef"] and (not PIECE_PATTERN.match(rec["PieceRef"]) or (dialect.piece_max and len(rec["PieceRef"]) > dialect.piece_max)):
            bad(number, f"PieceRef « {rec['PieceRef']} » : lettres, chiffres et tirets"
                        + (f", {dialect.piece_max} caractères au plus" if dialect.piece_max else ""), rec)
        cents = []
        for name in ("Debit", "Credit"):
            cell = rec[name]
            if cell == dialect.zero:
                cents.append(0)
            elif amount_pattern.match(cell):
                cents.append(int(cell.replace(dialect.decimal, "")))
            else:
                cents.append(None)
                bad(number, f"{name} « {cell} » : montant positif à deux décimales ({dialect.decimal}) attendu", rec)
        if None not in cents and bool(cents[0]) == bool(cents[1]):
            bad(number, "une ligne porte un débit ou un crédit, jamais les deux ni aucun", rec)
        journal, num = rec["JournalCode"], rec["EcritureNum"]
        if not num.isdigit():
            bad(number, f"EcritureNum « {num} » non numérique", rec)
            continue
        if current.get(journal) != num:
            expected = sequence.get(journal, 0) + 1
            if int(num) != expected:
                bad(number, f"EcritureNum {num} : {expected} attendu (numéros continus dans le journal {journal})", rec)
            sequence[journal] = int(num)
            current[journal] = num
        entry = entries.setdefault((journal, num), {"line": number, "debit": 0, "credit": 0, "date": rec["EcritureDate"], "rec": rec})
        if entry["date"] != rec["EcritureDate"]:
            bad(number, "les lignes d'une écriture portent la même EcritureDate", rec)
        entry["debit"] += cents[0] or 0
        entry["credit"] += cents[1] or 0
    for (journal, num), entry in entries.items():
        if entry["debit"] != entry["credit"]:
            bad(entry["line"], f"écriture {journal} n° {num} déséquilibrée (débit {entry['debit'] / 100:.2f}, "
                               f"crédit {entry['credit'] / 100:.2f})", entry["rec"])
    return sorted(problems, key=lambda p: p[0])


# --- PDF : lecture et fusion (pypdf) ------------------------------------------------------------------------------------------

def _pypdf():
    try:
        import pypdf
    except ImportError:
        raise FecError("pypdf n'est pas installé : pip install pypdf (nécessaire pour contrôler et fusionner les PDF)")
    return pypdf


def pdf_problem(data):
    """Raison pour laquelle un PDF ne s'ouvre pas, ou « » s'il se lit et a au moins une page."""
    pypdf = _pypdf()
    try:
        reader = pypdf.PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            return "PDF protégé par un mot de passe"
        if len(reader.pages) < 1:
            return "PDF sans page"
    except Exception as e:
        return f"{type(e).__name__}: {str(e)[:80]}"
    return ""


def merge_pdfs(documents):
    """Un seul PDF avec les pages de chaque document, dans l'ordre."""
    pypdf = _pypdf()
    writer = pypdf.PdfWriter()
    for document in documents:
        for page in pypdf.PdfReader(io.BytesIO(document)).pages:
            writer.add_page(page)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def _fec_iso(text):
    try:
        return datetime.date.fromisoformat(str(text)[:10])
    except ValueError:
        return None


def _allocation_keys(allocation, every=False):
    """Clés qui relient un encaissement (allocation de /receipts) aux écritures de vente : le paiement, sinon la
    réservation et son grand livre (`reservationId` + `ledgerKey`, jamais le numéro affiché), sinon la facture."""
    keys = []
    payment = allocation.get("paymentId")
    if payment:
        keys.append(("pay", payment))
    reservation = allocation.get("reservationId")
    if reservation is not None and not isinstance(reservation, bool) and allocation.get("ledgerKey"):
        if not keys or every:
            keys.append(("res", reservation, allocation["ledgerKey"]))
    number = (allocation.get("invoice") or {}).get("number")
    if number and (not keys or every):
        keys.append(("inv", number))
    return keys if every else keys[:1]


def _sale_keys(sale):
    """Clés portées par une écriture de vente : ses paiements, sa réservation + grand livre, sa facture."""
    keys = {("pay", p) for p in sale.get("paymentIds") or ()}
    reservation = sale.get("reservationId")
    if reservation is not None and not isinstance(reservation, bool) and sale.get("ledgerKey"):
        keys.add(("res", reservation, sale["ledgerKey"]))
    if sale.get("invoiceNumber"):
        keys.add(("inv", sale["invoiceNumber"]))
    if sale.get("piece"):
        keys.add(("inv", sale["piece"]))
    return keys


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
