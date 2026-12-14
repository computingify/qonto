"""Spec 011, F1 — relevé HTML du mois pour la comptable. Aucun réseau : Qonto et GuestFlow sont simulés."""

import base64
import hashlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
import zipfile as zf
from unittest import mock

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import getTransactionAttachments as gta  # noqa: E402
import releve  # noqa: E402
import status  # noqa: E402

Image = pytest.importorskip("PIL.Image")

PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"
NOV = gta.datetime(2026, 11, 30)


def image_bytes(fmt, size=(64, 48), color=(200, 30, 30), **kwargs):
    image = Image.new("RGB", size, color)
    for x in range(size[0]):
        for y in range(size[1]):
            image.putpixel((x, y), ((x * 4) % 256, (y * 5) % 256, (x + y) % 256))
    buffer = io.BytesIO()
    image.save(buffer, fmt, **kwargs)
    return buffer.getvalue()


def tx(index, side, cents, third, day, balance, **extra):
    stamp = f"2026-11-{day:02d}T10:00:00.000Z"
    data = {"id": f"tx{index}", "transaction_id": f"solio-{index}", "side": side, "amount_cents": cents,
            "amount": cents / 100, "label": third, "clean_counterparty_name": third, "operation_type": "card",
            "card_last_digits": "4417", "emitted_at": stamp, "settled_at": stamp, "category": "other_service",
            "vat_rate": 20.0, "vat_amount_cents": cents // 6, "note": None, "reference": None,
            "settled_balance_cents": balance}
    data.update(extra)
    return data


def month():
    return [
        tx(0, "debit", 100, "Avant", 1, 99900, emitted_at="2026-10-30T10:00:00.000Z", settled_at="2026-10-30T10:00:00.000Z"),
        tx(1, "debit", 12000, "Leroy Merlin", 4, 87900, category="hardware_and_equipment"),
        tx(2, "credit", 5000, "Paiements en ligne", 6, 92900, operation_type="income", category="other_income",
           vat_rate=None, vat_amount_cents=None),
        tx(3, "debit", 2900, "Qonto", 9, 90000, operation_type="qonto_fee", category="fees"),
    ]


def record(directory, name, data):
    path = os.path.join(directory, name)
    with open(path, "wb") as handle:
        handle.write(data)
    return {"path": path, "name": name, "sha256": hashlib.sha256(data).hexdigest()}


def page_data(text):
    return json.loads(releve.DATA_PATTERN.search(text).group(1))


class Work(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="rel-")
        self.addCleanup(shutil.rmtree, self.dir, True)

    def produce(self, transactions=None, attachments=None, **kwargs):
        path = releve.produce("solio", 2026, 11, self.dir, transactions or month(), attachments or {}, **kwargs)
        with open(path, encoding="utf-8") as handle:
            return handle.read()


