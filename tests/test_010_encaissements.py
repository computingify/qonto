"""Spec 010 — relevé des encaissements SOLIO tiré de GuestFlow. GuestFlow et Qonto sont simulés : aucun réseau.
La réponse d'exemple est la copie exacte de specs/010-encaissements-guestflow/contrat-v1.json."""

import copy
import csv
import hashlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
import zipfile as zf
from datetime import date, datetime, timezone
from unittest import mock

import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import decision  # noqa: E402
import getTransactionAttachments as gta  # noqa: E402
import guestflow  # noqa: E402
import gui_launcher  # noqa: E402
import status  # noqa: E402

try:
    guestflow._import_weasyprint()
    HAS_WEASYPRINT = True
except Exception:
    HAS_WEASYPRINT = False

HERE = os.path.dirname(os.path.abspath(__file__))
SPEC = os.path.join(os.path.dirname(HERE), "specs", "010-encaissements-guestflow", "contrat-v1.json")
with open(os.path.join(HERE, "fixtures", "contrat-v1.json"), encoding="utf-8") as handle:
    CONTRAT = json.load(handle)

CONFIG = {"url": "https://guestflow.example.test", "key": "cle-de-test", "secret": "test-accounting-secret"}
TIMESTAMP = 1796112000000


class Response:
    def __init__(self, status_code=200, payload=None, text=""):
        self.status_code = status_code
        self._payload = payload
        self.text = text

    def json(self):
        if self._payload is None:
            raise ValueError("pas du JSON")
        return self._payload


def contrat(**changes):
    data = copy.deepcopy(CONTRAT)
    data.update(changes)
    return data


def getter(response=None, error=None, calls=None):
    def get(url, headers=None, timeout=None):
        if calls is not None:
            calls.append({"url": url, "headers": headers, "timeout": timeout})
        if error:
            raise error
        return response if response is not None else Response(200, contrat())
    return get


def lines(text, prefix):
    return [json.loads(line[len(prefix):]) for line in text.splitlines() if line.startswith(prefix)]


def qonto_credit(id, settled, cents, label="Virement", side="credit"):
    return {"id": id, "side": side, "settled_at": settled, "emitted_at": settled, "amount": cents / 100,
            "label": label, "reference": "ref", "attachment_ids": []}


def known_qonto():
    """Les 4 crédits de l'export d'exemple, vus côté Qonto (UTC)."""
    return [qonto_credit(c["transactionId"], "2026-11-%sT05:00:00.000Z" % c["settledAt"][8:10], c["amountCents"], c["label"])
            for c in CONTRAT["credits"]]


def produce(report=None, data=None, qonto=None, config=CONFIG, response=None, error=None, renderer=None, directory=None, calls=None):
    report = report or status.Report("solio")
    directory = directory or tempfile.mkdtemp(prefix="gf-")
    out = io.StringIO()
    rendered = []

    def pdf(html_text, path):
        rendered.append(html_text)
        with open(path, "wb") as handle:
            handle.write(b"%PDF-1.4\n%fake\n")
    transactions = known_qonto() if qonto is None else qonto
    if response is None and error is None:
        response = Response(200, data if data is not None else contrat())
    with mock.patch("sys.stdout", out):
        written = guestflow.produce("solio", 2026, 11, directory, report, lambda: transactions, config=config,
                                    http_get=getter(response, error, calls), pdf_renderer=renderer or pdf, now_ms=TIMESTAMP)
    return report, written, directory, out.getvalue(), rendered


class Signature(unittest.TestCase):
    def test_vecteurs_figes(self):
        for month, expected in (("2026-11", "5350341440c810d8ef42d224b7d15207ba44dd92f114259fb0d2d725ac881579"),
                                ("2026-12", "c99706502b91a580b8bf605e2d05873439c6afed1956b468a47075104c2cdb1b")):
            path = f"/connector/accounting/v1/receipts?month={month}"
            self.assertEqual(guestflow.sign("test-accounting-secret", path, TIMESTAMP), expected)

    def test_chaine_canonique(self):
        self.assertEqual(guestflow.canonical_string("/p?month=2026-11", 5),
                         "GET\n/p?month=2026-11\n5\ne3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855")

    def test_requete_envoyee(self):
        calls = []
        guestflow.fetch_receipts(CONFIG, 2026, 11, http_get=getter(calls=calls), now_ms=TIMESTAMP)
        call = calls[0]
        self.assertEqual(call["url"], "https://guestflow.example.test/connector/accounting/v1/receipts?month=2026-11")
        self.assertEqual(call["timeout"], 30)
        self.assertEqual(call["headers"], {
            "Authorization": "Bearer cle-de-test", "X-Accounting-Timestamp": str(TIMESTAMP),
            "X-Accounting-Signature": "5350341440c810d8ef42d224b7d15207ba44dd92f114259fb0d2d725ac881579"})

    def test_fixture_identique_a_la_spec(self):
        with open(SPEC, "rb") as a, open(os.path.join(HERE, "fixtures", "contrat-v1.json"), "rb") as b:
            self.assertEqual(a.read(), b.read())


