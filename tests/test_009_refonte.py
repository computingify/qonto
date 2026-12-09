"""Spec 009 — refonte visuelle : mode « Joindre les justificatifs », sociétés au choix,
compteurs structurés, transactions laissées et jointure après coup. Qonto, les sites et le script sont simulés."""

import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from datetime import date, datetime
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import decision  # noqa: E402
import getTransactionAttachments as gta  # noqa: E402
import gui_launcher  # noqa: E402
import qonto  # noqa: E402
import sources  # noqa: E402
import status  # noqa: E402

PDF = b"%PDF-1.4\n%fake\n"


def tx(id, amount=17.99, day_="2026-11-09", label="Bouygues  Telecom"):
    return {"id": id, "amount": amount, "reference": "ref", "label": label, "side": "debit",
            "clean_counterparty_name": label, "currency": "EUR",
            "settled_at": day_ + "T10:00:00.000Z", "emitted_at": day_ + "T06:00:00.000Z",
            "attachment_ids": []}


class FakeStep(sources.Step):
    source = "Bouygues"

    def select(self, transactions):
        return transactions, []

    def find(self, transaction, refresh=False):
        return {"kind": "none"}

    def decision_item(self, transaction, found):
        return {"id": transaction["id"], "choices": [decision.RETRY], "amount": "17,99 €", "date": "09/11/2026"}

    def link(self, transaction, found):
        return "lien"


def lines(text, prefix):
    return [json.loads(line[len(prefix):]) for line in text.splitlines() if line.startswith(prefix)]


# --- F2 : compteurs ------------------------------------------------------------

class Compteurs(unittest.TestCase):
    def test_summary_ajoute_les_compteurs_et_garde_le_texte(self):
        out = io.StringIO()
        decision.summary("adn-dev", "3 jointe(s) · 1 sans justificatif", out, joined=3, partial=1, left=1, pending=2)
        payload = lines(out.getvalue(), decision.AMAZON_PREFIX)[0]
        self.assertEqual(payload, {"society": "adn-dev", "source": "Amazon", "text": "3 jointe(s) · 1 sans justificatif",
                                   "joined": 3, "partial": 1, "left": 1, "pending": 2, "already": 0})

    def test_summary_sans_compteurs_les_envoie_a_zero(self):
        out = io.StringIO()
        decision.summary("solio", "texte", out)
        payload = lines(out.getvalue(), decision.AMAZON_PREFIX)[0]
        self.assertEqual((payload["joined"], payload["partial"], payload["left"], payload["pending"], payload["already"]),
                         (0, 0, 0, 0, 0))
        self.assertEqual(payload["text"], "texte")

    def test_step_finish_et_pending_summary_passent_les_compteurs(self):
        step = FakeStep("adn-dev", 2026, 11, lambda *a: True, status.Report("adn-dev"))
        step.joined, step.partial = 4, 1
        step.left_ids = {"a", "b"}
        out = io.StringIO()
        with mock.patch("sys.stdout", out):
            step.pending_summary(3)
            step.finish()
        first, last = lines(out.getvalue(), decision.AMAZON_PREFIX)
        self.assertEqual((first["joined"], first["partial"], first["left"], first["pending"]), (4, 1, 2, 3))
        self.assertEqual((last["joined"], last["partial"], last["left"], last["pending"]), (4, 1, 2, 0))
        self.assertEqual(last["text"], "4 jointe(s) dont 1 partielle(s) · 2 sans justificatif")


# --- F4 : @@LEFT -----------------------------------------------------------------

