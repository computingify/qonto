"""
Onglet « FEC du cabinet » (spec 011, F2) : dépôt des FEC que la comptable envoie chaque trimestre.

Les fichiers (.txt ou .zip) sont reconnus à leur nom (`<SIREN>FEC<AAAAMMJJ>`), contrôlés, puis rangés sous un nom canonique
dans `fec/<société>/` (dossier ignoré par git, jamais mis dans le zip). L'historique des dépôts et les dates de réception
sont dans `fec/imports.json`. Aucun fichier n'est jamais laissé à moitié écrit : tout passe par un fichier temporaire
renommé ensuite.

Ce module est pur : les SIREN et le dossier arrivent en paramètres (`sirens`, `base`).
"""

import datetime
import hashlib
import io
import json
import os
import re
import tempfile
import zipfile

import fec

IMPORTS_FILE = "imports.json"
SOCIETIES = ("adn-dev", "adn-group", "solio")
LABELS = {"adn-dev": "ADN-Dev", "adn-group": "ADN-Group", "solio": "SOLIO"}
MAX_FILE = 40 * 1024 * 1024          # un FEC annuel pèse quelques Mo
MAX_ZIP_MEMBERS = 30
MAX_BATCH = 200 * 1024 * 1024        # octets décompressés lus pour un même zip
HISTORY_KEEP = 200
STALE_MONTHS = 3
NAME_PATTERN = re.compile(r"^(\d{9})FEC(\d{8})(?!\d)", re.IGNORECASE)
CLOSING_PATTERN = re.compile(r"FEC(\d{8})(?!\d)", re.IGNORECASE)
EXTENSIONS = (".txt", ".csv")


class ImportRefused(Exception):
    """Le fichier est refusé : la raison s'affiche en rouge, rien n'est rangé."""


# --- Fichiers et registre ---------------------------------------------------------------------------------------------

def base_dir(base=None):
    return base or fec.FEC_DIR


def society_dir(society, base=None):
    if society not in SOCIETIES:
        raise ValueError("société inconnue")
    return os.path.join(base_dir(base), society)


def canonical_name(siren, closing):
    return f"{siren}FEC{closing}.txt"


def safe_name(name):
    """Nom d'origine sans chemin ni caractère de contrôle (jamais utilisé pour écrire : seulement pour l'afficher)."""
    base = re.split(r"[\\/]", str(name or ""))[-1]
    return "".join(c for c in base if c.isprintable()).strip()[:200] or "fichier"


def _register_path(base=None):
    return os.path.join(base_dir(base), IMPORTS_FILE)


def read_register(base=None):
    try:
        with open(_register_path(base), encoding="utf-8") as handle:
            data = json.load(handle)
        data = data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        data = {}
    data.setdefault("files", {})
    data.setdefault("history", [])
    return data


def _atomic_write(path, data):
    """Écrit `data` (octets) sous un nom temporaire du même dossier, puis le renomme : jamais de fichier à moitié écrit."""
    folder = os.path.dirname(path)
    os.makedirs(folder, exist_ok=True)
    handle, temporary = tempfile.mkstemp(prefix=".tmp-", suffix=".part", dir=folder)
    try:
        with os.fdopen(handle, "wb") as out:
            out.write(data)
        os.replace(temporary, path)
    except BaseException:
        if os.path.exists(temporary):
            os.remove(temporary)
        raise


def write_register(register, base=None):
    register["history"] = register["history"][:HISTORY_KEEP]
    _atomic_write(_register_path(base), json.dumps(register, indent=1, sort_keys=True, ensure_ascii=False).encode("utf-8"))


def fmt_date(text):
    """« 2026-12-15 » -> « 15/12/2026 »."""
    try:
        return datetime.date.fromisoformat(str(text)[:10]).strftime("%d/%m/%Y")
    except ValueError:
        return str(text)


def fmt_closing(closing):
    return f"{closing[6:8]}/{closing[4:6]}/{closing[:4]}"


# --- Lecture d'un fichier déposé --------------------------------------------------------------------------------------