class Configuration(unittest.TestCase):
    def write(self, content):
        path = os.path.join(tempfile.mkdtemp(prefix="gf-conf-"), "confidential.json")
        self.addCleanup(shutil.rmtree, os.path.dirname(path), True)
        with open(path, "w") as handle:
            json.dump(content, handle)
        return path

    def test_lecture_de_la_configuration(self):
        path = self.write({"guestflow": {"solio": CONFIG}})
        self.assertEqual(guestflow.load_config("solio", path), CONFIG)

    def test_societe_sans_entree_ou_incomplete(self):
        path = self.write({"guestflow": {"solio": CONFIG}})
        self.assertIsNone(guestflow.load_config("adn-dev", path))
        self.assertIsNone(guestflow.load_config("solio", self.write({"qonto": {}})))
        self.assertIsNone(guestflow.load_config("solio", self.write({"guestflow": {"solio": {"url": "x", "key": "y"}}})))
        self.assertIsNone(guestflow.load_config("solio", "/inexistant/confidential.json"))

    def test_societe_sans_configuration_aucun_appel(self):
        with mock.patch.object(guestflow, "load_config", return_value=None), mock.patch("guestflow.requests.get") as get:
            report = status.Report("adn-dev")
            written = guestflow.produce("adn-dev", 2026, 11, tempfile.gettempdir(), report, lambda: self.fail("Qonto lu"))
        get.assert_not_called()
        self.assertEqual((written, report.warnings, report.errors), ([], [], []))


class Erreurs(unittest.TestCase):
    def cause(self, **kwargs):
        report, written, directory, out, _ = produce(**kwargs)
        self.addCleanup(shutil.rmtree, directory, True)
        self.assertEqual(written, [])
        self.assertEqual(report.errors, [])
        self.assertEqual(report.level, status.Level.WARN)
        self.assertEqual(os.listdir(directory), [])
        return report.warnings[0], out

    def test_delai(self):
        text, out = self.cause(error=requests.Timeout())
        self.assertIn("GuestFlow injoignable", text)
        self.assertIn("délai de 30 s dépassé sur guestflow.example.test", text)
        self.assertEqual(lines(out, decision.AMAZON_PREFIX)[0]["text"], "Encaissements : GuestFlow injoignable")

    def test_reseau(self):
        text, _ = self.cause(error=requests.ConnectionError("refusée"))
        self.assertIn("GuestFlow injoignable — ConnectionError sur guestflow.example.test : refusée", text)

    def test_401(self):
        text, _ = self.cause(response=Response(401))
        self.assertIn("refuse la clé ou la signature", text)
        self.assertIn("réponse 401", text)

    def test_403_n_existe_plus_dans_le_contrat(self):
        text, _ = self.cause(response=Response(403))
        self.assertIn("GuestFlow a répondu 403", text)

    def test_404_export_absent(self):
        text, _ = self.cause(response=Response(404))
        self.assertIn("Export absent — GuestFlow pas encore à jour", text)

    def test_400(self):
        text, _ = self.cause(response=Response(400, text='{"error": "mois invalide"}'))
        self.assertIn("a refusé la demande — réponse 400", text)
        self.assertIn("mois invalide", text)

    def test_autre_code(self):
        text, _ = self.cause(response=Response(502, text="Bad Gateway"))
        self.assertIn("GuestFlow a répondu 502 — Bad Gateway", text)

    def test_version_inconnue(self):
        text, _ = self.cause(response=Response(200, contrat(version=2)))
        self.assertIn("Version d'export GuestFlow inconnue", text)
        self.assertIn("version 2 reçue", text)

    def test_json_invalide(self):
        text, _ = self.cause(response=Response(200, None))
        self.assertIn("JSON invalide", text)

    def test_autre_mois_ou_champ_manquant(self):
        text, _ = self.cause(response=Response(200, contrat(month="2026-10")))
        self.assertIn("autre mois", text)
        broken = contrat()
        del broken["credits"][0]["amountCents"]
        text, _ = self.cause(response=Response(200, broken))
        self.assertIn("crédit 0 : champ « amountCents » manquant ou invalide", text)

    def test_le_secret_ne_fuit_pas_dans_les_messages(self):
        for kwargs in ({"error": requests.ConnectionError("x")}, {"response": Response(401)}):
            text, _ = self.cause(**kwargs)
            self.assertNotIn("test-accounting-secret", text)
            self.assertNotIn("cle-de-test", text)