class Rendu(Work):
    def test_chaque_operation_piece_compte_et_soldes(self):
        data = page_data(self.produce(iban="FR7630006000011234567890189"))
        self.assertEqual([op["piece"] for op in data["ops"]], ["BQ-2611-001", "BQ-2611-002", "BQ-2611-003"])
        self.assertEqual([op["t"] for op in data["ops"]], ["Leroy Merlin", "Paiements en ligne", "Qonto"])
        self.assertEqual([op["a"] for op in data["ops"]], [-12000, 5000, -2900])
        self.assertEqual(data["opening"], 99900)
        self.assertEqual((data["credits"], data["debits"]), (5000, -14900))
        self.assertEqual(data["closing"], 90000)
        self.assertEqual(data["closing"], data["qontoClosing"])
        self.assertEqual(data["iban"], "FR76 •••• 0189")
        self.assertNotIn("1234567890", json.dumps(data))
        self.assertEqual(data["ops"][0]["vat"], ["20 %", 2000])

    def test_controle_de_solde_signale_un_ecart(self):
        transactions = month()
        transactions[-1]["settled_balance_cents"] = 90500
        data = page_data(self.produce(transactions))
        self.assertEqual(data["closing"] - data["qontoClosing"], -500)

    def test_aucune_ressource_distante(self):
        text = self.produce()
        self.assertNotIn("http://", text.replace("http://www.w3.org", ""))
        self.assertNotIn("https://", text)
        self.assertNotIn(" src=\"http", text)

    def test_mois_en_heure_de_paris(self):
        late = tx(9, "debit", 100, "Minuit", 30, 1, settled_at="2026-11-30T23:30:00.000Z", emitted_at="2026-11-30T23:30:00.000Z")
        data = page_data(self.produce(month() + [late]))
        self.assertNotIn("Minuit", [op["t"] for op in data["ops"]])     # 1er décembre à Paris

    def test_recap_tva_par_taux_et_44562_pour_une_immobilisation(self):
        transactions = month() + [tx(5, "debit", 150000, "Eco Bois", 20, 1, category="hardware_and_equipment",
                                     operation_type="transfer", card_last_digits=None, vat_amount_cents=25000)]
        data = page_data(self.produce(transactions))
        accounts = {row[0]: row for row in data["recap"]["accounts"]}
        self.assertEqual(accounts["44562000"][2], 25000)
        self.assertEqual(accounts["44566000"][2], 2000 + 483)
        self.assertEqual(sum(row[2] for row in data["recap"]["vat"]), 25000 + 2000 + 483)


    def test_detail_guestflow_dans_la_ligne(self):
        credit = {"transactionId": "tx2", "state": "reconciled", "amountCents": 5000, "allocations": [
            {"client": "Camille Martin", "object": "Bain", "ledgerKey": "balance", "amountCents": 5000,
             "invoice": {"number": "F-1", "date": "2026-10-30"},
             "breakdown": [{"kind": "services", "label": "Prestations", "amountCents": 5000}]}]}
        data = page_data(self.produce(gf_credits={"tx2": credit}))
        op = data["ops"][1]
        self.assertEqual(op["acct"], "CMARTIN")
        self.assertEqual(op["gf"][0][0], "Camille Martin")
        self.assertIn("facture F-1", op["gf"][0][1])
        self.assertEqual(op["gf"][0][2], 5000)


