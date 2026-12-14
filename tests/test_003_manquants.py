"""Spec 003 — justificatifs manquants : joindre un fichier, continuer ou s'arrêter. Qonto et les sites sont simulés."""

import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import amazon  # noqa: E402
import decision  # noqa: E402
import getTransactionAttachments as gta  # noqa: E402
import gui_launcher  # noqa: E402
import qonto  # noqa: E402
import sources  # noqa: E402
import status  # noqa: E402

PDF = b"%PDF-1.4\n%fake\n"
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 20
JPG = b"\xff\xd8\xff\xe0" + b"0" * 20


def tx(id, amount, day_, label="Bouygues  Telecom"):
    return {"id": id, "amount": amount, "reference": "ref", "label": label, "side": "debit",
            "clean_counterparty_name": label, "currency": "EUR",
            "settled_at": day_ + "T10:00:00.000Z", "emitted_at": day_ + "T06:00:00.000Z",
            "attachment_ids": []}


class FakeStep(sources.Step):
    """Source simulée : ses transactions ne sont jamais trouvées (ou en partie, selon `kinds`)."""

    def __init__(self, source, kinds, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.source = source
        self.kinds = kinds
        self.searches = []

    def select(self, transactions):
        return transactions, []

    def find(self, transaction, refresh=False):
        self.searches.append((transaction["id"], refresh))
        kind = self.kinds.get(transaction["id"], "none")
        return {"kind": kind, "file": self.partial_file} if kind == "partial" else {"kind": kind}

    partial_file = None

    def decision_item(self, transaction, found):
        choices = [decision.ATTACH, decision.RETRY] if found["kind"] == "partial" else [decision.RETRY]
        return {"id": transaction["id"], "choices": choices}

    def link(self, transaction, found):
        return "lien"


class WithUploads(unittest.TestCase):
    def setUp(self):
        self.uploads = tempfile.mkdtemp(prefix="test-uploads-")
        self.addCleanup(shutil.rmtree, self.uploads, True)
        self.attached = []
        self.report = status.Report("adn-dev")

    def upload(self, name, data=PDF):
        folder = tempfile.mkdtemp(dir=self.uploads)
        path = os.path.join(folder, name)
        with open(path, "wb") as handle:
            handle.write(data)
        return path

    def attach(self, transaction, path, name):
        self.attached.append((transaction["id"], name))
        return True

    def step(self, transactions, kinds=None, source="Bouygues"):
        return FakeStep(source, kinds or {}, "adn-dev", 2026, 11, self.attach, self.report,
                        transactions=transactions)

    def run_steps(self, steps, *responses):
        asked = []
        rounds = list(responses)

        def ask(society, period, items):
            asked.append(items)
            return rounds.pop(0)
        out = io.StringIO()
        with mock.patch("sys.stdout", out):
            try:
                sources.run_steps("adn-dev", "novembre 2026", steps, ask)
            finally:
                self.asked = asked
        return steps


# --- F5 : protocole ----------------------------------------------------------

class Protocole(WithUploads):
    ITEMS = [{"id": "a", "choices": [decision.ATTACH, decision.RETRY]}, {"id": "b", "choices": [decision.RETRY]}]

    def ask(self, answer_for):
        out = io.StringIO()

        class In:
            def __init__(self):
                self.lines = None

            def readline(self):
                if self.lines is None:
                    self.lines = answer_for(json.loads(out.getvalue().strip()[len(decision.DECISION_PREFIX):])["id"])
                return self.lines.pop(0) if self.lines else ""
        with mock.patch.dict(os.environ, {decision.UPLOAD_DIR_ENV: self.uploads}):
            return decision.ask("adn-dev", "novembre 2026", self.ITEMS, stdin=In(), stdout=out)

    def test_action_continuer_ou_arreter_et_fichiers_du_dossier(self):
        inside = self.upload("facture.pdf")
        for action in (decision.CONTINUE, decision.STOP):
            result = self.ask(lambda id: [decision.answer_line(
                id, {"a": {"choice": decision.RETRY, "files": [inside]}}, action) + "\n"])
            self.assertEqual(result["action"], action)
            self.assertEqual(result["items"]["a"], {"choice": decision.RETRY, "files": [inside]})
            self.assertEqual(result["items"]["b"], {"choice": None, "files": []})

    def test_fichier_hors_du_dossier_refuse(self):
        outside_dir = tempfile.mkdtemp(prefix="outside-")
        self.addCleanup(shutil.rmtree, outside_dir, True)
        outside = os.path.join(outside_dir, "secret.pdf")
        open(outside, "wb").write(PDF)
        sneaky = os.path.join(self.uploads, "..", os.path.basename(outside_dir), "secret.pdf")
        inside = self.upload("ok.pdf")
        result = self.ask(lambda id: [decision.answer_line(
            id, {"a": {"files": [outside, sneaky, "/etc/passwd", os.path.join(self.uploads, "absent.pdf"), inside]}}) + "\n"])
        self.assertEqual(result["items"]["a"]["files"], [inside])

    def test_sans_dossier_dupload_aucun_fichier_accepte(self):
        inside = self.upload("ok.pdf")
        out = io.StringIO()

        class In:
            def readline(self_inner):
                payload = json.loads(out.getvalue().strip()[len(decision.DECISION_PREFIX):])
                return decision.answer_line(payload["id"], {"a": {"files": [inside]}}) + "\n"
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(decision.UPLOAD_DIR_ENV, None)
            result = decision.ask("adn-dev", "p", self.ITEMS, stdin=In(), stdout=out)
        self.assertEqual(result["items"]["a"]["files"], [])

    def test_entree_fermee_vaut_continuer_sans_rien_joindre(self):
        result = self.ask(lambda id: [])
        self.assertEqual(result["action"], decision.CONTINUE)
        self.assertTrue(all(v == {"choice": None, "files": []} for v in result["items"].values()))


# --- F1 : choix proposés -----------------------------------------------------

class Choix(unittest.TestCase):
    def test_plus_de_laisser_partielle_deux_choix_aucune_facture_un_seul(self):
        self.assertFalse(hasattr(decision, "LEAVE"))
        transaction = tx("a", 89.9, "2026-11-18", label="AMAZON PAYMENTS EUROPE S  C  A")
        transaction["reference"] = "171-2290415-0047128 AMZN Mktp FR XXXXXXXXXXXX"
        partial = amazon.decision_item(transaction, {"kind": "partial", "total": 64.9, "order": "171-2290415-0047128"})
        none = amazon.decision_item(transaction, {"kind": "none", "order": "171-2290415-0047128"})
        self.assertEqual(partial["choices"], [decision.ATTACH, decision.RETRY])
        self.assertEqual(none["choices"], [decision.RETRY])


# --- F2/F3 : run_steps -------------------------------------------------------

class Validation(WithUploads):
    def test_fichiers_joints_avec_leur_nom_dorigine_et_cumul_avec_la_facture_trouvee(self):
        found = self.upload("facture_trouvee.pdf")
        a, b = self.upload("facture1.pdf"), self.upload("scan.png", PNG)
        step = self.step([tx("t", 89.9, "2026-11-18")], {"t": "partial"})
        step.partial_file = found
        self.run_steps([step], {"action": "continue", "items": {"t": {"choice": "attach", "files": [a, b]}}})
        self.assertEqual(self.attached, [("t", "facture_trouvee.pdf"), ("t", "facture1.pdf"), ("t", "scan.png")])
        self.assertEqual(step.uploaded["t"], [a, b])
        self.assertEqual(step.files_joined, 2)
        self.assertEqual(step.left_ids, set())
        self.assertTrue(any("partiel" in w for w in self.report.warnings))

    def test_continuer_sans_action_laisse_la_transaction_manquante_en_orange(self):
        step = self.step([tx("t", 17.99, "2026-11-09")])
        self.run_steps([step], {"action": "continue", "items": {"t": {"choice": None, "files": []}}})
        self.assertEqual(self.attached, [])
        self.assertEqual(step.left_ids, {"t"})
        self.assertTrue(any("Transaction Bouygues sans justificatif" in w for w in self.report.warnings))
        self.assertEqual(self.report.errors, [])

    def test_reessayer_repropose_la_carte(self):
        step = self.step([tx("t", 17.99, "2026-11-09")])
        self.run_steps([step], {"action": "continue", "items": {"t": {"choice": "retry"}}},
                       {"action": "continue", "items": {}})
        self.assertEqual(len(self.asked), 2)
        self.assertIn(("t", True), step.searches)
        self.assertEqual(step.left_ids, {"t"})

    def test_reessayer_avec_un_fichier_joint_ne_relance_pas_la_recherche(self):
        f = self.upload("facture.pdf")
        step = self.step([tx("t", 17.99, "2026-11-09")])
        self.run_steps([step], {"action": "continue", "items": {"t": {"choice": "retry", "files": [f]}}})
        self.assertEqual(len(self.asked), 1)
        self.assertEqual(self.attached, [("t", "facture.pdf")])
        self.assertEqual(step.left_ids, set())

    def test_arreter_publie_quand_meme_le_recap_des_sources(self):
        step = self.step([tx("t", 17.99, "2026-11-09")])
        with mock.patch.object(step, "finish", wraps=step.finish) as finish, self.assertRaises(sources.StopRequested):
            self.run_steps([step], {"action": "stop", "items": {}})
        finish.assert_called_once()

    def test_arreter_joint_les_fichiers_puis_leve_larret_avec_la_liste(self):
        f = self.upload("facture.pdf")
        step = self.step([tx("a", 17.99, "2026-11-09"), tx("b", 42.5, "2026-11-12", "Amazon"),
                          tx("c", 5.0, "2026-11-13")])
        with self.assertRaises(sources.StopRequested) as raised:
            self.run_steps([step], {"action": "stop", "items": {"c": {"files": [f]}, "b": {"choice": "retry"}}})
        self.assertEqual(self.attached, [("c", "facture.pdf")])
        self.assertEqual(raised.exception.missing, ["Bouygues 17,99 € du 09/11", "Bouygues 42,50 € du 12/11"])
        self.assertEqual(raised.exception.files_joined, 1)
        self.assertEqual(len(self.asked), 1)           # pas de nouvelle recherche malgré « Réessayer »
        self.assertEqual(step.searches, [("a", False), ("b", False), ("c", False)])


# --- F2 : dépôt d'un fichier côté serveur ------------------------------------

class Depot(unittest.TestCase):
    def setUp(self):
        self.manager = gui_launcher.ScriptManager()
        self.manager.new_upload_dir()
        self.addCleanup(self.manager.cleanup_uploads)
        self.manager.decision = {"id": "d1", "items": [{"id": "a", "choices": ["retry"]}]}
        patcher = mock.patch.object(gui_launcher, "manager", self.manager)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.client = gui_launcher.app.test_client()

    def post(self, name, data, decision_id="d1", transaction="a"):
        return self.client.post("/api/decision/file", content_type="multipart/form-data", data={
            "decision": decision_id, "transaction": transaction, "file": (io.BytesIO(data), name)})

    def test_pdf_jpg_png_acceptes_et_ranges_dans_le_dossier_de_session(self):
        for name, data in (("facture.pdf", PDF), ("photo.jpg", JPG), ("scan.jpeg", JPG), ("ticket.PNG", PNG)):
            response = self.post(name, data)
            self.assertEqual(response.status_code, 200, name)
            body = response.get_json()
            self.assertEqual((body["name"], body["size"]), (name, len(data)))
            stored = self.manager.files[body["fileId"]]["path"]
            self.assertTrue(stored.startswith(self.manager.upload_dir + os.sep))
            self.assertEqual(open(stored, "rb").read(), data)

    def test_refus_avec_le_message_de_la_spec(self):
        cases = [
            ("releve.docx", b"PK\x03\x04" + b"0" * 10, "« releve.docx » refusé : PDF, JPG ou PNG seulement."),
            ("scan.pdf", PDF + b"0" * (22 * 1024 * 1024), "« scan.pdf » refusé : 22 Mo, 15 Mo maximum."),
            ("vide.pdf", b"", "« vide.pdf » est vide."),
            ("photo.pdf", PNG, "« photo.pdf » refusé : le contenu n'est pas un vrai PDF."),
            ("fausse.png", PDF, "« fausse.png » refusé : le contenu n'est pas un vrai PNG."),
        ]
        for name, data, message in cases:
            response = self.post(name, data)
            self.assertEqual(response.status_code, 400, name)
            self.assertEqual(response.get_json()["error"], message)
        self.assertEqual(self.manager.files, {})

    def test_le_nom_du_client_ne_choisit_jamais_le_chemin(self):
        body = self.post("../../evil.pdf", PDF).get_json()
        stored = self.manager.files[body["fileId"]]["path"]
        self.assertEqual(os.path.basename(stored), "evil.pdf")
        self.assertTrue(os.path.realpath(stored).startswith(os.path.realpath(self.manager.upload_dir) + os.sep))

    def test_decision_ou_transaction_inconnue_refusee(self):
        self.assertEqual(self.post("a.pdf", PDF, decision_id="autre").status_code, 409)
        self.assertEqual(self.post("a.pdf", PDF, transaction="zzz").status_code, 400)

    def test_retirer_supprime_le_fichier(self):
        body = self.post("facture.pdf", PDF).get_json()
        stored = self.manager.files[body["fileId"]]["path"]
        self.assertTrue(os.path.exists(stored))
        self.assertEqual(self.client.delete("/api/decision/file/" + body["fileId"]).status_code, 200)
        self.assertFalse(os.path.exists(stored))
        self.assertEqual(self.client.delete("/api/decision/file/" + body["fileId"]).status_code, 404)

    def test_la_reponse_traduit_les_identifiants_en_chemins_et_transmet_larret(self):
        body = self.post("facture.pdf", PDF).get_json()
        process = mock.Mock()
        self.manager.process, self.manager.running = process, True
        response = self.client.post("/api/decision", json={
            "id": "d1", "action": "stop", "items": {"a": {"choice": None, "files": [body["fileId"]]}}})
        self.assertEqual(response.status_code, 200)
        line = process.stdin.write.call_args[0][0].strip()
        sent = json.loads(line[len(decision.ANSWER_PREFIX):])
        self.assertEqual(sent["action"], "stop")
        self.assertEqual(sent["items"]["a"]["files"], [self.manager.files[body["fileId"]]["path"]])

    def test_un_fichier_dune_autre_transaction_ou_inconnu_est_refuse(self):
        self.manager.decision = {"id": "d1", "items": [{"id": "a", "choices": ["retry"]}, {"id": "b", "choices": ["retry"]}]}
        body = self.post("facture.pdf", PDF).get_json()
        response = self.client.post("/api/decision", json={
            "id": "d1", "items": {"b": {"files": [body["fileId"]]}, "a": {"files": ["inconnu"]}}})
        self.assertEqual(response.status_code, 400)

    def test_retirer_refuse_apres_la_validation(self):
        body = self.post("facture.pdf", PDF).get_json()
        self.manager.decision = None                    # réponse envoyée : le script joint le fichier
        self.assertEqual(self.client.delete("/api/decision/file/" + body["fileId"]).status_code, 404)
        self.assertTrue(os.path.exists(self.manager.files[body["fileId"]]["path"]))

    def test_identifiants_non_texte_ignores_et_doublons_joints_une_fois(self):
        body = self.post("facture.pdf", PDF).get_json()
        process = mock.Mock()
        self.manager.process, self.manager.running = process, True
        response = self.client.post("/api/decision", json={
            "id": "d1", "items": {"a": {"files": [body["fileId"], body["fileId"], {"x": 1}]}}})
        self.assertEqual(response.status_code, 200)
        sent = json.loads(process.stdin.write.call_args[0][0].strip()[len(decision.ANSWER_PREFIX):])
        self.assertEqual(len(sent["items"]["a"]["files"]), 1)

    def test_nom_tres_long_raccourci_et_enregistre(self):
        response = self.post("x" * 300 + ".pdf", PDF)
        self.assertEqual(response.status_code, 200)
        name = response.get_json()["name"]
        self.assertTrue(name.endswith(".pdf"))
        self.assertLessEqual(len(name.encode("utf-8")), 200)

    def test_un_ancien_traitement_ne_supprime_pas_le_dossier_du_nouveau(self):
        old = self.manager.upload_dir
        new = self.manager.new_upload_dir()
        self.manager.cleanup_uploads(old)               # fin tardive de l'ancien fil
        self.assertTrue(os.path.isdir(new))
        self.assertEqual(self.manager.upload_dir, new)

    def test_dossier_supprime_en_fin_de_traitement(self):
        directory = self.manager.upload_dir
        self.post("facture.pdf", PDF)
        self.manager.cleanup_uploads()
        self.assertFalse(os.path.exists(directory))
        self.assertEqual(self.manager.files, {})


# --- F4 : zip ----------------------------------------------------------------

class Zip(WithUploads):
    def setUp(self):
        super().setUp()
        self.work = tempfile.mkdtemp(prefix="test-zip-")
        self.addCleanup(shutil.rmtree, self.work, True)
        # Pas de confidential.json en CI : identifiants Qonto factices pendant tout le test.
        for name, value in (("getOrganisation", "org"), ("getSecretKey", "key"), ("getSlug", "slug"), ("getIban", "")):
            patcher = mock.patch("extInfoAccess." + name, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def client(self, transactions):
        with mock.patch("extInfoAccess.getOrganisation", return_value="org"), \
                mock.patch("extInfoAccess.getSecretKey", return_value="key"):
            client = qonto.Qonto("https://example.test/v2/", os.path.join(self.work, "zip"),
                                 __import__("datetime").datetime(2026, 11, 30), "adn-dev")
        client.getTransaction = lambda: transactions
        return client

    def qonto_transaction(self, attachments):
        transaction = tx("t1", 17.99, "2026-11-09")
        transaction.update(transaction_id="abc-1234", note="", attachment_ids=attachments)
        return transaction

    def test_compteur_trois_justificatifs_donnent_trois_noms_distincts(self):
        client = self.client([self.qonto_transaction(["a1", "a2", "a3"])])
        response = mock.Mock(content=PDF)
        with mock.patch.object(client, "getTransactionAttachment", return_value=("http://x", "pdf")), \
                mock.patch("requests.get", return_value=response), mock.patch("sys.stdout", io.StringIO()):
            client.receiveTransactionAttachment()
        names = sorted(os.listdir(os.path.join(self.work, "zip_justificatifs")))
        self.assertEqual(len(names), 3)
        self.assertEqual(len(set(names)), 3)

    def test_qonto_en_retard_le_fichier_depose_est_copie_dans_le_zip_avec_un_warning(self):
        client = self.client([self.qonto_transaction([])])
        first, second = self.upload("a.pdf"), self.upload("b.png", PNG)
        client.uploaded = {"t1": [first, second]}
        with mock.patch("sys.stdout", io.StringIO()):
            client.receiveTransactionAttachment()
        names = sorted(os.listdir(os.path.join(self.work, "zip_justificatifs")))
        self.assertEqual(len(names), 2)
        self.assertTrue(names[0].endswith(".pdf") or names[1].endswith(".pdf"))
        self.assertTrue(any(n.endswith(".png") for n in names))
        self.assertTrue(any("Justificatif joint, pas encore visible sur Qonto" in w for w in client.report.warnings))

    def test_facture_jointe_automatiquement_entre_dans_le_filet_du_zip(self):
        """Bouygues 11/2026 : jointe par l'étape, pas encore renvoyée par Qonto au moment du zip."""
        client = self.client([self.qonto_transaction([])])
        invoice = self.upload("Bouyguestelecom_Facture_20261027.pdf")

        def run_steps(_society, _period, steps):
            self.assertTrue(steps[1].attach(self.qonto_transaction([]), invoice, os.path.basename(invoice)))
            steps[1].attach(self.qonto_transaction([]), invoice, os.path.basename(invoice))
        with mock.patch("sources.fetch_transactions", return_value=[]), \
                mock.patch("sources.run_steps", run_steps), \
                mock.patch.object(client, "addAttachment", return_value=True):
            client.addSourceAttachments()
        self.assertEqual(client.uploaded, {"t1": [invoice]})
        with mock.patch("sys.stdout", io.StringIO()):
            client.receiveTransactionAttachment()
        self.assertEqual(len(os.listdir(os.path.join(self.work, "zip_justificatifs"))), 1)
        self.assertFalse(any("ajouter à la main" in w for w in client.report.warnings))

    def test_fichier_deja_visible_sur_qonto_pas_de_copie_locale_ni_warning(self):
        client = self.client([self.qonto_transaction(["a1"])])
        client.uploaded = {"t1": [self.upload("a.pdf")]}
        with mock.patch.object(client, "getTransactionAttachment", return_value=("http://x", "pdf")), \
                mock.patch.object(client, "attachmentNames", return_value=["a.pdf"]), \
                mock.patch("requests.get", return_value=mock.Mock(content=PDF)), mock.patch("sys.stdout", io.StringIO()):
            client.receiveTransactionAttachment()
        self.assertEqual(len(os.listdir(os.path.join(self.work, "zip_justificatifs"))), 1)
        self.assertEqual(client.report.warnings, [])

    def test_qonto_ne_montre_quune_partie_le_reste_est_copie_a_la_suite(self):
        client = self.client([self.qonto_transaction(["a1"])])
        client.uploaded = {"t1": [self.upload("a.pdf"), self.upload("b.pdf")]}
        with mock.patch.object(client, "getTransactionAttachment", return_value=("http://x", "pdf")), \
                mock.patch.object(client, "attachmentNames", return_value=["facture_trouvee.pdf", "a.pdf"]), \
                mock.patch("requests.get", return_value=mock.Mock(content=PDF)), mock.patch("sys.stdout", io.StringIO()):
            client.receiveTransactionAttachment()
        names = sorted(os.listdir(os.path.join(self.work, "zip_justificatifs")))
        self.assertEqual(len(names), 2)                 # 1 venu de Qonto + b.pdf copié, sans écrasement
        self.assertTrue(any("pas encore visible sur Qonto" in w for w in client.report.warnings))


# --- F3 : arrêt dans le script -----------------------------------------------

class Arret(unittest.TestCase):
    def statuses(self, text):
        return {json.loads(line[len(status.STATUS_PREFIX):])["society"]: json.loads(line[len(status.STATUS_PREFIX):])
                for line in text.splitlines() if line.startswith(status.STATUS_PREFIX)}

    def test_processSociety_arret_en_erreur_sans_zip(self):
        class Fake:
            report = status.Report("adn-dev")

            def downloadStatement(self, directory):
                return ["releve.pdf"], ""

            def run(self):
                raise sources.StopRequested("adn-dev", ["Bouygues 17,99 € du 09/11", "Amazon 42,50 € du 12/11"], 2)

        out = io.StringIO()
        with mock.patch.object(gta, "buildQonto", return_value=Fake()), mock.patch("sys.stdout", out), \
                mock.patch("shutil.make_archive") as archive:
            with self.assertRaises(sources.StopRequested) as raised:
                gta.processSociety(gta.Society.ADN_DEV, gta.datetime(2026, 11, 30), False)
        archive.assert_not_called()
        report = raised.exception.report
        self.assertEqual(report.level, status.Level.ERROR)
        self.assertEqual(report.errors, [
            "Arrêté à ta demande — il manque : Bouygues 17,99 € du 09/11, Amazon 42,50 € du 12/11"
            " (2 fichier(s) joint(s) sur Qonto avant l'arrêt)"])

    def test_main_les_societes_suivantes_sont_en_erreur_et_le_script_se_termine_proprement(self):
        calls = []

        def process(society, month, interactive):
            calls.append(society)
            report = status.Report(society)
            if society == gta.Society.ADN_DEV:
                stop = sources.StopRequested("adn-dev", ["Bouygues 17,99 € du 09/11"])
                report.error("Arrêté à ta demande", "il manque : Bouygues 17,99 € du 09/11")
                stop.report = report
                raise stop
            return report

        out = io.StringIO()
        with mock.patch.object(gta, "processSociety", process), mock.patch("amazon.close_browser"), \
                mock.patch("telecom.close_browsers"), mock.patch("sys.stdout", out):
            result = gta.main(["--noGui", "--month", "2026_10"])
        self.assertIsNone(result)                         # code de sortie 0
        self.assertEqual(calls, [gta.Society.ADN_DEV])
        states = self.statuses(out.getvalue())
        self.assertEqual(states["adn-dev"]["level"], status.Level.ERROR)
        self.assertEqual(states["adn-dev"]["messages"], ["Arrêté à ta demande — il manque : Bouygues 17,99 € du 09/11"])
        for society in ("adn-group", "solio"):
            self.assertEqual(states[society]["level"], status.Level.ERROR)
            self.assertEqual(states[society]["messages"], ["Non traitée : arrêt demandé sur ADN-Dev"])
        self.assertIn("DONE", out.getvalue())


if __name__ == "__main__":
    unittest.main()