class Invariants(unittest.TestCase):
    def test_export_exemple_coherent(self):
        self.assertEqual(guestflow.check_invariants(CONTRAT), [])

    def test_incoherences_signalees_sans_planter(self):
        data = contrat()
        data["credits"][0]["allocations"][0]["amountCents"] = 2000          # rapproché mais 20 € sur 30 €
        data["credits"][1]["allocations"][0]["breakdown"][0]["amountCents"] = 1   # ventilation fausse
        report, written, directory, _, _ = produce(data=data)
        self.addCleanup(shutil.rmtree, directory, True)
        text = "\n".join(report.warnings)
        self.assertIn("affectations 20,00 € pour un crédit rapproché de 30,00 €", text)
        self.assertIn("ventilation de « Exemple Voyageur »", text)
        self.assertEqual(len(written), 2)                                    # le relevé est quand même produit

    def test_partiel_doit_etre_inferieur(self):
        data = contrat()
        data["credits"][0]["state"] = "partial"
        self.assertIn("crédit partiel", guestflow.check_invariants(data)[0])


class Controle(unittest.TestCase):
    def test_mois_en_heure_de_paris(self):
        credits = guestflow.qonto_credits_of_month([
            qonto_credit("nov", "2026-11-30T22:30:00.000Z", 100),        # 23:30 à Paris : novembre
            qonto_credit("dec", "2026-11-30T23:30:00.000Z", 100),        # 00:30 le 01/12 à Paris : décembre
            qonto_credit("dec2", "2026-12-01T06:00:00.000Z", 100),       # 07:00 le 01/12 : décembre
            qonto_credit("oct", "2026-10-31T23:30:00.000Z", 100),        # 00:30 le 01/11 à Paris : novembre
            qonto_credit("debit", "2026-11-10T10:00:00.000Z", 100, side="debit"),
        ], 2026, 11)
        self.assertEqual(sorted(c["transactionId"] for c in credits), ["nov", "oct"])
        self.assertEqual(credits[0]["settledAt"][:10] in ("2026-11-30", "2026-11-01"), True)

    def test_credit_absent_signale_avec_sa_cause(self):
        qonto = known_qonto() + [qonto_credit("nouveau", "2026-11-18T10:00:00.000Z", 12345, "Virement de MME DUPONT")]
        report, written, directory, out, rendered = produce(qonto=qonto)
        self.addCleanup(shutil.rmtree, directory, True)
        self.assertIn("123,45 € du 18/11 · Virement de MME DUPONT : GuestFlow n'a pas encore lu ce crédit, actualise le rapprochement",
                      report.warnings)
        self.assertEqual(report.level, status.Level.WARN)
        self.assertIn("Virement de MME DUPONT", rendered[0])
        counters = lines(out, decision.AMAZON_PREFIX)[0]
        self.assertEqual((counters["reconciled"], counters["toCheck"]), (3, 2))

    def test_lecture_qonto_impossible_avertit_sans_bloquer(self):
        def boom():
            raise requests.ConnectionError("Qonto coupé")
        report = status.Report("solio")
        directory = tempfile.mkdtemp(prefix="gf-")
        self.addCleanup(shutil.rmtree, directory, True)
        with mock.patch("sys.stdout", io.StringIO()):
            written = guestflow.produce("solio", 2026, 11, directory, report, boom, config=CONFIG,
                                        http_get=getter(), pdf_renderer=lambda h, p: open(p, "wb").close(), now_ms=TIMESTAMP)
        self.assertEqual(len(written), 2)
        self.assertTrue(any("Contrôle croisé des crédits impossible" in w for w in report.warnings))