class Laisses(unittest.TestCase):
    def client(self):
        with mock.patch("extInfoAccess.getOrganisation", return_value="org"), \
                mock.patch("extInfoAccess.getSecretKey", return_value="key"):
            return qonto.Qonto("https://example.test/v2/", "tmp-test", datetime(2026, 11, 30), "adn-dev")

    def run_with(self, run_steps):
        client, out = self.client(), io.StringIO()
        with mock.patch("sources.fetch_transactions", return_value=[]), mock.patch("sources.run_steps", run_steps), \
                mock.patch("sys.stdout", out):
            try:
                client.addSourceAttachments()
            except sources.StopRequested:
                pass
        return lines(out.getvalue(), decision.LEFT_PREFIX)

    def test_run_steps_garde_l_element_de_decision_des_transactions_laissees(self):
        step = FakeStep("adn-dev", 2026, 11, lambda *a: True, status.Report("adn-dev"), transactions=[tx("t1"), tx("t2")])
        answer = {"action": decision.CONTINUE, "items": {"t1": {"choice": None, "files": []}, "t2": {"choice": None, "files": []}}}
        with mock.patch("sys.stdout", io.StringIO()):
            sources.run_steps("adn-dev", "novembre 2026", [step], lambda *a: answer)
        self.assertEqual(sorted(step.left_items), ["t1", "t2"])
        self.assertEqual(step.left_items["t1"]["source"], "Bouygues")
        self.assertEqual(step.left_items["t1"]["id"], "t1")

    def test_left_emis_a_la_fin_de_la_societe(self):
        def run_steps(society, period, steps):
            steps[0].left_ids.add("t1")
            steps[0].left_items["t1"] = {"id": "t1", "source": "Amazon", "amount": "12,99 €", "date": "18/11/2026"}
            return steps
        emitted = self.run_with(run_steps)
        self.assertEqual(len(emitted), 1)
        self.assertEqual(emitted[0]["society"], "adn-dev")
        self.assertEqual(emitted[0]["period"], "novembre 2026")
        self.assertEqual([item["id"] for item in emitted[0]["items"]], ["t1"])

    def test_left_emis_aussi_apres_arreter_ici(self):
        def run_steps(society, period, steps):
            steps[1].left_ids.add("t9")
            steps[1].left_items["t9"] = {"id": "t9", "source": "Bouygues", "amount": "17,99 €", "date": "09/11/2026"}
            raise sources.StopRequested("adn-dev", ["Bouygues 17,99 € du 09/11"])
        emitted = self.run_with(run_steps)
        self.assertEqual([item["id"] for item in emitted[0]["items"]], ["t9"])

    def test_arreter_ici_via_run_steps_laisse_les_transactions_non_resolues(self):
        step = FakeStep("adn-dev", 2026, 11, lambda *a: True, status.Report("adn-dev"), transactions=[tx("t1")])
        answer = {"action": decision.STOP, "items": {"t1": {"choice": decision.RETRY, "files": []}}}
        with mock.patch("sys.stdout", io.StringIO()), self.assertRaises(sources.StopRequested):
            sources.run_steps("adn-dev", "novembre 2026", [step], lambda *a: answer)
        self.assertEqual(list(step.left_items), ["t1"])

    def test_arret_pendant_une_decision_laisse_ses_transactions(self):
        # « Arrêter » (SIGTERM → SystemExit) pendant que la carte attend : ses transactions restent à joindre.
        step = FakeStep("adn-dev", 2026, 11, lambda *a: True, status.Report("adn-dev"), transactions=[tx("t1")])

        def ask(*_args):
            raise SystemExit(143)
        with mock.patch("sys.stdout", io.StringIO()), self.assertRaises(SystemExit):
            sources.run_steps("adn-dev", "novembre 2026", [step], ask)
        self.assertEqual(list(step.asking), ["t1"])

        def run_steps(society, period, steps):
            steps[0].asking["t1"] = {"id": "t1", "source": "Amazon", "amount": "12,99 €", "date": "18/11/2026"}
            raise SystemExit(143)
        client, out = self.client(), io.StringIO()
        with mock.patch("sources.fetch_transactions", return_value=[]), mock.patch("sources.run_steps", run_steps), \
                mock.patch("sys.stdout", out), self.assertRaises(SystemExit):
            client.addSourceAttachments()
        self.assertEqual([item["id"] for item in lines(out.getvalue(), decision.LEFT_PREFIX)[0]["items"]], ["t1"])

    def test_left_vide_quand_tout_est_joint(self):
        emitted = self.run_with(lambda society, period, steps: steps)
        self.assertEqual(emitted[0]["items"], [])


# --- F1 / R6 : le script -----------------------------------------------------------