def parse_name(name):
    """(SIREN, date de clôture AAAAMMJJ) d'après `<SIREN>FEC<AAAAMMJJ>…`, ou (None, None)."""
    match = NAME_PATTERN.match(safe_name(name))
    if not match:
        return None, None
    siren, closing = match.groups()
    try:
        datetime.datetime.strptime(closing, "%Y%m%d")
    except ValueError:
        return siren, None
    return siren, closing


def analyse(data):
    """Contrôle d'un FEC (octets) : 18 colonnes nommées selon la norme, dates lisibles, écritures équilibrées.
    Renvoie {entries, third_parties, last_date} ou lève ImportRefused avec la raison."""
    if not data.strip():
        raise ImportRefused("fichier vide")
    try:
        rows = fec.parse_fec(data)
    except fec.FecError as e:
        raise ImportRefused(str(e)[:1].upper() + str(e)[1:])
    try:
        head = fec._decode(data).replace("\r\n", "\n").replace("\r", "\n").split("\n", 1)[0].lstrip("﻿")
    except Exception:
        raise ImportRefused("fichier illisible")
    sep = "\t" if "\t" in head else "|" if "|" in head else ";"
    names = [c.strip() for c in head.split(sep)]
    lowered = {n.lower() for n in names}
    missing = [c for c in fec.FEC_COLUMNS if c.lower() not in lowered]
    if len(names) != 18 or missing:
        found = f"{len(names)} colonne{'s' if len(names) > 1 else ''} au lieu de 18"
        raise ImportRefused(found + (" : manque " + ", ".join(missing[:4]) + ("…" if len(missing) > 4 else "") if missing else ""))
    if not rows:
        raise ImportRefused("aucune écriture dans le fichier")
    balance, third, last, order = {}, set(), None, []
    for number, row in enumerate(rows, start=2):
        date = fec._fec_date(row.get("EcritureDate", ""))
        if date is None:
            raise ImportRefused(f"ligne {number} : EcritureDate « {row.get('EcritureDate', '')} » illisible")
        for name in ("PieceDate", "ValidDate", "DateLet"):
            if row.get(name) and fec._fec_date(row[name]) is None:
                raise ImportRefused(f"ligne {number} : {name} « {row[name]} » illisible")
        try:
            cents = fec.cents_from_text(row.get("Debit")) - fec.cents_from_text(row.get("Credit"))
        except Exception:
            raise ImportRefused(f"ligne {number} : montant illisible")
        key = (row.get("JournalCode", ""), row.get("EcritureNum") or f"{row.get('PieceRef')}|{date}")
        if key not in balance:
            order.append((key, number))
        balance[key] = balance.get(key, 0) + cents
        if row.get("CompAuxNum"):
            third.add(row["CompAuxNum"])
        last = date if last is None or date > last else last
    unbalanced = [(k, n) for k, n in order if balance[k] != 0]
    if unbalanced:
        (journal, num), line = unbalanced[0]
        count = len(unbalanced)
        raise ImportRefused(f"{count} écriture{'s' if count > 1 else ''} déséquilibrée{'s' if count > 1 else ''} "
                            f"(ex. {journal} n° {num}, ligne {line})")
    return {"entries": len(order), "third_parties": len(third), "last_date": last}