class Releve(unittest.TestCase):
    def setUp(self):
        self.report, self.written, self.directory, self.out, self.rendered = produce()
        self.addCleanup(shutil.rmtree, self.directory, True)
        self.html = self.rendered[0]

    def test_fichiers_dans_le_dossier_du_mois(self):
        self.assertEqual(sorted(os.path.basename(p) for p in self.written),
                         ["Encaissements_SOLIO_2026-11.csv", "Encaissements_SOLIO_2026-11.pdf"])
        self.assertEqual(sorted(os.listdir(self.directory)), sorted(os.path.basename(p) for p in self.written))

    def test_total_egal_a_la_somme_des_credits(self):
        total = sum(c["amountCents"] for c in CONTRAT["credits"])
        self.assertEqual(guestflow.eur(total), "2 403,78 €")
        self.assertIn("2 403,78 €", self.html)

    def test_sections_et_contenu(self):
        for expected in ("Encaissements du mois", "Ventes du mois encaissées plus tard", "À vérifier",
                         "Exemple Client", "Prestation sur place, 08/11", "paiement PAIEMENTEXEMPLE1",   # R5
                         "Hébergement 668,00", "Taxe de séjour 24,00", "Commission Booking −95,42",          # R6
                         "F-2026-020", "Camille Martin", "encaissée le 01/12/2026 (Paiements en ligne)",
                         "pas encore encaissé", "Solde", "hors activité"):
            self.assertIn(expected, self.html.replace("\u00a0", " "))

    def test_a_verifier_disparait_quand_tout_est_rapproche(self):
        data = contrat()
        data["credits"] = data["credits"][:2]
        data["knownTransactionIds"] = data["knownTransactionIds"][:2]
        _, _, directory, _, rendered = produce(data=data, qonto=known_qonto()[:2])
        self.addCleanup(shutil.rmtree, directory, True)
        self.assertNotIn("À vérifier", rendered[0])

    def test_html_autonome_sans_ressource_externe(self):
        self.assertNotIn("http://", self.html)
        self.assertNotIn("https://", self.html)
        self.assertNotIn("<script", self.html)
        self.assertNotIn("<link", self.html)

    def test_aucune_autre_donnee_personnelle(self):
        data = contrat()
        data["credits"][0]["allocations"][0].update({"email": "secret@example.test", "phone": "0612345678",
                                                     "address": "1 rue Privée"})
        _, written, directory, _, rendered = produce(data=data)
        self.addCleanup(shutil.rmtree, directory, True)
        with open(written[0], encoding="utf-8-sig") as handle:
            csv_text = handle.read()
        for secret in ("secret@example.test", "0612345678", "rue Privée"):
            self.assertNotIn(secret, rendered[0])
            self.assertNotIn(secret, csv_text)

    def test_noms_echappes(self):
        data = contrat()
        data["credits"][0]["allocations"][0]["client"] = "<b>Dupont</b> & fils"
        _, _, directory, _, rendered = produce(data=data)
        self.addCleanup(shutil.rmtree, directory, True)
        self.assertIn("&lt;b&gt;Dupont&lt;/b&gt; &amp; fils", rendered[0])

    def test_pdf_defaillant_ne_bloque_pas(self):
        def boom(html_text, path):
            raise OSError("WeasyPrint indisponible")
        report, written, directory, _, _ = produce(renderer=boom)
        self.addCleanup(shutil.rmtree, directory, True)
        self.assertEqual([os.path.basename(p) for p in written], ["Encaissements_SOLIO_2026-11.csv"])
        self.assertTrue(any("PDF des encaissements non produit" in w for w in report.warnings))
        self.assertEqual(report.errors, [])


class Csv(unittest.TestCase):
    def setUp(self):
        _, written, self.directory, _, _ = produce()
        self.addCleanup(shutil.rmtree, self.directory, True)
        self.path = [p for p in written if p.endswith(".csv")][0]
        with open(self.path, "rb") as handle:
            self.raw = handle.read()
        with open(self.path, encoding="utf-8-sig", newline="") as handle:
            self.rows = list(csv.reader(handle, delimiter=";"))

    def test_bom_utf8_et_separateur(self):
        self.assertTrue(self.raw.startswith(b"\xef\xbb\xbf"))
        self.assertEqual(self.rows[0][0], "Date du versement")
        self.assertTrue(all(len(r) == len(guestflow.CSV_COLUMNS) for r in self.rows))

    def test_virgule_decimale_et_accents(self):
        text = self.raw.decode("utf-8-sig")
        self.assertIn("596,58", text)
        self.assertNotIn("596.58", text)
        self.assertIn("Séjour du 08 au 11/11/2026 — Gîte exemple", text)
        self.assertIn("-95,42", text)

    def test_une_ligne_par_affectation(self):
        # 1 affectation (lot) + 1 (Booking) + 1 ligne vide (hors activité) + 1 ligne vide (non rapproché)
        self.assertEqual(len(self.rows) - 1, 4)
        booking = [r for r in self.rows if r[1] == "Booking.com B.V."][0]
        self.assertEqual(booking[guestflow.CSV_COLUMNS.index("Hébergement")], "668,00")
        self.assertEqual(booking[guestflow.CSV_COLUMNS.index("Commission")], "-95,42")
        self.assertEqual(booking[guestflow.CSV_COLUMNS.index("Échéance")], "Solde")

    def test_formule_neutralisee(self):
        data = contrat()
        data["credits"][0]["allocations"][0]["client"] = "=CMD()"
        _, written, directory, _, _ = produce(data=data)
        self.addCleanup(shutil.rmtree, directory, True)
        with open(written[0], encoding="utf-8-sig") as handle:
            self.assertIn("'=CMD()", handle.read())