class Script(unittest.TestCase):
    def fake(self, stop_on=None):
        client = mock.MagicMock()
        client.report = status.Report("adn-dev")
        if stop_on:
            client.addSourceAttachments.side_effect = sources.StopRequested("adn-dev", ["Bouygues 17,99 € du 09/11"])
        return client

    def main(self, argv, clients=None):
        clients = clients or []
        built = []

        def build(dirName, month, society):
            client = clients.pop(0) if clients else self.fake()
            built.append((society, client))
            return client
        out = io.StringIO()
        with mock.patch.object(gta, "buildQonto", build), mock.patch("boursedirect.download_statements") as bourse, \
                mock.patch("shutil.make_archive") as archive, mock.patch("amazon.close_browser"), \
                mock.patch("telecom.close_browsers"), mock.patch("shutil.copy") as copy, \
                mock.patch.object(gta, "openFileExplorer"), mock.patch("sys.stdout", out):
            gta.main(argv)
        self.out = out.getvalue()
        return built, bourse, archive, copy

    def statuses(self):
        found = {}
        for payload in lines(self.out, status.STATUS_PREFIX):
            found[payload["society"]] = payload
        return found

    def test_attachments_only_appelle_seulement_les_justificatifs_de_chaque_societe(self):
        built, bourse, archive, copy = self.main(["--noGui", "--attachments-only", "--month", "2026_10"])
        self.assertEqual([society for society, _ in built], list(gta.Society))
        for _, client in built:
            names = [call[0] for call in client.method_calls]
            self.assertEqual(names, ["addMissingAttachment", "addSourceAttachments"])
        bourse.assert_not_called()
        archive.assert_not_called()
        copy.assert_not_called()
        for state in self.statuses().values():
            self.assertEqual(state["level"], status.Level.OK)

    def test_attachments_only_ne_telecharge_pas_de_releve_ni_ne_balaie_les_pieces(self):
        built, _, _, _ = self.main(["--noGui", "--attachments-only", "--month", "2026_10"])
        for _, client in built:
            client.downloadStatement.assert_not_called()
            client.receiveTransactionAttachment.assert_not_called()
            client.run.assert_not_called()

    def test_attachments_only_stop_arrete_les_societes_suivantes(self):
        built, _, archive, _ = self.main(["--noGui", "--attachments-only", "--month", "2026_10"],
                                         clients=[self.fake(stop_on=True)])
        self.assertEqual(len(built), 1)
        states = self.statuses()
        self.assertEqual(states["adn-dev"]["level"], status.Level.ERROR)
        self.assertTrue(states["adn-dev"]["messages"][0].startswith("Arrêté à ta demande"))
        for society in ("adn-group", "solio"):
            self.assertEqual(states[society]["messages"], ["Non traitée : arrêt demandé sur ADN-Dev"])
        archive.assert_not_called()

    def test_attachments_only_orange_si_des_transactions_restent(self):
        client = self.fake()
        client.report.warning("Transaction Amazon sans justificatif", "12,99 € le 18/11/2026")
        self.main(["--noGui", "--attachments-only", "--month", "2026_10", "--societies", "adn-dev"], clients=[client])
        self.assertEqual(self.statuses()["adn-dev"]["level"], status.Level.WARN)

    def test_mois_en_cours_refuse_en_complet_et_permis_en_justificatifs_seulement(self):
        today = datetime(2026, 12, 9)
        self.assertIn("Impossible de générer", gta.parseMonthArg(["--month", "2026_12"], today)[1])
        self.assertIsNone(gta.parseMonthArg(["--month", "2026_12"], today, allowCurrent=True)[1])
        self.assertIn("pas commencé", gta.parseMonthArg(["--month", "2027_01"], today, allowCurrent=True)[1])

    def test_mois_en_cours_en_complet_ne_lance_aucune_societe(self):
        month = datetime.now().strftime("%Y_%m")
        built, *_ = self.main(["--noGui", "--month", month])
        self.assertEqual(built, [])
        self.assertEqual(self.statuses()["_global_"]["level"], status.Level.ERROR)

    def test_societies_seules_les_societes_demandees_sont_traitees(self):
        built, *_ = self.main(["--noGui", "--attachments-only", "--month", "2026_10", "--societies", "solio,adn-dev"])
        self.assertEqual([society for society, _ in built], [gta.Society.ADN_DEV, gta.Society.SOLIO])
        states = self.statuses()
        self.assertEqual(states["adn-group"]["level"], status.Level.SKIPPED)
        self.assertEqual(states["adn-group"]["messages"], [])

    def test_societies_inconnue_refusee_sans_rien_traiter(self):
        built, *_ = self.main(["--noGui", "--attachments-only", "--month", "2026_10", "--societies", "adn-dev,acme"])
        self.assertEqual(built, [])
        self.assertEqual(self.statuses()["_global_"]["messages"], ["Société inconnue : acme"])

    def test_societies_vide_refusee(self):
        self.assertEqual(gta.parseSocietiesArg(["--societies", ""])[1], "Aucune société sélectionnée")
        self.assertEqual(gta.parseSocietiesArg([]), (list(gta.Society), None))

    def test_mode_complet_inchange_appelle_le_releve_et_le_zip(self):
        client = self.fake()
        client.downloadStatement.return_value = (["releve.pdf"], "")
        client.run.return_value = status.Report("adn-dev")
        with mock.patch("os.path.isdir", return_value=False):
            self.main(["--noGui", "--month", "2026_10", "--societies", "adn-dev"], clients=[client])
        client.downloadStatement.assert_called_once()
        client.run.assert_called_once()
        client.addMissingAttachment.assert_not_called()