class Formats(Work):
    def embed(self, name, data):
        text = self.produce(attachments={"tx1": [record(self.dir, name, data)]})
        page = page_data(text)
        doc = page["docs"][page["ops"][0]["files"][0]["doc"]]
        return text, page, doc

    def test_pdf_octets_d_origine(self):
        text, page, doc = self.embed("a.pdf", PDF)
        self.assertEqual((doc["kind"], doc["mime"], doc["optimized"]), ("pdf", "application/pdf", False))
        blob = page["blobs"][doc["dl"]]
        self.assertEqual(blob["sha"], hashlib.sha256(PDF).hexdigest())
        self.assertIn(base64.b64encode(PDF).decode(), text)

    def test_images_et_texte_ont_le_bon_type(self):
        cases = [("a.jpg", image_bytes("JPEG"), "img", "image/jpeg"), ("a.png", image_bytes("PNG"), "img", "image/png"),
                 ("a.gif", image_bytes("GIF"), "img", "image/gif"), ("a.webp", image_bytes("WEBP", lossless=True), "img", "image/webp"),
                 ("a.xml", b"<?xml version='1.0'?><a/>", "text", "application/octet-stream"),
                 ("a.txt", "reçu é".encode(), "text", "application/octet-stream"),
                 ("a.bin", b"\x00\x01\x02", "none", "application/octet-stream")]
        for name, data, kind, mime in cases:
            with self.subTest(name=name):
                _, page, doc = self.embed(name, data)
                self.assertEqual(doc["kind"], kind)
                if kind == "img":
                    self.assertEqual(doc["mime"], mime)
                self.assertEqual(doc["sha"], hashlib.sha256(data).hexdigest())

    def test_doublon_integre_une_seule_fois(self):
        attachments = {"tx1": [record(self.dir, "a.pdf", PDF)], "tx3": [record(self.dir, "b.pdf", PDF)]}
        text = self.produce(attachments=attachments)
        page = page_data(text)
        self.assertEqual(len(page["docs"]), 1)
        self.assertEqual(len(page["blobs"]), 1)
        self.assertEqual(text.count(base64.b64encode(PDF).decode()), 1)
        self.assertEqual([f["doc"] for op in page["ops"] for f in op["files"]], ["d1", "d1"])

    def test_nom_de_telechargement_piece_tiers(self):
        _, page, _ = self.embed("2026_11_04_x_Leroy.pdf", PDF)
        self.assertEqual(page["ops"][0]["files"][0]["n"], "BQ-2611-001_Leroy_Merlin.pdf")

    def test_tiff_converti_en_png_sans_perte_original_telechargeable(self):
        tiff = image_bytes("TIFF")
        _, page, doc = self.embed("scan.tiff", tiff)
        self.assertEqual(doc["kind"], "img")
        self.assertEqual(page["blobs"][doc["view"]]["mime"], "image/png")
        self.assertEqual(page["blobs"][doc["dl"]]["sha"], hashlib.sha256(tiff).hexdigest())
        self.assertNotEqual(doc["view"], doc["dl"])

    def test_png_de_conversion_garde_les_pixels(self):
        png = releve.convert_to_png(image_bytes("TIFF"))
        self.assertTrue(releve._same_image(image_bytes("TIFF"), png, orientation=False))

    @pytest.mark.skipif(not releve._register_heif(), reason="pillow_heif absent")
    def test_heic_converti(self):
        buffer = io.BytesIO()
        Image.new("RGB", (32, 32), (10, 120, 200)).save(buffer, "HEIF")
        self.assertIsNotNone(releve.convert_to_png(buffer.getvalue()))

    def test_heic_sans_lecteur_original_seul_apercu_impossible(self):
        heic = b"\x00\x00\x00\x18ftypheic\x00\x00\x00\x00heicmif1" + b"\x00" * 40
        with mock.patch.object(releve, "convert_to_png", return_value=None):
            _, page, doc = self.embed("photo.heic", heic)
        self.assertEqual((doc["kind"], doc["view"]), ("none", None))
        self.assertEqual(page["blobs"][doc["dl"]]["sha"], hashlib.sha256(heic).hexdigest())


class Optimisation(unittest.TestCase):
    @pytest.mark.skipif(shutil.which("jpegtran") is None, reason="jpegtran absent")
    def test_jpegtran_sans_perte(self):
        original = image_bytes("JPEG", size=(200, 150), quality=95)
        result = releve.optimize_jpeg(original)
        self.assertTrue(releve._same_image(original, result))
        self.assertLessEqual(len(result), len(original))

    def test_png_optimise_memes_pixels(self):
        original = image_bytes("PNG", size=(120, 90), compress_level=0)
        result = releve.optimize_png(original)
        self.assertLess(len(result), len(original))
        self.assertTrue(releve._same_image(original, result))

    def test_optimisation_qui_change_un_pixel_refusee(self):
        original = image_bytes("PNG", size=(80, 60), compress_level=0)
        with Image.open(io.BytesIO(original)) as image:
            image.load()
            image.putpixel((3, 3), (1, 2, 3))
            buffer = io.BytesIO()
            image.save(buffer, "PNG", optimize=True)
        self.assertLess(len(buffer.getvalue()), len(original))
        self.assertIs(releve.accept_if_lossless(original, buffer.getvalue()), original)

    def test_plus_lourd_refuse(self):
        small = image_bytes("PNG", size=(40, 30))
        self.assertIs(releve.accept_if_lossless(small, small + b"0"), small)

    def test_sans_jpegtran_octets_d_origine(self):
        original = image_bytes("JPEG")
        with mock.patch("shutil.which", return_value=None):
            self.assertIs(releve.optimize_jpeg(original), original)