class Etat(unittest.TestCase):
    def test_orange_avec_la_cause_par_credit(self):
        report, written, directory, out, _ = produce()
        self.addCleanup(shutil.rmtree, directory, True)
        self.assertEqual(report.level, status.Level.WARN)
        self.assertEqual(report.warnings, ["45,00 € du 20/11 · Paiements en ligne : non rapproché dans GuestFlow"])
        self.assertEqual(len(written), 2)

    def test_credit_partiel(self):
        data = contrat()
        data["credits"][0]["state"] = "partial"
        data["credits"][0]["allocations"][0]["amountCents"] = 2000
        data["credits"][0]["allocations"][0]["breakdown"][0]["amountCents"] = 2000
        report, _, directory, _, rendered = produce(data=data)
        self.addCleanup(shutil.rmtree, directory, True)
        self.assertIn("30,00 € du 09/11 · Paiements en personne : rapproché en partie dans GuestFlow (20,00 € sur 30,00 €)",
                      report.warnings)
        self.assertIn("Reste à rapprocher dans GuestFlow", rendered[0])

    def test_tout_rapproche_reste_vert(self):
        data = contrat()
        data["credits"] = data["credits"][:3]
        data["knownTransactionIds"] = data["knownTransactionIds"][:3]
        report, _, directory, out, _ = produce(data=data, qonto=known_qonto()[:3])
        self.addCleanup(shutil.rmtree, directory, True)
        self.assertEqual(report.level, status.Level.OK)
        counters = lines(out, decision.AMAZON_PREFIX)[0]
        self.assertEqual(counters["text"], "Encaissements : 3 rapprochés")

    def test_ligne_de_compteurs_structuree(self):
        _, _, directory, out, _ = produce()
        self.addCleanup(shutil.rmtree, directory, True)
        counters = lines(out, decision.AMAZON_PREFIX)[0]
        self.assertEqual((counters["society"], counters["source"]), ("solio", "Encaissements"))
        self.assertEqual(counters["text"], "Encaissements : 3 rapprochés · 1 à vérifier")
        self.assertEqual((counters["reconciled"], counters["toCheck"]), (3, 1))

    def test_l_interface_range_les_compteurs_et_les_affiche(self):
        manager = gui_launcher.ScriptManager() if hasattr(gui_launcher, "ScriptManager") else None
        if manager is None:
            self.skipTest("gestionnaire introuvable")
        out = io.StringIO()
        decision.summary("solio", "Encaissements : 3 rapprochés · 1 à vérifier", out, source="Encaissements",
                         extra={"reconciled": 3, "toCheck": 1})
        manager._consume(out.getvalue().strip())
        entry = manager.get_counts()["solio"]["Encaissements"]
        self.assertEqual((entry["reconciled"], entry["toCheck"]), (3, 1))
        with open(os.path.join(os.path.dirname(HERE), "templates", "index.html"), encoding="utf-8") as handle:
            page = handle.read()
        self.assertIn("function encaissementsChips", page)
        self.assertIn("counterChips(s.id)", page)

    def test_summary_sans_extra_inchange(self):
        out = io.StringIO()
        decision.summary("solio", "t", out)
        self.assertNotIn("reconciled", json.loads(out.getvalue()[len(decision.AMAZON_PREFIX):]))


