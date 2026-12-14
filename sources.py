"""
Socle commun des sources de justificatifs (spec 002, B1).

Une source (Amazon, Free, Bouygues) repère ses transactions sans justificatif,
retrouve la facture et la joint par l'API Qonto. Ce qui ne peut pas être
justifié automatiquement part dans UNE carte de décision par société, toutes
sources confondues (A3 de la spec 001).

Une étape (`Step`) fournit :
  - `select(transactions)` → (dans la période, hors période) ;
  - `find(transaction, refresh)` → dict `kind` = ok | partial | none | noref | unknown,
    avec `file` (PDF à joindre) quand il y en a un ;
  - `decision_item(transaction, found)` → élément de la carte de décision ;
  - `link(transaction, found)` → lien ou libellé rappelé dans les avertissements.

Le reste (jointure, décisions, réessais, avertissements, ligne de récapitulatif)
est commun et produit les mêmes messages pour toutes les sources.
"""

import json
import os
import subprocess
from datetime import datetime, timezone

import requests

import decision

try:
    from zoneinfo import ZoneInfo
    PARIS = ZoneInfo("Europe/Paris")
except Exception:  # pragma: no cover - base de fuseaux absente
    PARIS = None

MONTHS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet",
          "août", "septembre", "octobre", "novembre", "décembre"]


# --- Outils ------------------------------------------------------------------

def normalize(text):
    """Espaces ramenés à un seul : Qonto écrit « AMAZON PAYMENTS EUROPE S  C  A »."""
    return " ".join((text or "").split())


def issuer(transaction):
    """Libellé et contrepartie normalisés, en majuscules."""
    return (normalize(transaction.get("label")) + " "
            + normalize(transaction.get("clean_counterparty_name"))).upper()


def transaction_month(transaction):
    """(année, mois) de la transaction, comme le zip et le relevé HTML (spec 011) : date de règlement d'abord,
    en heure de Paris. Une opération du 30/11 à 23:30 UTC est en décembre à Paris."""
    date = transaction.get("settled_at") or transaction.get("emitted_at") or ""
    try:
        moment = datetime.fromisoformat(date.replace("Z", "+00:00"))
    except ValueError:
        return int(date[:4]), int(date[5:7])
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    if PARIS is not None:
        moment = moment.astimezone(PARIS)
    return moment.year, moment.month


def transaction_date(transaction):
    return (transaction.get("settled_at") or transaction.get("emitted_at") or "")[:10]


def split_by_period(transactions, year, month, belongs):
    """Transactions de la source sans justificatif : (dans la période, hors période)."""
    inside, outside = [], []
    for transaction in transactions:
        if transaction.get("attachment_ids") or not belongs(transaction):
            continue
        if not transaction.get("amount"):
            continue
        if transaction_month(transaction) == (year, month):
            inside.append(transaction)
        else:
            outside.append(transaction)
    return inside, outside


def month_label(year, month):
    return f"{MONTHS[month - 1]} {year}"


def euros(amount):
    return f"{abs(float(amount)):.2f}".replace(".", ",") + " €"


def amount_fr(text):
    """« 1 371,00 » → 1371.0"""
    return float(text.replace(" ", "").replace(" ", "").replace("\xa0", "").replace(".", "").replace(",", "."))


def same_amount(a, b):
    return a is not None and b is not None and abs(abs(float(a)) - abs(float(b))) < 0.005


def day(transaction):
    date = transaction_date(transaction)
    return f"{date[8:10]}/{date[5:7]}/{date[:4]}"


# --- Lecture des PDF (PDFKit, intégré à macOS) -----------------------------

_PDF_SCRIPT = 'ObjC.import("PDFKit"); function run(a){ var d = $.PDFDocument.alloc.initWithURL($.NSURL.fileURLWithPath(a[0])); return d ? d.string.js : ""; }'


def pdf_text(path):
    result = subprocess.run(["osascript", "-l", "JavaScript", "-e", _PDF_SCRIPT, path],
                            capture_output=True, text=True, timeout=60)
    return result.stdout


# --- Qonto ------------------------------------------------------------------

def fetch_transactions(base_url, headers, since, until=None, iban=None):
    """Toutes les transactions depuis `since` (ISO), toutes pages. Tous comptes, ou seulement celui de
    `iban` (spec 010 : le relevé bancaire et GuestFlow ne portent que ce compte). `until` borne la fin."""
    organization = requests.get(base_url + "organization", headers=headers, timeout=30)
    organization.raise_for_status()
    accounts = organization.json()["organization"]["bank_accounts"]
    if iban is not None:
        wanted = normalize_iban(iban)
        accounts = [a for a in accounts if normalize_iban(a.get("iban")) == wanted]
        if not accounts:
            raise LookupError("aucun compte Qonto ne porte l'IBAN configuré")
    transactions = []
    for account in accounts:
        page = 1
        while page:
            params = {"bank_account_id": account["id"], "emitted_at_from": since,
                      "status[]": ["completed"], "per_page": 100, "current_page": page}
            if until:
                params["emitted_at_to"] = until
            response = requests.get(base_url + "transactions", headers=headers, timeout=60, params=params)
            response.raise_for_status()
            data = response.json()
            transactions += data["transactions"]
            page = data["meta"].get("next_page")
    return transactions