class Verification(Work):
    def test_octet_altere_detecte(self):
        attachments = {"tx1": [record(self.dir, "a.pdf", PDF)]}
        text = self.produce(attachments=attachments)
        self.assertEqual(releve.verify(text, releve.expected_hashes(attachments)), [])
        bad = text.replace(base64.b64encode(PDF).decode(), base64.b64encode(PDF + b" ").decode())
        self.assertTrue(any("altéré" in p for p in releve.verify(bad, releve.expected_hashes(attachments))))

    def test_justificatif_manquant_ou_en_trop(self):
        attachments = {"tx1": [record(self.dir, "a.pdf", PDF)]}
        text = self.produce(attachments=attachments)
        wanted = {"tx1": [hashlib.sha256(PDF).hexdigest(), hashlib.sha256(b"autre").hexdigest()]}
        self.assertTrue(releve.verify(text, wanted))
        self.assertTrue(releve.verify(text, {"txX": ["0" * 64]}))

    def test_fichier_modifie_apres_telechargement_refuse(self):
        attachments = {"tx1": [record(self.dir, "a.pdf", PDF)]}
        with open(attachments["tx1"][0]["path"], "wb") as handle:
            handle.write(PDF + b"x")
        with self.assertRaises(releve.ReleveError):
            self.produce(attachments=attachments)

    def test_echec_ne_laisse_aucun_fichier(self):
        with self.assertRaises(releve.ReleveError):
            self.produce(attachments={"inconnue": [record(self.dir, "a.pdf", PDF)]})
        self.assertFalse(os.path.exists(os.path.join(self.dir, "Releve_SOLIO_2026-11.html")))


