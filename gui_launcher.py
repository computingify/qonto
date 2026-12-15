#!/usr/bin/env python3
"""
GUI Launcher pour getTransactionAttachments.py
Serveur Flask avec interface web moderne pour lancer des scripts avec interactivité
"""

from flask import Flask, render_template, jsonify, request
import subprocess
import os
import json
import threading
from datetime import datetime
from queue import Queue, Empty
import webbrowser
import time
import re
import shutil
import tempfile
import uuid
import status
import decision
import fec_import
from datetime import date

SOCIETIES = ("adn-dev", "adn-group", "solio")
MODES = ("full", "attachments")
# Identifiant de « décision » des fichiers déposés après coup (spec 009, F4) : left-<société>.
LEFT_PREFIX = "left-"
ATTACHED_FILE_PREFIX = "@@ATTACHED_FILE|"

app = Flask(__name__, template_folder='templates')

# Fichiers déposés sur une transaction (spec 003) : PDF, JPG, PNG, 15 Mo maximum.
MAX_UPLOAD = 15 * 1024 * 1024
app.config['MAX_CONTENT_LENGTH'] = 64 * 1024 * 1024
ALLOWED_EXTENSIONS = {
    'pdf': (b'%PDF',),
    'png': (b'\x89PNG',),
    'jpg': (b'\xff\xd8',),
    'jpeg': (b'\xff\xd8',),
}


@app.errorhandler(413)
def _too_large(_error):
    if request.path.startswith('/api/fec'):
        return jsonify({'error': 'Envoi refusé : 64 Mo maximum pour les FEC déposés.'}), 400
    return jsonify({'error': 'Fichier refusé : 64 Mo maximum par envoi, 15 Mo par fichier.'}), 400


def _size_fr(n):
    if n < 1024 * 1024:
        return f"{max(1, round(n / 1024))} Ko"
    mo = n / 1024 / 1024
    return (f"{mo:.0f}" if abs(mo - round(mo)) < 0.05 else f"{mo:.1f}".replace('.', ',')) + " Mo"


def _safe_name(name, extension):
    """Nom d'origine sans chemin ni caractère de contrôle : jamais un chemin fourni par le client."""
    base = re.split(r'[\\/]', name or '')[-1]
    base = ''.join(c for c in base if c.isprintable()).strip().lstrip('.')
    base = base or f"justificatif.{extension}"
    # Un nom de plus de 255 octets est refusé par le système de fichiers : on le raccourcit.
    stem, dot, ext = base.rpartition('.')
    if not dot:
        stem, ext = base, ''
    while len((stem + dot + ext).encode('utf-8')) > 200 and stem:
        stem = stem[:-1]
    return (stem + dot + ext) if stem else f"justificatif.{extension}"


def _describe(items):
    """« 3 transaction(s) Amazon » ou « 3 transaction(s) (2 Amazon, 1 Bouygues) »."""
    counts = {}
    for item in items:
        source = item.get("source", "Amazon")
        counts[source] = counts.get(source, 0) + 1
    if len(counts) <= 1:
        return f"{len(items)} transaction(s) {next(iter(counts), 'Amazon')}"
    return f"{len(items)} transaction(s) (" + ", ".join(f"{n} {s}" for s, n in counts.items()) + ")"