def normalize_iban(iban):
    return "".join(str(iban or "").split()).upper()


def attachment_names(base_url, headers, transaction):
    """Noms des justificatifs déjà joints à une transaction."""
    names = []
    for attachment_id in transaction.get("attachment_ids") or []:
        response = requests.get(base_url + "attachments/" + attachment_id, headers=headers, timeout=30)
        response.raise_for_status()
        names.append(response.json()["attachment"].get("file_name") or "")
    return names


class StopRequested(Exception):
    """« Arrêter ici » (spec 003, C1) : tout le traitement s'arrête, après les jointures demandées."""

    def __init__(self, society, missing, files_joined=0):
        self.society = society
        self.missing = list(missing)            # ["Bouygues 17,99 € du 09/11", ...]
        self.files_joined = files_joined        # fichiers déposés joints sur Qonto avant l'arrêt
        self.report = None                      # rapport de la société, complété par processSociety
        super().__init__(self.message())

    def message(self):
        text = "Arrêté à ta demande"
        if self.missing:
            text += " — il manque : " + ", ".join(self.missing)
        return text


def missing_label(step, transaction):
    return f"{step.source} {euros(transaction['amount'])} du {day(transaction)[:5]}"


# --- Étape d'une source ------------------------------------------------------

class Step:
    """Étape « Justificatifs <source> » d'une société."""

    source = ""
    partial_title = "Justificatif {source} partiel joint"

    def __init__(self, society, year, month, attach, report, ask=decision.ask, transactions=None):
        self.society = getattr(society, "value", society)
        self.year, self.month = year, month
        self.attach = attach            # attach(transaction, chemin, nom) -> bool
        self.report = report
        self.ask = ask
        self.transactions = transactions or []
        self.left_ids = set()           # restées sans justificatif : signalées ici
        self.left_items = {}            # {id: élément de décision} de ces transactions (spec 009, F4)
        self.asking = {}                # {id: élément} de la décision en cours : laissés si le script est arrêté
        self.joined = 0
        self.uploaded = {}              # {id de transaction: [fichiers déposés joints]} (spec 003)
        self.files_joined = 0
        self.partial = 0
        self.already = 0                # du mois, déjà justifiées sur Qonto avant cette exécution
        self.outside = []
        self.inside = []

    # À fournir par la source.
    def select(self, transactions):
        raise NotImplementedError

    def find(self, transaction, refresh=False):
        raise NotImplementedError

    def decision_item(self, transaction, found):
        raise NotImplementedError

    def link(self, transaction, found):
        raise NotImplementedError

    def belongs(self, transaction):
        raise NotImplementedError

    # Points d'extension facultatifs.
    def has_activity(self):
        """Faut-il publier une ligne de récapitulatif ? (Amazon : toujours.)"""
        return True

    def extra_summary(self):
        """Fin du texte de récapitulatif (les télécoms détaillent leur contrôle à la place)."""
        return f" · {self.already} déjà justifiée(s)" if self.already else ""

    def check_existing(self):
        """Contrôle des justificatifs déjà joints (spec 002, F4)."""

    # Déroulé commun.
    @property
    def period(self):
        return month_label(self.year, self.month)

    def prepare(self):
        """Joint ce qui est sûr ; renvoie [(transaction, found)] à décider."""
        self.inside, self.outside = self.select(self.transactions)
        self.already = sum(1 for t in self.transactions if t.get("attachment_ids") and t.get("amount")
                           and transaction_month(t) == (self.year, self.month) and self.belongs(t))
        print(f"{self.source} : {len(self.inside)} transaction(s) de {self.period} sans justificatif")
        pending = []
        for transaction in self.inside:
            found = self.find(transaction)
            if found["kind"] == "ok" and self._attach(transaction, found):
                self.joined += 1
            else:
                pending.append((transaction, found))
        return pending

    def resolve(self, transaction, found, choice, files=(), may_retry=True):
        """
        Applique la réponse de l'utilisateur : facture trouvée (si choisie) puis
        chaque fichier déposé. Renvoie True s'il faut réessayer ; sinon une
        transaction restée sans justificatif est signalée en orange.
        """
        justified = False
        if choice == decision.ATTACH and found.get("file") and self._attach(transaction, found):
            self.joined += 1
            self.partial += 1
            justified = True
            self.report.warning(self.partial_title.format(source=self.source),
                                f"{euros(transaction['amount'])} le {day(transaction)} — {self.link(transaction, found)}")
        for path in files:
            if self.attach(transaction, path, os.path.basename(path)):
                self.joined += 1
                self.files_joined += 1
                self.uploaded.setdefault(transaction["id"], []).append(path)
                justified = True
        if choice == decision.RETRY and may_retry and not justified:
            return True                 # un fichier joint vaut justificatif : pas de nouvelle recherche
        if not justified:
            self.left_ids.add(transaction["id"])
            self.report.warning(f"Transaction {self.source} sans justificatif",
                                f"{euros(transaction['amount'])} le {day(transaction)} — {self.link(transaction, found)}")
        return False

    def retry(self, transaction):
        found = self.find(transaction, refresh=True)
        if found["kind"] == "ok" and self._attach(transaction, found):
            self.joined += 1
            return None
        return found

    def pending_summary(self, pending_count):
        decision.summary(self.society, f"{self.joined} jointe(s) · {pending_count} décision(s) en attente",
                         source=self.source, joined=self.joined, partial=self.partial,
                         left=len(self.left_ids), pending=pending_count, already=self.already)

    def finish(self):
        self.check_existing()
        text = f"{self.joined} jointe(s)"
        if self.partial:
            text += f" dont {self.partial} partielle(s)"
        text += f" · {len(self.left_ids)} sans justificatif"
        text += self.extra_summary()
        if self.has_activity():
            decision.summary(self.society, text, source=self.source, joined=self.joined,
                             partial=self.partial, left=len(self.left_ids), pending=0, already=self.already)
        print(f"{self.source} : {text}")
        return self.joined

    def run(self):
        """L'étape seule (une carte de décision pour elle)."""
        run_steps(self.society, self.period, [self], self.ask)
        return self.joined

    def _attach(self, transaction, found):
        name = os.path.basename(found["file"])
        return bool(self.attach(transaction, found["file"], name))