class Script(unittest.TestCase):
    """processSociety : le relevé entre dans le zip, et le zip sort dans tous les cas."""

    def setUp(self):
        self.work = tempfile.mkdtemp(prefix="gf-run-")
        self.dest = os.path.join(self.work, "dest")
        os.makedirs(self.dest)
        self.addCleanup(shutil.rmtree, self.work, True)
        self.cwd = os.getcwd()
        os.chdir(self.work)
        self.addCleanup(os.chdir, self.cwd)

    def client(self):
        client = mock.MagicMock()
        client.report = status.Report("solio")
        client.downloadStatement.return_value = (["releve.pdf"], "")
        client.attachments = {}
        client.leftIds = {}

        def run():
            os.makedirs("2026_11_solio_justificatifs", exist_ok=True)
            with open("2026_11_solio_justificatifs/justificatif.pdf", "wb") as handle:
                handle.write(b"%PDF-1.4 test")
            client.attachments = {known_qonto()[0]["id"]: [{
                "path": "2026_11_solio_justificatifs/justificatif.pdf", "name": "justificatif.pdf",
                "sha256": hashlib.sha256(b"%PDF-1.4 test").hexdigest()}]}
            return status.Report("solio")
        client.run.side_effect = run
        return client

    def process(self, society="solio", config=CONFIG, response=None, error=None, qonto=None):
        calls = []
        out = io.StringIO()
        transactions = known_qonto() if qonto is None else qonto
        patches = [mock.patch.object(gta, "buildQonto", return_value=self.client()),
                   mock.patch.object(gta, "openFileExplorer"), mock.patch.object(gta.extInfoAccess, "getZipFileDestination", return_value=self.dest),
                   mock.patch.object(gta.extInfoAccess, "getIban", return_value=""),
                   mock.patch.object(gta, "qontoMonthTransactions", lambda client, month, society: transactions),
                   mock.patch.object(guestflow, "load_config", return_value=config),
                   mock.patch.object(guestflow, "render_pdf", lambda html_text, path: open(path, "wb").write(b"%PDF-1.4 fake")),
                   mock.patch("guestflow.requests.get", getter(response if response is not None else (None if error else Response(200, contrat())), error, calls)),
                   mock.patch("sys.stdout", out)]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        report = gta.processSociety(gta.Society(society), gta.datetime(2026, 11, 30), False)
        return report, calls, out.getvalue()

    def zip_names(self):
        with zf.ZipFile(os.path.join(self.dest, "2026_11_solio.zip")) as archive:
            return sorted(archive.namelist())

    def test_releve_dans_le_zip_avant_sa_creation(self):
        report, calls, _ = self.process()
        self.assertEqual(len(calls), 1)
        names = self.zip_names()
        self.assertIn("Encaissements_SOLIO_2026-11.pdf", names)
        self.assertIn("Encaissements_SOLIO_2026-11.csv", names)
        self.assertIn("Releve_SOLIO_2026-11.html", names)
        self.assertNotIn("justificatif.pdf", names)       # spec 011 : uniquement dans le relevé HTML
        self.assertEqual(report.level, status.Level.WARN)   # le crédit non rapproché

    def test_zip_produit_dans_tous_les_cas_d_echec(self):
        for kwargs in ({"error": requests.Timeout()}, {"response": Response(401)}, {"response": Response(403)},
                       {"response": Response(404)}, {"response": Response(200, contrat(version=2))},
                       {"response": Response(400, text="mois")}, {"response": Response(200, None)}):
            with self.subTest(**{k: str(v) for k, v in kwargs.items()}):
                for name in os.listdir(self.dest):
                    os.remove(os.path.join(self.dest, name))
                report, _, out = self.process(**kwargs)
                self.assertEqual(report.level, status.Level.WARN)
                self.assertTrue(report.warnings[0].endswith("relevé des encaissements absent du zip"))
                self.assertEqual(self.zip_names(), ["Releve_SOLIO_2026-11.html"])
                self.assertEqual(report.errors, [])

    def test_credit_non_rapproche_zip_produit(self):
        report, _, _ = self.process()
        self.assertIn("45,00 € du 20/11 · Paiements en ligne : non rapproché dans GuestFlow", report.warnings)
        self.assertTrue(os.path.exists(os.path.join(self.dest, "2026_11_solio.zip")))

    def test_adn_dev_sans_configuration_aucun_appel(self):
        report, calls, out = self.process(society="adn-dev", config=None)
        self.assertEqual(calls, [])
        self.assertEqual(report.warnings, [])
        self.assertEqual(lines(out, decision.AMAZON_PREFIX), [])

    def test_joindre_les_justificatifs_n_appelle_pas_guestflow(self):
        client = mock.MagicMock()
        client.report = status.Report("solio")
        with mock.patch.object(gta, "buildQonto", return_value=client), mock.patch("guestflow.requests.get") as get, \
                mock.patch.object(guestflow, "load_config", return_value=CONFIG) as config, mock.patch("sys.stdout", io.StringIO()):
            gta.processSocietyAttachments(gta.Society.SOLIO, gta.datetime(2026, 11, 30))
        get.assert_not_called()
        config.assert_not_called()