class ScriptManager:
    """Gère le cycle de vie d'un processus Python avec communication interactive"""
    
    def __init__(self):
        self.process = None
        self.running = False
        self.auto_mode = False
        self.logs = Queue()
        # État de chaque société : {'level': ..., 'messages': [...]}
        self.statuses = {}
        self.statuses_lock = threading.Lock()
        self.month = None
        # Décision en attente de réponse (spec 001/002), ligne « Amazon » de
        # chaque société, et ligne de chaque source : {société: {source: texte}}.
        self.decision = None
        self.amazon = {}
        self.sources = {}
        self.counts = {}
        self.societies = None
        self.stdin_lock = threading.Lock()
        # Fichiers déposés (spec 003) : dossier temporaire de la session et
        # {fileId: {decision, item, path, name, size}}.
        self.upload_dir = None
        self.files = {}
        self.files_lock = threading.Lock()
        # Spec 009 : mode du traitement, transactions laissées par société
        # {société: {period, items}} jusqu'au prochain lancement, et dossier des fichiers
        # déposés après coup (il existe aussi hors traitement).
        self.mode = "full"
        self.left = {}
        self.after_dir = None
        self.attaching = False
        self.gate = threading.Lock()   # démarrage et envoi après coup s'excluent (spec 009, F4)

    def new_upload_dir(self):
        """Dossier temporaire de la session, recréé à chaque démarrage."""
        self.cleanup_uploads()
        self.upload_dir = tempfile.mkdtemp(prefix="qonto-uploads-")
        return self.upload_dir

    def cleanup_uploads(self, directory=None):
        """Supprime le dossier d'uploads. Avec `directory`, seulement celui-là : un ancien
        traitement qui finit après un redémarrage ne supprime pas le dossier du nouveau."""
        with self.files_lock:
            if directory is None or directory == self.upload_dir:
                # Les fichiers déposés après coup vivent dans leur propre dossier.
                self.files = {k: v for k, v in self.files.items() if v['decision'].startswith(LEFT_PREFIX)}
                directory, self.upload_dir = self.upload_dir, None
        if directory:
            shutil.rmtree(directory, ignore_errors=True)

    def cleanup_after(self):
        """Supprime les fichiers déposés après coup (prochain lancement, arrêt de l'application)."""
        with self.files_lock:
            self.files = {k: v for k, v in self.files.items() if not v['decision'].startswith(LEFT_PREFIX)}
            directory, self.after_dir = self.after_dir, None
        if directory:
            shutil.rmtree(directory, ignore_errors=True)

    def add_file(self, decision_id, item_id, filename, data):
        """Contrôle et range un fichier déposé. Renvoie ({fileId, name, size}, None) ou (None, message)."""
        name = filename or ''
        extension = name.rsplit('.', 1)[-1].lower() if '.' in name else ''
        shown = _safe_name(name, extension or 'pdf')
        if not data:
            return None, f"« {shown} » est vide."
        if extension not in ALLOWED_EXTENSIONS:
            return None, f"« {shown} » refusé : PDF, JPG ou PNG seulement."
        if len(data) > MAX_UPLOAD:
            return None, f"« {shown} » refusé : {_size_fr(len(data))}, 15 Mo maximum."
        if not any(data.startswith(magic) for magic in ALLOWED_EXTENSIONS[extension]):
            return None, f"« {shown} » refusé : le contenu n'est pas un vrai {extension.upper()}."
        with self.files_lock:
            if any(f['decision'] == decision_id and f['item'] == item_id
                   and f['name'] == shown and f['size'] == len(data) for f in self.files.values()):
                return None, f"« {shown} » est déjà déposé."
        after = decision_id.startswith(LEFT_PREFIX)
        if after:
            with self.files_lock:
                if not self.after_dir or not os.path.isdir(self.after_dir):
                    self.after_dir = tempfile.mkdtemp(prefix="qonto-after-")
                root = self.after_dir
        else:
            root = self.upload_dir
        if not root or not os.path.isdir(root):
            return None, "Aucun traitement en cours : fichier non enregistré."
        file_id = uuid.uuid4().hex
        folder = os.path.join(root, re.sub(r'[^A-Za-z0-9_-]', '_', decision_id), file_id)
        os.makedirs(folder)
        path = os.path.join(folder, shown)
        with open(path, 'wb') as handle:
            handle.write(data)
        with self.files_lock:
            self.files[file_id] = {'decision': decision_id, 'item': item_id, 'path': path,
                                   'name': shown, 'size': len(data)}
        return {'fileId': file_id, 'name': shown, 'size': len(data)}, None

    def remove_file(self, file_id):
        """« Retirer » : seulement tant que la décision du fichier attend sa réponse.
        Après la validation, le script peut être en train de joindre ce fichier."""
        pending = self.get_decision()
        with self.files_lock:
            meta = self.files.get(file_id)
            if meta and meta['decision'].startswith(LEFT_PREFIX):
                # Après coup : libre tant qu'aucun traitement ni envoi n'est en cours.
                if self.running or self.attaching:
                    return False
            elif not meta or not pending or pending.get('id') != meta['decision']:
                return False
            del self.files[file_id]
        shutil.rmtree(os.path.dirname(meta['path']), ignore_errors=True)
        return True

    def start(self, auto_mode=False, month=None, mode="full", societies=None):
        """Démarre le script dans un thread séparé"""
        self.running = True
        self.auto_mode = auto_mode
        self.month = month
        self.mode = mode
        self.societies = list(societies) if societies else None
        with self.statuses_lock:
            self.statuses = {}
            self.decision = None
            self.amazon = {}
            self.sources = {}
            self.counts = {}
            self.left = {}
        self.cleanup_after()
        self.new_upload_dir()
        self.logs.put("▶ Script démarré...")
        thread = threading.Thread(target=self._run, args=(self.upload_dir,), daemon=True)
        thread.start()
    
    def _run(self, upload_dir=None):
        """Exécute le script dans le venv et capture la sortie"""
        try:
            venv_python = os.path.join(os.path.dirname(__file__), "qontoenv", "bin", "python3")
            script_path = os.path.join(os.path.dirname(__file__), "getTransactionAttachments.py")
            
            env = dict(os.environ, PYTHONUNBUFFERED="1")
            if upload_dir:
                env[decision.UPLOAD_DIR_ENV] = upload_dir
            self.process = subprocess.Popen(
                # -u : sortie non tamponnée, sinon les logs et les statuts
                # arrivent par blocs de plusieurs kilo-octets.
                [venv_python, "-u", script_path, "--noGui"]
                + (["--month", self.month] if self.month else [])
                + (["--attachments-only"] if self.mode == "attachments" else [])
                + (["--societies", ",".join(self.societies)] if self.societies else []),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                cwd=os.path.dirname(__file__),
                env=env
            )
    
            while self.running and self.process.poll() is None:
                line = self.process.stdout.readline()
                if line:
                    structured = self._consume(line.rstrip())
                    if self.auto_mode and not structured:
                        self._handle_auto_response(line)
                else:
                    time.sleep(0.05)

            # Le processus est terminé : on vide ce qui reste dans le tuyau.
            if self.process.stdout:
                for line in self.process.stdout:
                    self._consume(line.rstrip())
            with self.statuses_lock:
                self.decision = None

            returncode = self.process.poll()
            self.running = False
            if returncode:
                self._fail_unfinished(f"Le script s'est arrêté (code {returncode})")
                self.logs.put(f"✗ Script terminé en erreur (code {returncode})")
            else:
                self._fail_unfinished("Traitement interrompu avant la fin")
                self.logs.put("✓ Script terminé")
        except Exception as e:
            self.logs.put(f"✗ Erreur: {str(e)}")
            self._fail_unfinished(f"Erreur du lanceur : {e}")
            self.running = False
        finally:
            # Fin de traitement, arrêt compris : les fichiers déposés sont supprimés.
            if upload_dir:
                self.cleanup_uploads(upload_dir)

    def _consume(self, line):
        """Aiguille une ligne : statut, décision, ligne d'une source (Amazon, Free, Bouygues) ou log classique.
        Renvoie True pour une ligne structurée (le mode auto n'y répond pas)."""
        for prefix, attr in ((decision.DECISION_PREFIX, "decision"), (decision.AMAZON_PREFIX, "amazon"),
                             (decision.LEFT_PREFIX, "left")):
            if line.startswith(prefix):
                try:
                    payload = json.loads(line[len(prefix):])
                except ValueError:
                    self.logs.put(line)
                    return False
                with self.statuses_lock:
                    if attr == "left":
                        self.left[payload.get("society", "")] = {"period": payload.get("period", ""),
                                                                 "items": payload.get("items", [])}
                    elif attr == "decision":
                        self.decision = payload
                        self.logs.put(f"⏸ En attente de ta décision pour {_describe(payload.get('items', []))}")
                    else:
                        society, source = payload.get("society", ""), payload.get("source", "Amazon")
                        # Texte (repli) et compteurs structurés (spec 009, F2) : un objet par source.
                        entry = {"text": payload.get("text", "")}
                        for key in ("joined", "partial", "left", "pending", "already", "reconciled", "toCheck", "unavailable", "sure", "newAccounts"):
                            if isinstance(payload.get(key), int):
                                entry[key] = payload[key]
                        self.sources.setdefault(society, {})[source] = entry["text"]
                        self.counts.setdefault(society, {})[source] = entry
                        if source == "Amazon":
                            self.amazon[society] = payload.get("text", "")
                return True
        if line.startswith(status.STATUS_PREFIX):
            try:
                payload = json.loads(line[len(status.STATUS_PREFIX):])
            except ValueError:
                self.logs.put(line)
                return
            with self.statuses_lock:
                self.statuses[payload.get("society", "")] = {
                    "level": payload.get("level", status.Level.PENDING),
                    "messages": payload.get("messages", []),
                    **({"errors": payload["errors"]} if isinstance(payload.get("errors"), int) else {}),
                }
            return True
        else:
            self.logs.put(line)
            return False

    def _fail_unfinished(self, reason):
        """Une société encore « en cours » à l'arrêt du script est en échec."""
        with self.statuses_lock:
            for society, state in self.statuses.items():
                if state.get("level") in (status.Level.RUNNING, status.Level.PENDING):
                    state["level"] = status.Level.ERROR
                    state["messages"] = (state.get("messages") or []) + [reason]
                    state["errors"] = len(state["messages"])

    def get_statuses(self):
        with self.statuses_lock:
            return {k: dict(v) for k, v in self.statuses.items()}

    def get_decision(self):
        with self.statuses_lock:
            return self.decision

    def get_sources(self):
        with self.statuses_lock:
            return {society: dict(lines) for society, lines in self.sources.items()}

    def get_counts(self):
        with self.statuses_lock:
            return {society: {source: dict(c) for source, c in lines.items()} for society, lines in self.counts.items()}

    def get_left(self):
        with self.statuses_lock:
            return {society: {"period": v["period"], "items": list(v["items"])} for society, v in self.left.items()}

    def get_amazon(self):
        with self.statuses_lock:
            return dict(self.amazon)

    def answer_decision(self, decision_id, items, action=decision.CONTINUE):
        """Renvoie au script la réponse à la carte de décision : action et choix par transaction."""
        with self.statuses_lock:
            if not self.decision or self.decision.get("id") != decision_id:
                return False
            self.decision = None
        self._write(decision.answer_line(decision_id, items, action))
        return True

    def attach_after(self, society, paths):
        """Lance `--attach` pour une société et en lit le résultat. `attaching` est déjà posé
        par l'appelant, sous `gate` (aucun démarrage ni second envoi entre-temps)."""
        try:
            directory = self.after_dir
            job = os.path.join(directory, f"attach-{uuid.uuid4().hex}.json")
            with open(job, 'w', encoding='utf-8') as handle:
                json.dump(paths, handle)
            venv_python = os.path.join(os.path.dirname(__file__), "qontoenv", "bin", "python3")
            script_path = os.path.join(os.path.dirname(__file__), "getTransactionAttachments.py")
            env = dict(os.environ, PYTHONUNBUFFERED="1", **{decision.UPLOAD_DIR_ENV: directory})
            crash = None
            try:
                done = subprocess.run([venv_python, "-u", script_path, "--attach", society, job],
                                      capture_output=True, text=True, timeout=600,
                                      cwd=os.path.dirname(__file__), env=env)
                output = done.stdout
            except subprocess.TimeoutExpired as e:
                # Ce qui est déjà parti sur Qonto est lu quand même : jamais renvoyé ensuite.
                output = e.stdout.decode('utf-8', 'replace') if isinstance(e.stdout, bytes) else (e.stdout or '')
                crash = "Envoi vers Qonto interrompu : délai dépassé"
            except Exception as e:  # interpréteur introuvable…
                output, crash = '', f"Envoi impossible : {e}"
            result, sent = None, []
            for line in output.splitlines():
                if line.startswith(ATTACHED_FILE_PREFIX):
                    try:
                        sent.append(json.loads(line[len(ATTACHED_FILE_PREFIX):]))
                    except ValueError:
                        pass
                elif line.startswith("@@ATTACHED|"):
                    try:
                        result = json.loads(line[len("@@ATTACHED|"):])
                    except ValueError:
                        pass
                elif line.strip():
                    self.logs.put(line)
            # Fichiers joints un à un : retirés des dépôts, même si la transaction reste incomplète.
            joined_files = []
            with self.files_lock:
                for entry in sent:
                    for file_id, meta in list(self.files.items()):
                        if (meta['decision'] == LEFT_PREFIX + society and meta['item'] == entry.get('transaction')
                                and meta['path'] == entry.get('path')):
                            self.files.pop(file_id)
                            shutil.rmtree(os.path.dirname(meta['path']), ignore_errors=True)
                            joined_files.append(file_id)
            if result is None:
                error = crash or "Envoi vers Qonto impossible : " + (output.strip().splitlines() or ["aucune réponse"])[-1]
                return {'status': 'failed', 'ok': [], 'failed': {}, 'joinedFiles': joined_files, 'error': error}
            ok = [t for t in result.get('ok', []) if t in paths]
            failed = result.get('failed', {})
            with self.statuses_lock:
                entry = self.left.get(society)
                if entry:
                    entry['items'] = [item for item in entry['items'] if item['id'] not in ok]
            with self.files_lock:
                for file_id in [f for f, meta in self.files.items()
                                if meta['decision'] == LEFT_PREFIX + society and meta['item'] in ok]:
                    meta = self.files.pop(file_id)
                    shutil.rmtree(os.path.dirname(meta['path']), ignore_errors=True)
            if ok:
                self.logs.put(f"✓ {society} : {len(ok)} transaction(s) justifiée(s) après coup sur Qonto")
            if failed:
                first = next(iter(failed.values()))
                return {'status': 'failed', 'ok': ok, 'failed': failed, 'joinedFiles': joined_files, 'error': first}
            return {'status': 'attached', 'ok': ok, 'failed': {}, 'joinedFiles': joined_files}
        finally:
            self.attaching = False

    def _write(self, text):
        if self.process and self.running:
            with self.stdin_lock:
                self.process.stdin.write(text + "\n")
                self.process.stdin.flush()
    
    def _handle_auto_response(self, line):
        """Répond automatiquement aux questions du script"""
        self._write("")
    
    def stop(self):
        """Arrête le processus"""
        was_running = self.running
        self.running = False
        if was_running:
            self._fail_unfinished("Arrêt demandé par l'utilisateur")
        if self.process:
            self.process.terminate()
            try:
                self.process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.process.kill()
        self.cleanup_uploads()
    
    def send_answer(self, answer):
        """Envoie une réponse au stdin du processus"""
        self._write(answer)
    
    def get_logs(self):
        """Récupère tous les logs en attente"""
        logs = []
        try:
            while True:
                logs.append(self.logs.get_nowait())
        except Empty:
            pass
        return logs


