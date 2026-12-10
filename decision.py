"""
Décisions demandées à l'utilisateur pendant le traitement (spec 001, F3/F5).

Sur le modèle de status.py : le script écrit une ligne structurée sur sa sortie
standard, l'interface web (gui_launcher.py) l'intercepte et affiche une carte de
décision, puis renvoie la réponse sur l'entrée standard du script.

    @@DECISION|{"id": "...", "society": "adn-dev", "period": "octobre 2026", "items": [...]}
    @@ANSWER|{"id": "...", "action": "continue"|"stop",
              "items": {"<item id>": {"choice": "attach"|"retry"|null, "files": ["<chemin>"]}}}  (spec 003)

Le mode automatique de l'interface envoie des lignes vides à chaque log : la
lecture de la réponse les ignore et n'accepte qu'une ligne @@ANSWER| portant le
même identifiant. Il n'y a pas de délai (arbitrage A4 : attendre sans limite).
"""

import json
import os
import sys
import uuid

DECISION_PREFIX = "@@DECISION|"
ANSWER_PREFIX = "@@ANSWER|"
AMAZON_PREFIX = "@@AMAZON|"
LEFT_PREFIX = "@@LEFT|"

# Choix possibles, identifiants stables échangés avec l'interface. Un choix
# vide (None) signifie « rien décidé » : la transaction reste manquante (spec 003, C2).
ATTACH = "attach"
RETRY = "retry"

CONTINUE = "continue"
STOP = "stop"

UPLOAD_DIR_ENV = "QONTO_UPLOAD_DIR"

LABELS = {
    ATTACH: "Joindre la facture trouvée",
    RETRY: "Réessayer",
}


def upload_dir():
    """Dossier des fichiers déposés par l'utilisateur (le seul où le script accepte des fichiers)."""
    return os.environ.get(UPLOAD_DIR_ENV) or ""


def inside_uploads(path, root=None):
    """Le chemin est-il un fichier existant situé dans le dossier d'uploads ?"""
    root = root if root is not None else upload_dir()
    if not root or not isinstance(path, str) or not path:
        return False
    root = os.path.realpath(root)
    real = os.path.realpath(path)
    return real.startswith(root + os.sep) and os.path.isfile(real)


def ask(society, period, items, stdin=None, stdout=None, uploads=None):
    """
    Publie une décision et attend la réponse.

    `items` : liste de dicts avec au moins `id` et `choices` (identifiants
    ci-dessus). Renvoie {"action": "continue" | "stop",
    "items": {item_id: {"choice": choix | None, "files": [chemins]}}}.
    Un choix absent ou invalide vaut None (la transaction reste manquante) ; seuls
    les fichiers situés dans le dossier d'uploads sont acceptés. Si l'entrée
    standard se ferme (mode Terminal, interface arrêtée), on continue sans rien joindre.
    """
    stdin = stdin or sys.stdin
    stdout = stdout or sys.stdout
    decision_id = uuid.uuid4().hex
    payload = {
        "id": decision_id,
        "society": getattr(society, "value", society),
        "period": period,
        "items": items,
        "labels": LABELS,
    }
    stdout.write(DECISION_PREFIX + json.dumps(payload, ensure_ascii=False) + "\n")
    stdout.flush()

    data = {}
    while True:
        line = stdin.readline()
        if not line:
            break  # EOF
        line = line.strip()
        if not line.startswith(ANSWER_PREFIX):
            continue
        try:
            candidate = json.loads(line[len(ANSWER_PREFIX):])
        except ValueError:
            continue
        if not isinstance(candidate, dict) or candidate.get("id") != decision_id:
            continue
        data = candidate
        break

    action = STOP if data.get("action") == STOP else CONTINUE
    given = data.get("items") if isinstance(data.get("items"), dict) else {}
    result = {}
    for item in items:
        entry = given.get(item["id"])
        entry = entry if isinstance(entry, dict) else {}
        choice = entry.get("choice")
        files = entry.get("files") if isinstance(entry.get("files"), list) else []
        result[item["id"]] = {
            "choice": choice if choice in item["choices"] else None,
            "files": [f for f in files if inside_uploads(f, uploads)],
        }
    return {"action": action, "items": result}


def answer_line(decision_id, items, action=CONTINUE):
    """Ligne à écrire sur l'entrée standard du script pour répondre."""
    return ANSWER_PREFIX + json.dumps({"id": decision_id, "action": action, "items": items}, ensure_ascii=False)


def summary(society, text, stdout=None, source="Amazon", joined=0, partial=0, left=0, pending=0, already=0, extra=None):
    """Ligne « <source> » d'une société (Amazon, Free, Bouygues…). Le texte reste le repli ;
    `joined`, `partial`, `left` et `pending` sont les compteurs structurés (spec 009, F2) ;
    `already` compte les transactions du mois déjà justifiées avant l'exécution.
    `extra` : compteurs propres à une source (spec 010 : encaissements, `reconciled` / `toCheck` / `unavailable`)."""
    stdout = stdout or sys.stdout
    payload = {"society": getattr(society, "value", society), "source": source, "text": text,
               "joined": joined, "partial": partial, "left": left, "pending": pending, "already": already}
    payload.update(extra or {})
    stdout.write(AMAZON_PREFIX + json.dumps(payload, ensure_ascii=False) + "\n")
    stdout.flush()


def left(society, period, items, stdout=None):
    """Transactions restées sans justificatif à la fin d'une société (spec 009, F4) :
    items au format d'une décision, `id` = identifiant de la transaction Qonto."""
    stdout = stdout or sys.stdout
    payload = {"society": getattr(society, "value", society), "period": period, "items": items}
    stdout.write(LEFT_PREFIX + json.dumps(payload, ensure_ascii=False) + "\n")
    stdout.flush()