@unittest.skipUnless(HAS_WEASYPRINT, "WeasyPrint absent (la CI ne l'installe pas)")
class PdfReel(unittest.TestCase):
    def test_pdf_reel(self):
        directory = tempfile.mkdtemp(prefix="gf-pdf-")
        self.addCleanup(shutil.rmtree, directory, True)
        path = os.path.join(directory, "r.pdf")
        guestflow.render_pdf(guestflow.render_html("SOLIO", 2026, 11, CONTRAT), path)
        with open(path, "rb") as handle:
            self.assertTrue(handle.read(5) == b"%PDF-")

    def test_cinquante_credits_noms_longs(self):
        data = contrat()
        base = data["credits"][1]
        data["credits"] = []
        for i in range(50):
            credit = copy.deepcopy(base)
            credit["transactionId"] = f"id-{i}"
            credit["settledAt"] = "2026-11-%02dT06:00:00+01:00" % (i % 28 + 1)
            credit["allocations"][0]["client"] = "Jean-Baptiste de la Tour d'Auvergne-Montmorency " * 2
            credit["allocations"][0]["object"] = "Séjour très long " * 6
            data["credits"].append(credit)
        data["knownTransactionIds"] = [c["transactionId"] for c in data["credits"]]
        directory = tempfile.mkdtemp(prefix="gf-pdf-")
        self.addCleanup(shutil.rmtree, directory, True)
        path = os.path.join(directory, "r.pdf")
        guestflow.render_pdf(guestflow.render_html("SOLIO", 2026, 11, data), path)
        self.assertGreater(os.path.getsize(path), 5000)


if __name__ == "__main__":
    unittest.main()