manager = ScriptManager()


# --- Arrêt automatique quand la page web est fermée ---
# La page envoie un « battement de cœur » régulier. Sans battement pendant
# HEARTBEAT_TIMEOUT secondes (onglet fermé, navigateur quitté ou en veille),
# le serveur s'arrête tout seul : l'application se ferme et libère le port.
HEARTBEAT_TIMEOUT = 120  # secondes (tolère le throttling des onglets en arrière-plan)
_last_heartbeat = [time.time()]


def _shutdown_watchdog():
    while True:
        time.sleep(5)
        if time.time() - _last_heartbeat[0] > HEARTBEAT_TIMEOUT:
            os._exit(0)


threading.Thread(target=_shutdown_watchdog, daemon=True).start()


@app.route('/')
def index():
    """Sert la page d'accueil"""
    _last_heartbeat[0] = time.time()
    return render_template('index.html')


@app.route('/api/heartbeat', methods=['POST'])
def api_heartbeat():
    """Reçu périodiquement tant que la page est ouverte."""
    _last_heartbeat[0] = time.time()
    return jsonify({'status': 'alive'})


@app.route('/api/quit', methods=['POST'])
def api_quit():
    """Fermeture de l'onglet : on arrête le script puis l'application."""
    manager.stop()
    manager.cleanup_after()
    threading.Timer(0.2, lambda: os._exit(0)).start()
    return jsonify({'status': 'quitting'})