def _members(name, data):
    """[(nom affiché, nom du fichier, octets | ImportRefused)] d'un fichier déposé : un .zip est ouvert, chaque FEC lu."""
    shown = safe_name(name)
    lower = shown.lower()
    if lower.endswith(".zip"):
        try:
            archive = zipfile.ZipFile(io.BytesIO(data))
        except zipfile.BadZipFile:
            return [(shown, shown, ImportRefused("archive .zip illisible"))]
        out, total = [], 0
        with archive:
            infos = [i for i in archive.infolist() if not i.is_dir()
                     and not i.filename.startswith("__MACOSX/") and not safe_name(i.filename).startswith(".")]
            wanted = [i for i in infos if safe_name(i.filename).lower().endswith(EXTENSIONS)]
            if not wanted:
                return [(shown, shown, ImportRefused("aucun FEC (.txt) dans l'archive"))]
            if len(wanted) > MAX_ZIP_MEMBERS:
                return [(shown, shown, ImportRefused(f"plus de {MAX_ZIP_MEMBERS} fichiers dans l'archive"))]
            for info in wanted:
                member = safe_name(info.filename)
                label = f"{shown} › {member}"
                total += info.file_size
                if info.file_size > MAX_FILE or total > MAX_BATCH:
                    out.append((label, member, ImportRefused("fichier trop volumineux")))
                    continue
                try:
                    with archive.open(info) as handle:
                        content = handle.read(MAX_FILE + 1)
                except Exception:
                    out.append((label, member, ImportRefused("fichier illisible dans l'archive")))
                    continue
                out.append((label, member, content if len(content) <= MAX_FILE else ImportRefused("fichier trop volumineux")))
        return out
    if not lower.endswith(EXTENSIONS):
        return [(shown, shown, ImportRefused("extension non prise en charge : .txt ou .zip attendu"))]
    if len(data) > MAX_FILE:
        return [(shown, shown, ImportRefused("fichier trop volumineux"))]
    return [(shown, shown, data)]


# --- État rangé -------------------------------------------------------------------------------------------------------

def _sha(data):
    return hashlib.sha256(data).hexdigest()


def name_closing(name):
    """Date de clôture AAAAMMJJ lue dans un nom (`…FEC<AAAAMMJJ>…`), ou None si absente ou impossible."""
    match = CLOSING_PATTERN.search(str(name or ""))
    if not match:
        return None
    try:
        datetime.datetime.strptime(match.group(1), "%Y%m%d")
    except ValueError:
        return None
    return match.group(1)


def exercise_closing(name, data):
    """Clôture d'un exercice, la même partout : celle du nom, sinon la date de la dernière écriture ; None si le fichier
    n'est pas un FEC lisible."""
    closing = name_closing(name)
    if closing:
        return closing
    last = last_entry(data)
    return last[0].strftime("%Y%m%d") if last else None


def last_entry(data):
    """(date de la dernière écriture, nombre d'écritures) d'un FEC (octets), ou None s'il est illisible."""
    try:
        info = analyse(data)
    except Exception:
        return None
    return info["last_date"], info["entries"]


def stored_files(society, base=None):
    """[{path, name, sha256, closing, data, mtime}] des FEC rangés pour la société ; `closing` est None pour un fichier
    qui n'est pas un FEC reconnu (il est alors ignoré par l'onglet)."""
    folder = society_dir(society, base)
    out = []
    if not os.path.isdir(folder):
        return out
    for name in sorted(os.listdir(folder)):
        path = os.path.join(folder, name)
        if name.startswith(".") or name == fec.EXPORTS_FILE or not os.path.isfile(path):
            continue
        with open(path, "rb") as handle:
            data = handle.read()
        out.append({"path": path, "name": name, "sha256": _sha(data), "closing": exercise_closing(name, data),
                    "data": data, "mtime": datetime.date.fromtimestamp(os.path.getmtime(path)).isoformat()})
    return out


def _received(file, register, society):
    entry = register["files"].get(society, {}).get(file["sha256"])
    return (entry or {}).get("received") or file["mtime"]


def _first_import(register, sha):
    """Date du premier import d'un contenu (toutes sociétés), ou None."""
    for files in register["files"].values():
        if sha in files and files[sha].get("first"):
            return files[sha]["first"]
    return None


def sirens_of(sirens=None):
    """{société: SIREN à 9 chiffres | ''} : `sirens` s'il est donné, sinon confidential.json."""
    if sirens is not None:
        return {s: re.sub(r"\D", "", str(sirens.get(s) or "")) for s in SOCIETIES}
    import extInfoAccess
    return {s: extInfoAccess.getSiren(s) for s in SOCIETIES}


# --- Import -----------------------------------------------------------------------------------------------------------