class Comptes(unittest.TestCase):
    def propose(self, transaction, society="adn-dev", gf=None, ibans=(), names=()):
        cents = transaction["amount_cents"] * (1 if transaction["side"] == "credit" else -1)
        return releve.propose_account(transaction, cents, society, gf, ibans, names)

    def test_toutes_les_categories_vues_ont_un_compte_sur_8_chiffres(self):
        seen = ["other_service", "transport", "food_and_grocery", "marketing", "tax", "restaurant_and_bar", "salary",
                "hotel_and_lodging", "online_service", "it_and_electronics", "hardware_and_equipment", "fees",
                "subscription", "finance", "gas_station"]
        for category in seen:
            with self.subTest(category=category):
                proposal = self.propose(tx(1, "debit", 1000, "X", 3, 0, category=category))
                self.assertRegex(proposal["acct"], r"^\d{8}$")
                self.assertEqual(proposal["why"], releve.AMBIGUOUS_DEBITS.get(category, ""))
                self.assertTrue(proposal["lbl"].endswith("· PCG"))

    def test_categories_generales_a_verifier(self):
        for category in (None, "other_expense", "other_income"):
            proposal = self.propose(tx(1, "debit", 1000, "X", 3, 0, category=category))
            self.assertEqual((proposal["acct"], proposal["why"]), ("47100000", "Catégorie Qonto trop générale"))

    def test_plus_de_500_ht_immobilisation(self):
        for category in ("hardware_and_equipment", "it_and_electronics"):
            big = self.propose(tx(1, "debit", 70000, "X", 3, 0, category=category, vat_amount_cents=10000))
            self.assertTrue(big["acct"].startswith("218"))
            self.assertEqual(big["why"], "Plus de 500 € HT : immobilisation ou charge ?")
            small = self.propose(tx(1, "debit", 70000, "X", 3, 0, category=category, vat_amount_cents=30000))
            self.assertEqual(small["acct"], "60630000")      # 400 € HT
        credit = self.propose(tx(1, "credit", 70000, "X", 3, 0, category="hardware_and_equipment"))
        self.assertFalse(credit["acct"].startswith("218"))

    def test_frais_qonto_et_remuneration(self):
        self.assertTrue(self.propose(tx(1, "debit", 1, "Q", 3, 0, operation_type="qonto_fee"))["acct"].startswith("627"))
        self.assertTrue(self.propose(tx(1, "credit", 1, "Q", 3, 0, operation_type="account_remuneration"))["acct"].startswith("768"))

    def test_virement_entre_nos_societes_compte_courant_455(self):
        by_iban = tx(1, "debit", 1000, "Virement", 3, 0, operation_type="transfer", reference="FR76 3000 6000 0112 3456 7890 189")
        self.assertTrue(self.propose(by_iban, ibans=["FR7630006000011234567890189"])["acct"].startswith("455"))
        by_name = tx(1, "credit", 1000, "SOLIO", 3, 0, operation_type="income")
        self.assertTrue(self.propose(by_name, names=releve.society_name_patterns("adn-dev"))["acct"].startswith("455"))
        own = tx(1, "credit", 1000, "SOLIO", 3, 0, operation_type="income", category="other_service")
        self.assertFalse(self.propose(own, society="solio", gf={}, names=releve.society_name_patterns("solio"))["acct"].startswith("455"))
        card = tx(1, "debit", 1000, "ADN DEV", 3, 0)
        self.assertFalse(self.propose(card, names=releve.society_name_patterns("solio"))["acct"].startswith("455"))

    def test_credit_solio_rapproche_compte_client_regle_14(self):
        credit = {"state": "reconciled", "amountCents": 1000, "allocations": [
            {"client": "Camille Éloïse Martin-Durand", "object": "Séjour", "amountCents": 600},
            {"client": "Hugo Petit", "object": "Bain", "amountCents": 400}]}
        proposal = self.propose(tx(1, "credit", 1000, "X", 3, 0, operation_type="income"), "solio", {"tx1": credit})
        self.assertEqual(proposal["acct"], "CMARTIN · CPETIT")
        self.assertEqual(proposal["src"], "GuestFlow")
        self.assertEqual(releve.client_account(""), "CXXXXX")
        self.assertEqual(releve.client_account("Jean Lefèvre"), "CLEFEVR")

    def test_credit_solio_non_rapproche_ou_partiel_attente_et_raison(self):
        base = tx(1, "credit", 1000, "X", 3, 0, operation_type="income")
        partial = {"state": "partial", "allocations": [{"client": "A", "amountCents": 400}]}
        for credit, why in (({"state": "unmatched", "allocations": []}, "Non rapproché dans GuestFlow"),
                            (partial, "Rapproché en partie dans GuestFlow"), (None, "GuestFlow n'a pas encore lu")):
            found = {} if credit is None else {"tx1": credit}
            proposal = self.propose(base, "solio", found)
            self.assertEqual(proposal["acct"], "47100000")
            self.assertTrue(proposal["why"].startswith(why), proposal["why"])
        self.assertIn("indisponible", self.propose(base, "solio", None)["why"])