@app.route('/api/start', methods=['POST'])
def api_start():
    """Lance le script avec ou sans mode automatique"""
    data = request.json or {}
    month = data.get('month')
    if month is not None and not (isinstance(month, str) and len(month) == 7 and month[4] == '_'
                                  and month[:4].isdigit() and month[5:].isdigit()):
        return jsonify({'status': 'refused', 'error': 'Mois invalide, format attendu AAAA_MM'}), 400
    mode = data.get('mode', 'full')
    if mode not in MODES:
        return jsonify({'status': 'refused', 'error': 'Mode inconnu : full ou attachments'}), 400
    societies = data.get('societies')
    if societies is not None:
        if (not isinstance(societies, list) or not societies
                or not all(isinstance(name, str) and name in SOCIETIES for name in societies)):
            return jsonify({'status': 'refused', 'error': 'Sociétés invalides ou aucune société sélectionnée'}), 400
        societies = [name for name in SOCIETIES if name in societies]
    if month is not None:
        today = date.today()
        current = (today.year, today.month)
        asked = (int(month[:4]), int(month[5:]))
        if mode == 'full' and asked >= current:
            return jsonify({'status': 'refused', 'error': "Impossible de générer ce mois : le relevé Qonto "
                            "n'est publié qu'au début du mois suivant"}), 400
        if mode == 'attachments' and asked > current:
            return jsonify({'status': 'refused', 'error': "Ce mois n'a pas commencé"}), 400
    # Mode et sociétés ne sont transmis que s'ils sont demandés (contrat de l'ancien appel inchangé).
    options = {}
    if mode != 'full':
        options['mode'] = mode
    if societies is not None:
        options['societies'] = societies
    with manager.gate:
        # Sous le même verrou que /api/attach : jamais de démarrage pendant un envoi après coup,
        # qui verrait son dossier de fichiers nettoyé.
        if manager.running or manager.attaching:
            return jsonify({'status': 'refused', 'error': 'Un traitement est déjà en cours'}), 409
        manager.start(auto_mode=data.get('auto', False), month=month, **options)
    return jsonify({'status': 'started'})