def import_files(items, today=None, sirens=None, base=None):
    """
    Importe des fichiers déposés. `items` : [(nom, octets)]. Renvoie {results, summary}. Chaque résultat :
    {name, status: imported | replaced | duplicate | refused, society, closing, entries, third_parties, detail}.
    """
    today = today or datetime.date.today()
    siren_of = sirens_of(sirens)
    by_siren = {v: k for k, v in siren_of.items() if len(v) == 9}
    register = read_register(base)
    results = []
    for name, data in items:
        for shown, member, content in _members(name, data):
            results.append(_import_one(shown, member, content, today, by_siren, register, base))
    summary = _summary(results)
    register["history"].insert(0, {
        "when": datetime.datetime.combine(today, datetime.datetime.now().time()).strftime("%Y-%m-%dT%H:%M"),
        "summary": summary, "detail": ", ".join(r["name"] for r in results), "kind": "import",
        "items": [{k: r.get(k) for k in ("name", "status", "society", "closing", "detail")} for r in results]})
    write_register(register, base)
    return {"results": results, "summary": summary}


def _summary(results):
    count = lambda *s: sum(1 for r in results if r["status"] in s)
    done, same, refused = count("imported", "replaced"), count("duplicate"), count("refused", "older")
    parts = []
    if done:
        parts.append(f"{done} FEC importé{'s' if done > 1 else ''}")
    if same:
        parts.append(f"{same} déjà importé{'s' if same > 1 else ''}")
    if refused:
        parts.append(f"{refused} refusé{'s' if refused > 1 else ''}")
    return " · ".join(parts) or "Rien à importer"


def _refuse(name, reason, society=None, closing=None):
    return {"name": name, "status": "refused", "society": society, "closing": closing, "detail": reason}


def _import_one(shown, member, content, today, by_siren, register, base):
    if isinstance(content, ImportRefused):
        return _refuse(shown, str(content))
    siren, closing = parse_name(member)
    if siren is None:
        return _refuse(shown, "nom sans SIREN : un FEC s'appelle <SIREN>FEC<AAAAMMJJ>.txt")
    society = by_siren.get(siren)
    if society is None:
        return _refuse(shown, f"SIREN {siren} inconnu : aucune société n'a ce SIREN dans confidential.json")
    if closing is None:
        return _refuse(shown, "date de clôture illisible dans le nom du fichier", society)
    try:
        info = analyse(content)
    except ImportRefused as e:
        return _refuse(shown, str(e), society, closing)
    sha = _sha(content)
    stored = stored_files(society, base)
    same = next((f for f in stored if f["sha256"] == sha), None)
    if same:
        canon = os.path.join(society_dir(society, base), canonical_name(siren, same["closing"]))
        if same["closing"] and same["path"] != canon and not os.path.exists(canon):   # nom hors norme : ramené au canonique
            os.replace(same["path"], canon)
        first = _first_import(register, sha) or _received(same, register, society)
        return {"name": shown, "status": "duplicate", "society": society, "closing": closing, **_counts(info),
                "first_import": first,
                "detail": f"déjà importé le {fmt_date(first)}, rien à faire"}
    target = os.path.join(society_dir(society, base), canonical_name(siren, closing))
    old = [f for f in stored if f["closing"] == closing or f["path"] == target]
    newest = max((last_entry(f["data"]) for f in old if last_entry(f["data"])), default=None, key=lambda v: (v[0], v[1]))
    if newest and (info["last_date"], info["entries"]) < newest:
        return _refuse(shown, f"version plus ancienne que celle déjà rangée (dernière écriture {newest[0].strftime('%d/%m/%Y')})",
                       society, closing) | {"status": "older"}
    was = _received(old[0], register, society) if old else None
    _atomic_write(target, content)
    for file in old:
        if file["path"] != target and os.path.exists(file["path"]):
            os.remove(file["path"])
    files = register["files"].setdefault(society, {})
    for file in old:
        files.pop(file["sha256"], None)
    today_text = today.isoformat()
    files[sha] = {"name": canonical_name(siren, closing), "closing": closing, "received": today_text, "first": today_text,
                  "entries": info["entries"], "third_parties": info["third_parties"]}
    if old:
        return {"name": shown, "status": "replaced", "society": society, "closing": closing, **_counts(info),
                "detail": f"remplace la version reçue le {fmt_date(was)}"}
    return {"name": shown, "status": "imported", "society": society, "closing": closing, **_counts(info), "detail": ""}