class Zip(unittest.TestCase):
    """processSociety : justificatifs hors du zip, HTML dedans ; en cas d'échec, erreur et aucun zip."""

    def setUp(self):
        self.work = tempfile.mkdtemp(prefix="rel-run-")
        self.dest = os.path.join(self.work, "dest")
        os.makedirs(self.dest)
        self.addCleanup(shutil.rmtree, self.work, True)
        cwd = os.getcwd()
        os.chdir(self.work)
        self.addCleanup(os.chdir, cwd)

    def process(self, society="adn-dev", attachments=True, transactions=None, tamper=False):
        client = mock.MagicMock()
        client.report = status.Report(society)
        client.downloadStatement.return_value = (["releve.pdf"], "")
        client.leftIds = {}
        client.attachments = {}

        def run():
            os.makedirs("2026_11_" + society, exist_ok=True)
            with open(f"2026_11_{society}/releve.pdf", "wb") as handle:
                handle.write(PDF)
            if attachments:
                os.makedirs(f"2026_11_{society}_justificatifs", exist_ok=True)
                client.attachments = {"tx1": [record(f"2026_11_{society}_justificatifs", "facture.pdf", PDF)]}
                if tamper:
                    client.attachments["tx1"][0]["sha256"] = "0" * 64
            return status.Report(society)
        client.run.side_effect = run
        with mock.patch.object(gta, "buildQonto", return_value=client), mock.patch.object(gta, "openFileExplorer"), mock.patch.object(gta.boursedirect, "download_statements"), \
                mock.patch.object(gta.extInfoAccess, "getZipFileDestination", return_value=self.dest), \
                mock.patch.object(gta.extInfoAccess, "getIban", return_value=""), \
                mock.patch.object(gta.guestflow, "load_config", return_value=None), \
                mock.patch.object(gta, "qontoMonthTransactions", lambda c, m, s: transactions if transactions is not None else month()), \
                mock.patch("sys.stdout", io.StringIO()):
            return gta.processSociety(gta.Society(society), NOV, False)

    def names(self, society="adn-dev"):
        with zf.ZipFile(os.path.join(self.dest, f"2026_11_{society}.zip")) as archive:
            return sorted(archive.namelist())

    def test_le_zip_contient_le_html_et_plus_les_justificatifs(self):
        report = self.process()
        self.assertEqual(report.errors, [])
        self.assertEqual(self.names(), ["Releve_ADN-DEV_2026-11.html", "releve.pdf"])
        self.assertFalse(os.path.exists("2026_11_adn-dev_justificatifs"))      # dossier de travail supprimé
        self.assertFalse(os.path.exists("2026_11_adn-dev"))

    def test_html_pour_les_trois_societes(self):
        for society in ("adn-dev", "adn-group", "solio"):
            self.process(society)
            self.assertIn(f"Releve_{society.upper()}_2026-11.html", self.names(society))

    def test_echec_de_verification_erreur_precise_et_aucun_zip(self):
        report = self.process(tamper=True)
        self.assertEqual(report.level, status.Level.ERROR)
        self.assertIn("zip non généré", report.errors[0])
        self.assertIn("modifié depuis son téléchargement", report.errors[0])
        self.assertEqual(os.listdir(self.dest), [])
        self.assertFalse(os.path.exists("2026_11_adn-dev.zip"))

    def test_justificatif_d_une_operation_hors_mois_refuse(self):
        report = self.process(transactions=month()[:1])
        self.assertEqual(report.level, status.Level.ERROR)
        self.assertEqual(os.listdir(self.dest), [])

    def test_echec_de_rendu_aucun_zip(self):
        with mock.patch.object(releve, "render", side_effect=RuntimeError("boum")):
            report = self.process()
        self.assertIn("boum", report.errors[0])
        self.assertEqual(os.listdir(self.dest), [])

    def test_lecture_qonto_impossible_aucun_zip(self):
        def boom():
            raise OSError("réseau")
        report = status.Report("adn-dev")
        client = mock.MagicMock(attachments={}, leftIds={})
        self.assertFalse(gta.produceReleve(gta.Society.ADN_DEV, NOV, self.work, client, report, boom, {}))
        self.assertIn("lecture des transactions Qonto impossible", report.errors[0])