@app.route('/api/stop', methods=['POST'])
def api_stop():
    """Arrête le script en cours"""
    manager.stop()
    return jsonify({'status': 'stopped'})


@app.route('/api/answer', methods=['POST'])
def api_answer():
    """Envoie une réponse au script"""
    data = request.json or {}
    manager.send_answer(data.get('answer', ''))
    return jsonify({'status': 'answered'})


@app.route('/api/decision', methods=['POST'])
def api_decision():
    """
    Réponse à la carte « Justificatifs manquants » (specs 001 à 003) :
    {id, action: continue|stop, items: {<transaction>: {choice, files: [fileId]}}}.
    Un choix vide est permis : la transaction reste manquante.
    """
    data = request.json or {}
    pending = manager.get_decision()
    if not pending or pending.get('id') != data.get('id'):
        return jsonify({'status': 'refused', 'error': 'Aucune décision en attente'}), 409
    action = data.get('action', decision.CONTINUE)
    if action not in (decision.CONTINUE, decision.STOP):
        return jsonify({'status': 'refused', 'error': 'Action inconnue'}), 400
    given = data.get('items') if isinstance(data.get('items'), dict) else {}
    answers, invalid = {}, []
    for item in pending.get('items', []):
        entry = given.get(item['id'])
        entry = entry if isinstance(entry, dict) else {}
        choice = entry.get('choice')
        ids = entry.get('files') if isinstance(entry.get('files'), list) else []
        # Identifiants texte seulement, sans doublon : un fichier n'est joint qu'une fois.
        ids = list(dict.fromkeys(file_id for file_id in ids if isinstance(file_id, str)))
        paths = []
        with manager.files_lock:
            for file_id in ids:
                meta = manager.files.get(file_id)
                if meta and meta['decision'] == pending['id'] and meta['item'] == item['id']:
                    paths.append(meta['path'])
                else:
                    invalid.append(item['id'])
        if choice is not None and choice not in item.get('choices', []):
            invalid.append(item['id'])
        answers[item['id']] = {'choice': choice, 'files': paths}
    if invalid:
        return jsonify({'status': 'refused', 'error': 'Réponse refusée : choix ou fichier inconnu.',
                        'missing': sorted(set(invalid))}), 400
    manager.answer_decision(pending['id'], answers, action)
    return jsonify({'status': 'answered'})