# --- F4 : --attach -----------------------------------------------------------------

class Joindre(unittest.TestCase):
    def setUp(self):
        self.uploads = tempfile.mkdtemp(prefix="test-after-")
        self.addCleanup(shutil.rmtree, self.uploads, True)
        patcher = mock.patch.dict(os.environ, {decision.UPLOAD_DIR_ENV: self.uploads})
        patcher.start()
        self.addCleanup(patcher.stop)

    def file(self, name):
        path = os.path.join(self.uploads, name)
        with open(path, "wb") as handle:
            handle.write(PDF)
        return path

    def run_attach(self, wanted, accept=lambda tid, path: True):
        job = os.path.join(self.uploads, "job.json")
        with open(job, "w") as handle:
            json.dump(wanted, handle)
        client = mock.MagicMock()
        client.report = status.Report("adn-dev")
        calls = []

        def add(transactionId, path, name, label):
            calls.append((transactionId, os.path.basename(path), name))
            if not accept(transactionId, path):
                client.report.errors.append("Envoi du justificatif vers Qonto refusé — adn-dev (HTTP 422)")
                return False
            return True
        client.addAttachment.side_effect = add
        out = io.StringIO()
        with mock.patch.object(gta, "buildQonto", return_value=client), mock.patch("sys.stdout", out):
            code = gta.main(["--noGui", "--attach", "adn-dev", job])
        return code, calls, lines(out.getvalue(), "@@ATTACHED|")[0]

    def test_attach_appelle_addAttachment_pour_chaque_chemin(self):
        a, b, c = self.file("a.pdf"), self.file("b.pdf"), self.file("c.pdf")
        code, calls, result = self.run_attach({"t1": [a, b], "t2": [c]})
        self.assertEqual(code, 0)
        self.assertEqual(calls, [("t1", "a.pdf", "a.pdf"), ("t1", "b.pdf", "b.pdf"), ("t2", "c.pdf", "c.pdf")])
        self.assertEqual(result, {"ok": ["t1", "t2"], "failed": {}})

    def test_attach_un_echec_qonto_est_remonte(self):
        a, b = self.file("a.pdf"), self.file("b.pdf")
        code, calls, result = self.run_attach({"t1": [a], "t2": [b]}, accept=lambda tid, path: tid != "t2")
        self.assertEqual(code, 1)
        self.assertEqual(result["ok"], ["t1"])
        self.assertIn("HTTP 422", result["failed"]["t2"])

    def test_attach_panne_reseau_les_suivants_sont_tentes_et_le_resultat_publie(self):
        a, b, c = self.file("a.pdf"), self.file("b.pdf"), self.file("c.pdf")
        job = os.path.join(self.uploads, "job.json")
        with open(job, "w") as handle:
            json.dump({"t1": [a, b], "t2": [c]}, handle)
        client = mock.MagicMock()
        client.report = status.Report("adn-dev")

        def add(transactionId, path, name, label):
            if name == "b.pdf":
                raise ConnectionError("réseau coupé")
            return True
        client.addAttachment.side_effect = add
        out = io.StringIO()
        with mock.patch.object(gta, "buildQonto", return_value=client), mock.patch("sys.stdout", out):
            code = gta.main(["--noGui", "--attach", "adn-dev", job])
        self.assertEqual(code, 1)
        result = lines(out.getvalue(), "@@ATTACHED|")[0]
        self.assertEqual(result["ok"], ["t2"])
        self.assertIn("b.pdf", result["failed"]["t1"])
        # a.pdf est parti : publié fichier par fichier, il ne sera jamais renvoyé.
        sent = [entry["path"] for entry in lines(out.getvalue(), gta.ATTACHED_FILE_PREFIX)]
        self.assertEqual(sent, [a, c])

    def test_attach_refuse_un_chemin_hors_du_dossier_des_fichiers_deposes(self):
        outside = os.path.join(tempfile.gettempdir(), "hors-dossier.pdf")
        with open(outside, "wb") as handle:
            handle.write(PDF)
        self.addCleanup(os.remove, outside)
        code, calls, result = self.run_attach({"t1": [outside]})
        self.assertEqual((code, calls), (1, []))
        self.assertIn("t1", result["failed"])