class Relecture(unittest.TestCase):
    """Défauts relevés à la relecture du 10/12/2026."""

    def test_changement_d_heure(self):
        # 29/03/2026 : passage à l'heure d'été. 31/03 22:30 UTC = 01/04 00:30 CEST ; 21:30 UTC = 23:30 CEST.
        rows = [qonto_credit("avril", "2026-03-31T22:30:00.000Z", 100), qonto_credit("mars", "2026-03-31T21:30:00.000Z", 100),
                qonto_credit("hiver", "2026-03-01T00:30:00.000Z", 100)]   # 01:30 CET : mars
        self.assertEqual(sorted(c["transactionId"] for c in guestflow.qonto_credits_of_month(rows, 2026, 3)), ["hiver", "mars"])
        self.assertEqual([c["transactionId"] for c in guestflow.qonto_credits_of_month(rows, 2026, 4)], ["avril"])
        # 25/10/2026 : retour à l'heure d'hiver. 31/10 23:30 UTC = 01/11 00:30 CET.
        rows = [qonto_credit("nov", "2026-10-31T23:30:00.000Z", 100), qonto_credit("oct", "2026-10-31T22:30:00.000Z", 100)]
        self.assertEqual([c["transactionId"] for c in guestflow.qonto_credits_of_month(rows, 2026, 11)], ["nov"])

    def test_lecture_qonto_limitee_au_compte_configure(self):
        import sources
        accounts = [{"id": "principal", "iban": "FR76 1695 8000 0123"}, {"id": "epargne", "iban": "FR76 9999"}]
        seen = []

        def get(url, headers=None, timeout=None, params=None):
            if url.endswith("organization"):
                return mock.Mock(json=lambda: {"organization": {"bank_accounts": accounts}}, raise_for_status=lambda: None)
            seen.append(params)
            return mock.Mock(json=lambda: {"transactions": [{"id": params["bank_account_id"]}], "meta": {}},
                             raise_for_status=lambda: None)
        with mock.patch.object(sources.requests, "get", get):
            rows = sources.fetch_transactions("https://q/", {}, "2026-10-25", until="2026-12-08", iban="fr7616958000 0123")
            self.assertEqual([r["id"] for r in rows], ["principal"])
            self.assertEqual(seen[0]["emitted_at_to"], "2026-12-08")
            self.assertEqual(len(sources.fetch_transactions("https://q/", {}, "2026-10-25")), 2)   # sans IBAN : tous
            with self.assertRaises(LookupError):
                sources.fetch_transactions("https://q/", {}, "2026-10-25", iban="FR00")

    def test_produce_ne_leve_jamais(self):
        data = contrat()
        data["credits"][3]["operationType"] = ["inattendu"]
        data["credits"][3]["label"] = {"objet": 1}
        report, written, directory, out, _ = produce(data=data)
        self.addCleanup(shutil.rmtree, directory, True)
        self.assertEqual(report.level, status.Level.WARN)
        self.assertEqual(lines(out, decision.AMAZON_PREFIX)[-1]["source"], "Encaissements")

    def test_la_cle_ne_fuit_pas(self):
        leaked = ValueError("Invalid header value b'Bearer cle-de-test\\n'")
        report, _, directory, out, _ = produce(error=leaked)
        self.addCleanup(shutil.rmtree, directory, True)
        for text in ["\n".join(report.warnings), out]:
            self.assertNotIn("cle-de-test", text)
            self.assertNotIn("test-accounting-secret", text)

    def test_configuration_nettoyee(self):
        path = os.path.join(tempfile.mkdtemp(prefix="gf-conf-"), "confidential.json")
        self.addCleanup(shutil.rmtree, os.path.dirname(path), True)
        with open(path, "w") as handle:
            json.dump({"guestflow": {"solio": {k: v + "\n " for k, v in CONFIG.items()}}}, handle)
        self.assertEqual(guestflow.load_config("solio", path), CONFIG)

    def test_adresse_non_https_refusee(self):
        calls = []
        report, written, directory, out, _ = produce(config=dict(CONFIG, url="http://guestflow.adn-dev.fr"), calls=calls)
        self.addCleanup(shutil.rmtree, directory, True)
        self.assertEqual((calls, written), ([], []))
        self.assertIn("Adresse GuestFlow refusée", "\n".join(report.warnings))
        self.assertFalse(guestflow.insecure_url("http://localhost:4000"))

    def test_controle_croise_dans_les_deux_sens(self):
        qonto = known_qonto()[1:]                     # le premier crédit GuestFlow n'est pas sur le relevé Qonto
        data = contrat()
        data["knownTransactionIds"].append("fantome")
        report, _, directory, _, rendered = produce(data=data, qonto=qonto)
        self.addCleanup(shutil.rmtree, directory, True)
        text = "\n".join(report.warnings)
        self.assertIn("30,00 € du 09/11", text)
        self.assertIn("pas sur le relevé Qonto du mois", text)
        self.assertIn("Crédit fantome connu de GuestFlow mais absent de son relevé du mois", text)
        self.assertIn("pas sur le relevé Qonto du mois", rendered[0])

    def test_causes_identiques_distinguees(self):
        data = contrat()
        twin = copy.deepcopy(data["credits"][3])
        twin["transactionId"], twin["reference"] = "jumeau", "Paiements-En-Ligne-20-11-2026-b"
        data["credits"].append(twin)
        data["knownTransactionIds"].append("jumeau")
        qonto = known_qonto() + [qonto_credit("jumeau", "2026-11-20T05:00:00.000Z", 4500, "Paiements en ligne")]
        report, _, directory, out, _ = produce(data=data, qonto=qonto)
        self.addCleanup(shutil.rmtree, directory, True)
        causes = [w for w in report.warnings if "non rapproché dans GuestFlow" in w]
        self.assertEqual(len(causes), 2)
        self.assertEqual(lines(out, decision.AMAZON_PREFIX)[-1]["toCheck"], 2)

    def test_csv_montant_du_credit_une_seule_fois_et_reste(self):
        data = contrat()
        credit = data["credits"][1]                                   # Booking 596,58 €
        half = copy.deepcopy(credit["allocations"][0])
        half["amountCents"], half["breakdown"] = 20000, []
        credit["allocations"][0]["amountCents"], credit["allocations"][0]["breakdown"] = 30000, []
        credit["allocations"].append(half)
        credit["state"] = "partial"
        rows = [r for r in guestflow.csv_rows(data) if r[2] == credit["reference"]]
        self.assertEqual([r[3] for r in rows], ["596,58", "", ""])
        self.assertEqual((rows[-1][6], rows[-1][8]), ("Reste à rapprocher", "96,58"))

    def test_injection_tabulation(self):
        self.assertEqual(guestflow._cell("\t=1"), "'\t=1")
        self.assertEqual(guestflow._cell("\r=1"), "'\r=1")

    def test_variable_dyld_restauree(self):
        before = os.environ.get("DYLD_FALLBACK_LIBRARY_PATH")
        try:
            guestflow._import_weasyprint()
        except Exception:
            pass
        self.assertEqual(os.environ.get("DYLD_FALLBACK_LIBRARY_PATH"), before)


class QontoMonthWindowTest(unittest.TestCase):
    """La fin de fenêtre ne doit jamais être dans le futur : Qonto répond 400 sinon."""

    def test_past_month_keeps_margins(self):
        now = datetime(2026, 12, 20, 9, 30, tzinfo=timezone.utc)
        since, until = gta.qontoMonthWindow(date(2026, 11, 1), now=now)
        self.assertEqual(since, "2026-09-02T00:00:00.000Z")
        self.assertEqual(until, "2026-12-08T00:00:00.000Z")

    def test_end_in_future_is_clamped_to_now(self):
        now = datetime(2026, 12, 3, 14, 5, 7, tzinfo=timezone.utc)
        since, until = gta.qontoMonthWindow(date(2026, 11, 1), now=now)
        self.assertEqual(since, "2026-09-02T00:00:00.000Z")
        self.assertEqual(until, "2026-12-03T14:05:07.000Z")