class GardeFousRelecture(Work):
    """Défauts trouvés à la relecture du 14/12/2026 : aucun justificatif ne doit manquer en silence, aucune image
    ne doit être dégradée."""

    def test_justificatif_sur_qonto_non_recupere_bloque_le_releve(self):
        transactions = month()
        transactions[1]["attachment_ids"] = ["att-1", "att-2"]
        attachments = {"tx1": [record(self.dir, "a.pdf", PDF)]}     # le second a échoué au téléchargement
        with self.assertRaises(releve.ReleveError) as raised:
            self.produce(transactions, attachments)
        self.assertIn("non récupéré", str(raised.exception))
        self.assertIn("2 justificatif(s) sur Qonto, 1 récupéré(s)", str(raised.exception))

    def test_tous_recuperes_le_releve_sort(self):
        transactions = month()
        transactions[1]["attachment_ids"] = ["att-1"]
        self.produce(transactions, {"tx1": [record(self.dir, "a.pdf", PDF)]})

    def test_operation_en_double_dans_la_pagination_affichee_une_fois(self):
        transactions = month()
        transactions.append(dict(transactions[2]))
        ops = page_data(self.produce(transactions))["ops"]
        self.assertEqual(len(ops), 3)

    def test_solde_d_ouverture_a_horodatage_egal(self):
        same = "2026-10-31T10:00:00.000Z"
        first = tx(10, "debit", 1000, "A", 1, 99000, emitted_at=same, settled_at=same)
        last = tx(11, "debit", 500, "B", 1, 98500, emitted_at=same, settled_at=same)
        self.assertEqual(releve.closing_balance([last, first]), 98500)
        self.assertEqual(releve.closing_balance([first, last]), 98500)

    def test_png_16_bits_jamais_reecrit(self):
        image = Image.new("I;16", (32, 32))
        for x in range(32):
            image.putpixel((x, x), 60000)
        buffer = io.BytesIO()
        image.save(buffer, "PNG")
        data = buffer.getvalue()
        self.assertEqual(releve.png_header(data)[2], 16)
        self.assertEqual(releve.optimize_png(data), data)

    def test_png_avec_gamma_jamais_reecrit(self):
        data = image_bytes("PNG")
        # Bloc gAMA inséré après l'IHDR : il agit sur le rendu, Pillow ne le réécrirait pas.
        import struct
        import zlib
        body = b"gAMA" + struct.pack(">I", 45455)
        chunk = struct.pack(">I", 4) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)
        with_gamma = data[:33] + chunk + data[33:]
        self.assertEqual(releve.optimize_png(with_gamma), with_gamma)

    def test_jpeg_avec_image_secondaire_mpf_jamais_reecrit(self):
        data = image_bytes("JPEG", quality=90)
        mpf = data[:2] + b"\xff\xe2\x00\x08MPF\x00\x00\x00" + data[2:]
        self.assertEqual(releve.optimize_jpeg(mpf), mpf)

    def test_jpegtran_qui_jette_beaucoup_refuse(self):
        data = image_bytes("JPEG", quality=90) + b"\x00" * 50000      # données après l'image, jetées par jpegtran
        done = mock.Mock(returncode=0, stdout=image_bytes("JPEG", quality=90))
        with mock.patch("shutil.which", return_value="/usr/bin/jpegtran"), \
                mock.patch("subprocess.run", return_value=done):
            self.assertEqual(releve.optimize_jpeg(data), data)

    def test_tiff_multipage_pas_converti(self):
        pages = [Image.new("RGB", (16, 16), (i * 80, 0, 0)) for i in range(3)]
        buffer = io.BytesIO()
        pages[0].save(buffer, "TIFF", save_all=True, append_images=pages[1:])
        self.assertIsNone(releve.convert_to_png(buffer.getvalue()))


class MoisEnHeureDeParis(unittest.TestCase):
    def test_tout_l_outil_decoupe_le_mois_pareil(self):
        import sources
        late = {"settled_at": "2026-11-30T23:30:00.000Z", "emitted_at": "2026-11-30T23:30:00.000Z"}
        self.assertEqual(sources.transaction_month(late), (2026, 12))
        self.assertEqual(releve.month_of(late), (2026, 12))
        early = {"settled_at": "2026-11-01T00:30:00.000Z"}
        self.assertEqual(sources.transaction_month(early), (2026, 11))
        self.assertEqual(sources.transaction_month({"settled_at": "2026-11-05"}), (2026, 11))


class Placements(unittest.TestCase):
    def test_debit_finance_a_verifier(self):
        transaction = tx(1, "debit", 500000, "Bourse Direct", 4, 0, category="finance", operation_type="transfer")
        proposal = releve.propose_account(transaction, -500000, "adn-group", None, (), ())
        self.assertEqual(proposal["why"], "Placement ou frais financiers ?")