@app.route('/api/decision/file', methods=['POST'])
def api_decision_file():
    """Fichier déposé sur une transaction (spec 003) : contrôlé et rangé, rien n'est envoyé à Qonto."""
    pending = manager.get_decision()
    decision_id, item_id = request.form.get('decision'), request.form.get('transaction')
    if isinstance(decision_id, str) and decision_id.startswith(LEFT_PREFIX):
        # Dépôt après coup (spec 009, F4) : hors traitement, sur une transaction encore manquante.
        if manager.running or manager.attaching:
            return jsonify({'error': 'Un traitement est en cours'}), 409
        left = manager.get_left().get(decision_id[len(LEFT_PREFIX):])
        if not left or item_id not in [item['id'] for item in left['items']]:
            return jsonify({'error': 'Transaction inconnue'}), 400
    else:
        if not pending or pending.get('id') != decision_id:
            return jsonify({'error': 'Aucune décision en attente'}), 409
        if item_id not in [item['id'] for item in pending.get('items', [])]:
            return jsonify({'error': 'Transaction inconnue'}), 400
    upload = request.files.get('file')
    if upload is None:
        return jsonify({'error': 'Aucun fichier reçu'}), 400
    result, error = manager.add_file(decision_id, item_id, upload.filename, upload.read())
    if error:
        return jsonify({'error': error}), 400
    return jsonify(result)