def _counts(info):
    return {"entries": info["entries"], "third_parties": info["third_parties"]}


# --- État affiché, retrait --------------------------------------------------------------------------------------------

def _months_before(today, months):
    month = today.year * 12 + today.month - 1 - months
    year, month = divmod(month, 12)
    day = min(today.day, [31, 29 if year % 4 == 0 and (year % 100 or year % 400 == 0) else 28, 31, 30, 31, 30, 31, 31, 30,
                          31, 30, 31][month])
    return datetime.date(year, month + 1, day)


def state(today=None, sirens=None, base=None):
    """{societies: [...], history: [...], reminder: bool} pour l'onglet."""
    today = today or datetime.date.today()
    siren_of = sirens_of(sirens)
    register = read_register(base)
    societies = []
    limit = _months_before(today, STALE_MONTHS)
    for society in SOCIETIES:
        siren = siren_of.get(society, "")
        exercises = []
        for file in stored_files(society, base):
            meta = register["files"].get(society, {}).get(file["sha256"]) or {}
            entries, third = meta.get("entries"), meta.get("third_parties")
            closing = file["closing"]
            if closing is None:
                continue                                   # pas un FEC (notes.pdf, Thumbs.db…) : jamais dans l'onglet
            if entries is None:
                try:
                    info = analyse(file["data"])
                    entries, third = info["entries"], info["third_parties"]
                except ImportRefused:
                    entries, third = 0, 0
            exercises.append({"closing": closing, "closing_label": fmt_closing(closing), "received": _received(file, register, society),
                              "entries": entries, "third_parties": third})
        exercises.sort(key=lambda e: e["closing"], reverse=True)
        last = max((e["received"] for e in exercises), default=None)
        stale = bool(exercises) and datetime.date.fromisoformat(last) < limit
        level = "missing_siren" if len(siren) != 9 else "none" if not exercises else "stale" if stale else "ok"
        societies.append({"id": society, "name": LABELS[society], "siren": siren if len(siren) == 9 else "", "status": level,
                          "config_key": f"qonto.{society}.siren", "exercises": [
                              {**e, "received_label": fmt_date(e["received"])} for e in exercises]})
    return {"societies": societies, "reminder": any(s["status"] == "stale" for s in societies),
            "history": [{"when": h.get("when", ""), "when_label": _when_label(h.get("when", "")), "summary": h.get("summary", ""),
                         "detail": h.get("detail", ""), "items": h.get("items", [])} for h in register["history"]]}


def _when_label(text):
    try:
        return datetime.datetime.fromisoformat(text).strftime("%d/%m/%Y à %H:%M")
    except ValueError:
        return text


def remove_exercise(society, closing, today=None, base=None):
    """Retire l'exercice clos le `closing` de `fec/<société>/`. Renvoie True s'il y avait un fichier à retirer."""
    if society not in SOCIETIES or not re.fullmatch(r"\d{8}", str(closing or "")):
        return False
    today = today or datetime.date.today()
    register = read_register(base)
    removed = False
    for file in stored_files(society, base):
        if file["closing"] == closing:
            os.remove(file["path"])
            register["files"].get(society, {}).pop(file["sha256"], None)
            removed = True
    if removed:
        register["history"].insert(0, {
            "when": datetime.datetime.combine(today, datetime.datetime.now().time()).strftime("%Y-%m-%dT%H:%M"),
            "summary": "FEC retiré", "detail": f"{LABELS[society]} · exercice clos le {fmt_closing(closing)}", "kind": "remove",
            "items": []})
        write_register(register, base)
    return removed