def read_answer(response):
    """
    Réponse de `ask` → (action, {id: (choix, fichiers)}). Accepte aussi l'ancien
    format {id: choix} (sans fichiers, on continue).
    """
    if isinstance(response, dict) and isinstance(response.get("items"), dict) and "action" in response:
        action = decision.STOP if response["action"] == decision.STOP else decision.CONTINUE
        entries = response["items"]
    else:
        action = decision.CONTINUE
        entries = {key: {"choice": value} for key, value in (response or {}).items()}
    result = {}
    for key, entry in entries.items():
        entry = entry if isinstance(entry, dict) else {"choice": entry}
        choice = entry.get("choice")
        result[key] = (choice if choice in (decision.ATTACH, decision.RETRY) else None,
                       list(entry.get("files") or []))
    return action, result


def run_steps(society, period, steps, ask=decision.ask):
    """
    Déroule plusieurs étapes pour une société : jointures automatiques, puis
    UNE carte de décision pour toutes les sources, répétée tant qu'on « Réessaie ».
    « Arrêter ici » joint ce qui a été déposé puis lève StopRequested.
    """
    pending = []                                    # [(step, transaction, found)]
    for step in steps:
        pending += [(step, t, f) for t, f in step.prepare()]

    while pending:
        for step in steps:
            count = sum(1 for s, _, _ in pending if s is step)
            if count:
                step.pending_summary(count)
        items = []
        for step, transaction, found in pending:
            item = step.decision_item(transaction, found)
            item.setdefault("source", step.source)
            items.append(item)
        item_of = {id(entry): item for entry, item in zip(pending, items)}
        for (step, transaction, _found), item in zip(pending, items):
            step.asking[transaction["id"]] = item
        action, answers = read_answer(ask(society, period, items))
        stopping = action == decision.STOP
        retry = []
        missing = []
        for entry in pending:
            step, transaction, found = entry
            choice, files = answers.get(transaction["id"], (None, []))
            if step.resolve(transaction, found, choice, files, may_retry=not stopping):
                retry.append((step, transaction))
            elif transaction["id"] in step.left_ids:
                missing.append(missing_label(step, transaction))
                step.left_items[transaction["id"]] = item_of[id(entry)]
        for step in steps:
            step.asking.clear()
        if stopping:
            for step in steps:          # récap par source, même à l'arrêt
                step.finish()
            raise StopRequested(getattr(society, "value", society), missing,
                                sum(step.files_joined for step in steps))
        pending = []
        for step, transaction in retry:
            found = step.retry(transaction)
            if found is not None:
                pending.append((step, transaction, found))

    for step in steps:
        step.finish()
    return steps