@app.route('/api/decision/file/<file_id>', methods=['DELETE'])
def api_decision_file_delete(file_id):
    """« Retirer » : supprime un fichier déposé."""
    if not manager.remove_file(file_id):
        return jsonify({'error': 'Fichier inconnu'}), 404
    return jsonify({'status': 'removed'})


@app.route('/api/attach', methods=['POST'])
def api_attach():
    """
    Joindre après coup (spec 009, F4) : {society, items: {<transaction>: [fileId]}}.
    Lance `getTransactionAttachments.py --attach` et renvoie son résultat ;
    ce qui est joint est retiré des transactions manquantes.
    """
    data = request.json or {}
    society = data.get('society')
    given = data.get('items')
    if manager.running or manager.attaching:
        return jsonify({'status': 'refused', 'error': 'Un traitement est en cours'}), 409
    left = manager.get_left().get(society) if isinstance(society, str) else None
    if not left or not isinstance(given, dict):
        return jsonify({'status': 'refused', 'error': 'Aucun justificatif manquant pour cette société'}), 400
    known = {item['id'] for item in left['items']}
    paths, invalid = {}, []
    with manager.files_lock:
        for transaction, ids in given.items():
            if transaction not in known or not isinstance(ids, list):
                invalid.append(transaction)
                continue
            for file_id in dict.fromkeys(i for i in ids if isinstance(i, str)):
                meta = manager.files.get(file_id)
                if meta and meta['decision'] == LEFT_PREFIX + society and meta['item'] == transaction:
                    paths.setdefault(transaction, []).append(meta['path'])
                else:
                    invalid.append(transaction)
    if invalid or not paths:
        return jsonify({'status': 'refused', 'error': 'Réponse refusée : transaction ou fichier inconnu.',
                        'missing': sorted(set(invalid))}), 400
    with manager.gate:
        if manager.running or manager.attaching:
            return jsonify({'status': 'refused', 'error': 'Un traitement est en cours'}), 409
        manager.attaching = True
    result = manager.attach_after(society, paths)
    return jsonify(result), (200 if result['status'] == 'attached' else 502)