# --- Lanceur -----------------------------------------------------------------------

class Lanceur(unittest.TestCase):
    def setUp(self):
        self.manager = gui_launcher.ScriptManager()
        self.addCleanup(self.manager.cleanup_uploads)
        self.addCleanup(self.manager.cleanup_after)
        patcher = mock.patch.object(gui_launcher, "manager", self.manager)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.client = gui_launcher.app.test_client()
        self.past = f"{date.today().year - 1}_01"
        self.current = date.today().strftime("%Y_%m")

    def start(self, **body):
        with mock.patch.object(self.manager, "start") as start:
            response = self.client.post("/api/start", json=dict({"month": self.past}, **body))
        return response, start

    # -- /api/start
    def test_mode_inconnu_refuse(self):
        response, start = self.start(mode="turbo")
        self.assertEqual(response.status_code, 400)
        start.assert_not_called()

    def test_mode_par_defaut_complet_sans_nouvel_argument(self):
        response, start = self.start()
        self.assertEqual(response.status_code, 200)
        start.assert_called_once_with(auto_mode=False, month=self.past)

    def test_mode_et_societes_transmis(self):
        response, start = self.start(mode="attachments", societies=["solio", "adn-dev"])
        self.assertEqual(response.status_code, 200)
        start.assert_called_once_with(auto_mode=False, month=self.past, mode="attachments", societies=["adn-dev", "solio"])

    def test_societe_inconnue_ou_liste_vide_refusees(self):
        for societies in (["adn-dev", "acme"], [], "solio", [3]):
            response, start = self.start(societies=societies)
            self.assertEqual(response.status_code, 400, societies)
            start.assert_not_called()

    def test_mois_en_cours_refuse_en_complet(self):
        response, start = self.start(month=self.current, mode="full")
        self.assertEqual(response.status_code, 400)
        start.assert_not_called()

    def test_mois_en_cours_permis_en_justificatifs_seulement(self):
        response, start = self.start(month=self.current, mode="attachments")
        self.assertEqual(response.status_code, 200)
        start.assert_called_once()

    def test_mois_a_venir_refuse_meme_en_justificatifs_seulement(self):
        future = f"{date.today().year + 1}_01"
        response, start = self.start(month=future, mode="attachments")
        self.assertEqual(response.status_code, 400)
        start.assert_not_called()

    def test_ligne_de_commande_du_script(self):
        self.manager.mode, self.manager.societies, self.manager.month = "attachments", ["adn-dev", "solio"], self.past
        process = mock.MagicMock()
        process.poll.return_value = 0
        process.stdout = io.StringIO("")
        with mock.patch("subprocess.Popen", return_value=process) as popen:
            self.manager.running = True
            self.manager._run()
        argv = popen.call_args[0][0]
        self.assertIn("--attachments-only", argv)
        self.assertEqual(argv[argv.index("--societies") + 1], "adn-dev,solio")
        self.assertEqual(argv[argv.index("--month") + 1], self.past)

    def test_ligne_de_commande_du_mode_complet_sans_options_en_plus(self):
        self.manager.mode, self.manager.societies, self.manager.month = "full", None, self.past
        process = mock.MagicMock()
        process.poll.return_value = 0
        process.stdout = io.StringIO("")
        with mock.patch("subprocess.Popen", return_value=process) as popen:
            self.manager.running = True
            self.manager._run()
        argv = popen.call_args[0][0]
        self.assertNotIn("--attachments-only", argv)
        self.assertNotIn("--societies", argv)

    # -- @@LEFT et /api/logs
    def left_line(self, society="adn-dev", ids=("t1", "t2")):
        items = [{"id": i, "source": "Amazon", "amount": "12,99 €", "date": "18/11/2026", "cause": "x", "choices": ["retry"]} for i in ids]
        return decision.LEFT_PREFIX + json.dumps({"society": society, "period": "novembre 2026", "items": items})

    def test_left_stocke_et_expose_dans_api_logs(self):
        self.assertTrue(self.manager._consume(self.left_line()))
        body = self.client.get("/api/logs").get_json()
        self.assertEqual(body["left"]["adn-dev"]["period"], "novembre 2026")
        self.assertEqual([item["id"] for item in body["left"]["adn-dev"]["items"]], ["t1", "t2"])

    def test_compteurs_exposes_et_texte_conserve(self):
        line = decision.AMAZON_PREFIX + json.dumps({"society": "adn-dev", "source": "Amazon", "text": "2 jointe(s)",
                                                     "joined": 2, "partial": 0, "left": 1, "pending": 0})
        self.manager._consume(line)
        body = self.client.get("/api/logs").get_json()
        self.assertEqual(body["amazon"]["adn-dev"], "2 jointe(s)")
        self.assertEqual(body["sources"]["adn-dev"]["Amazon"], "2 jointe(s)")
        self.assertEqual(body["counts"]["adn-dev"]["Amazon"]["left"], 1)

    def test_les_manquants_sont_vides_au_lancement_suivant(self):
        self.manager._consume(self.left_line())
        with mock.patch.object(self.manager, "_run"):
            self.manager.start(month=self.past)
        self.assertEqual(self.client.get("/api/logs").get_json()["left"], {})

    # -- dépôt et /api/attach
    def upload(self, name="facture.pdf", society="adn-dev", transaction="t1", data=PDF):
        return self.client.post("/api/decision/file", content_type="multipart/form-data", data={
            "decision": "left-" + society, "transaction": transaction, "file": (io.BytesIO(data), name)})

    def test_depot_apres_coup_hors_traitement_dans_un_dossier_dedie(self):
        self.manager._consume(self.left_line())
        response = self.upload()
        self.assertEqual(response.status_code, 200)
        stored = self.manager.files[response.get_json()["fileId"]]["path"]
        self.assertTrue(stored.startswith(self.manager.after_dir + os.sep))
        self.assertIsNone(self.manager.upload_dir)

    def test_depot_apres_coup_memes_controles_que_la_spec_003(self):
        self.manager._consume(self.left_line())
        self.assertIn("PDF, JPG ou PNG seulement", self.upload("notes.docx", data=b"PK\x03\x04").get_json()["error"])
        self.assertEqual(self.upload("a.pdf").status_code, 200)
        self.assertIn("déjà déposé", self.upload("a.pdf").get_json()["error"])

    def test_depot_apres_coup_refuse_pendant_un_traitement_ou_pour_une_transaction_inconnue(self):
        self.manager._consume(self.left_line())
        self.assertEqual(self.upload(transaction="inconnue").status_code, 400)
        self.assertEqual(self.upload(society="solio").status_code, 400)
        self.manager.running = True
        self.assertEqual(self.upload().status_code, 409)

    def test_retrait_d_un_fichier_apres_coup(self):
        self.manager._consume(self.left_line())
        file_id = self.upload().get_json()["fileId"]
        self.assertEqual(self.client.delete("/api/decision/file/" + file_id).status_code, 200)
        self.assertNotIn(file_id, self.manager.files)

    def test_dossier_apres_coup_nettoye_au_lancement_et_a_l_arret_de_l_application(self):
        self.manager._consume(self.left_line())
        self.upload()
        folder = self.manager.after_dir
        with mock.patch.object(self.manager, "_run"):
            self.manager.start(month=self.past)
        self.assertFalse(os.path.exists(folder))
        self.assertEqual(self.manager.files, {})
        self.manager.running = False
        self.manager._consume(self.left_line())
        self.upload()
        folder = self.manager.after_dir
        with mock.patch("os._exit"), mock.patch("threading.Timer"):
            self.client.post("/api/quit")
        self.assertFalse(os.path.exists(folder))

    def test_fin_de_traitement_ne_supprime_pas_les_fichiers_apres_coup(self):
        self.manager._consume(self.left_line())
        file_id = self.upload().get_json()["fileId"]
        self.manager.new_upload_dir()
        self.manager.cleanup_uploads()
        self.assertIn(file_id, self.manager.files)

    def attach(self, society="adn-dev", items=None):
        return self.client.post("/api/attach", json={"society": society, "items": items})

    def test_attach_refuse_pendant_un_traitement(self):
        self.manager._consume(self.left_line())
        file_id = self.upload().get_json()["fileId"]
        self.manager.running = True
        self.assertEqual(self.attach(items={"t1": [file_id]}).status_code, 409)

    def test_attach_refuse_une_transaction_absente_des_manquants(self):
        self.manager._consume(self.left_line())
        file_id = self.upload().get_json()["fileId"]
        response = self.attach(items={"t9": [file_id]})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(len(self.manager.get_left()["adn-dev"]["items"]), 2)

    def test_attach_refuse_un_fichier_inconnu_ou_d_une_autre_transaction(self):
        self.manager._consume(self.left_line())
        file_id = self.upload(transaction="t1").get_json()["fileId"]
        self.assertEqual(self.attach(items={"t1": ["inconnu"]}).status_code, 400)
        self.assertEqual(self.attach(items={"t2": [file_id]}).status_code, 400)
        self.assertEqual(self.attach(society="solio", items={"t1": [file_id]}).status_code, 400)
        self.assertEqual(self.attach(items={}).status_code, 400)

    def test_attach_succes_lance_le_script_et_retire_la_transaction_des_manquants(self):
        self.manager._consume(self.left_line())
        file_id = self.upload(name="f.pdf").get_json()["fileId"]
        path = self.manager.files[file_id]["path"]
        done = mock.Mock(stdout='bruit\n@@ATTACHED|{"ok": ["t1"], "failed": {}}\n', returncode=0)
        with mock.patch("subprocess.run", return_value=done) as run:
            response = self.attach(items={"t1": [file_id]})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["ok"], ["t1"])
        argv = run.call_args[0][0]
        self.assertEqual(argv[argv.index("--attach") + 1], "adn-dev")
        with open(argv[argv.index("--attach") + 2]) as handle:
            self.assertEqual(json.load(handle), {"t1": [path]})
        self.assertEqual(run.call_args[1]["env"][decision.UPLOAD_DIR_ENV], self.manager.after_dir)
        self.assertEqual([item["id"] for item in self.manager.get_left()["adn-dev"]["items"]], ["t2"])
        self.assertNotIn(file_id, self.manager.files)
        self.assertTrue(any("justifiée" in line for line in self.manager.get_logs()))

    def test_attach_echec_qonto_rien_n_est_retire_et_le_message_remonte(self):
        self.manager._consume(self.left_line())
        file_id = self.upload().get_json()["fileId"]
        done = mock.Mock(stdout='@@ATTACHED|{"ok": [], "failed": {"t1": "Envoi du justificatif vers Qonto refusé — adn-dev (HTTP 422)"}}\n', returncode=1)
        with mock.patch("subprocess.run", return_value=done):
            response = self.attach(items={"t1": [file_id]})
        self.assertEqual(response.status_code, 502)
        self.assertIn("HTTP 422", response.get_json()["error"])
        self.assertEqual(len(self.manager.get_left()["adn-dev"]["items"]), 2)
        self.assertIn(file_id, self.manager.files)

    def test_attach_partiel_retire_les_fichiers_deja_joints(self):
        self.manager._consume(self.left_line())
        first = self.upload(name="a.pdf").get_json()["fileId"]
        second = self.upload(name="b.pdf").get_json()["fileId"]
        path = self.manager.files[first]["path"]
        out = ('@@ATTACHED_FILE|' + json.dumps({"transaction": "t1", "path": path}) + "\n"
               '@@ATTACHED|{"ok": [], "failed": {"t1": "Envoi de « b.pdf » refusé par Qonto"}}\n')
        with mock.patch("subprocess.run", return_value=mock.Mock(stdout=out, returncode=1)):
            response = self.attach(items={"t1": [first, second]})
        self.assertEqual(response.status_code, 502)
        self.assertEqual(response.get_json()["joinedFiles"], [first])
        self.assertNotIn(first, self.manager.files)
        self.assertIn(second, self.manager.files)
        self.assertEqual(len(self.manager.get_left()["adn-dev"]["items"]), 2)

    def test_attach_delai_depasse_garde_ce_qui_est_parti(self):
        self.manager._consume(self.left_line())
        file_id = self.upload(name="a.pdf").get_json()["fileId"]
        path = self.manager.files[file_id]["path"]
        partial = '@@ATTACHED_FILE|' + json.dumps({"transaction": "t1", "path": path}) + "\n"
        with mock.patch("subprocess.run", side_effect=gui_launcher.subprocess.TimeoutExpired("x", 600, output=partial)):
            response = self.attach(items={"t1": [file_id]})
        self.assertEqual(response.status_code, 502)
        self.assertEqual(response.get_json()["joinedFiles"], [file_id])
        self.assertNotIn(file_id, self.manager.files)
        self.assertFalse(self.manager.attaching)

    def test_demarrage_refuse_pendant_un_envoi_apres_coup(self):
        self.manager.attaching = True
        response, start = self.start()
        self.assertEqual(response.status_code, 409)
        start.assert_not_called()

    def test_attach_sans_reponse_du_script_est_un_echec(self):
        self.manager._consume(self.left_line())
        file_id = self.upload().get_json()["fileId"]
        with mock.patch("subprocess.run", return_value=mock.Mock(stdout="Traceback\nboom\n", returncode=1)):
            response = self.attach(items={"t1": [file_id]})
        self.assertEqual(response.status_code, 502)
        self.assertEqual(len(self.manager.get_left()["adn-dev"]["items"]), 2)
        self.assertFalse(self.manager.attaching)

    def test_statut_avec_nombre_d_erreurs(self):
        out = io.StringIO()
        report = status.Report("solio")
        with mock.patch("sys.stdout", out):
            report.error("Panne")
            report.warning("Doute")
            report.emit()
        payload = lines(out.getvalue(), status.STATUS_PREFIX)[-1]
        self.assertEqual((payload["messages"], payload["errors"]), (["Panne", "Doute"], 1))
        self.manager._consume(status.STATUS_PREFIX + json.dumps(payload))
        self.assertEqual(self.manager.get_statuses()["solio"]["errors"], 1)

    def test_page_et_feuille_de_style_servies_sans_ressource_distante(self):
        page = self.client.get("/")
        self.assertEqual(page.status_code, 200)
        html = page.get_data(as_text=True)
        css = self.client.get("/static/app.css").get_data(as_text=True)
        for text in (html, css):
            self.assertNotIn("googleapis", text)
            self.assertNotIn("http://", text.replace("http://www.w3.org", ""))
        self.assertNotIn("src=\"http", html)


if __name__ == "__main__":
    unittest.main()