@app.route('/api/fec', methods=['GET'])
def api_fec():
    """Onglet « FEC du cabinet » : exercices rangés par société, rappel trimestriel, imports précédents."""
    return jsonify(fec_import.state())


@app.route('/api/fec/import', methods=['POST'])
def api_fec_import():
    """Dépôt de FEC (.txt ou .zip, plusieurs à la fois) : contrôlés puis rangés dans fec/<société>/ ; un résultat par fichier."""
    uploads = request.files.getlist('files')
    if not uploads:
        return jsonify({'error': 'Aucun fichier reçu'}), 400
    items = [(upload.filename or '', upload.read()) for upload in uploads]
    result = fec_import.import_files(items)
    result['state'] = fec_import.state()
    return jsonify(result)


@app.route('/api/fec/remove', methods=['POST'])
def api_fec_remove():
    """« Retirer » : l'exercice quitte fec/<société>/ (la confirmation est demandée par l'interface)."""
    body = request.get_json(silent=True) or {}
    if not fec_import.remove_exercise(str(body.get('society', '')), str(body.get('closing', ''))):
        return jsonify({'error': 'Exercice inconnu'}), 404
    return jsonify({'status': 'removed', 'state': fec_import.state()})


@app.route('/api/logs', methods=['GET'])
def api_logs():
    """Retourne les logs accumulés et l'état du script"""
    return jsonify({
        'logs': manager.get_logs(),
        'running': manager.running,
        'statuses': manager.get_statuses(),
        'decision': manager.get_decision(),
        'amazon': manager.get_amazon(),
        'sources': manager.get_sources(),
        'counts': manager.get_counts(),
        'left': manager.get_left(),
    })


if __name__ == '__main__':
    # Ouvre le navigateur automatiquement après 1 seconde
    threading.Timer(1, lambda: webbrowser.open('http://localhost:8000')).start()
    try:
        app.run(host='127.0.0.1', port=8000, debug=False, threaded=True)
    except OSError:
        # Le port est déjà occupé : une instance tourne encore.
        # On ne démarre pas en double, on affiche simplement l'interface existante.
        webbrowser.open('http://localhost:8000')
