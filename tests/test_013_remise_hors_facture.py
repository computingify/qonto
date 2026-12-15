"""Spec 013 — remise Amazon absente d'une facture de vendeur. Amazon, Chrome et Qonto sont simulés."""

import contextlib
import io
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import amazon  # noqa: E402
import decision  # noqa: E402
from test_012_amazon_par_commande import (C2_ORDER, C2_TXS, ORD, Report, debit, doc, documents,  # noqa: E402
                                          fixture)

SUMMARY_TEXT = fixture("amazon_406-0856030-9081921_recapitulatif.txt")


class Recorder:
    """Lecteur de récapitulatif et producteur de PDF simulés, qui comptent leurs appels."""

    def __init__(self, summary, pdf_fails=False):
        self.summary, self.pdf_fails = summary, pdf_fails
        self.reads, self.pdfs = [], []

    def read(self, order):
        self.reads.append(order)
        if isinstance(self.summary, Exception):
            raise self.summary
        return self.summary

    def pdf(self, order, dest):
        self.pdfs.append(order)
        if self.pdf_fails:
            raise IOError("Chrome n'a pas pu imprimer")
        with open(dest, "wb") as handle:
            handle.write(b"%PDF-1.4 recapitulatif")


def step_for(transactions, invoices, recorder, month=12):
    attached = []

    def attach(transaction, path, name):
        attached.append((transaction["id"], os.path.basename(path)))
        return True
    step = amazon.AmazonStep("adn-dev", 2026, month, attach, Report(), invoices_for_order=lambda o: invoices.get(o, []),
                             transactions=transactions, order_summary=recorder.read, summary_pdf=recorder.pdf)
    return step, attached


C2_SUMMARY = {"total": 632.43, "discount": 10.47}


class LecteurDeRecapitulatif(unittest.TestCase):
    def test_fixture_reelle(self):
        self.assertEqual(amazon.parse_order_summary(SUMMARY_TEXT), {"total": 632.43, "discount": 10.47})
        self.assertEqual(amazon.parse_order_summary(SUMMARY_TEXT, C2_ORDER)["total"], 632.43)

    def test_sans_bon_de_reduction(self):
        text = f"Numéro de commande {ORD}\nMontant total TTC : \n12,50 €\n"
        self.assertEqual(amazon.parse_order_summary(text), {"total": 12.5, "discount": None})

    def test_illisible(self):
        self.assertIsNone(amazon.parse_order_summary(""))
        self.assertIsNone(amazon.parse_order_summary(None))
        self.assertIsNone(amazon.parse_order_summary("Montant total TTC : \n12,50 €"))           # pas de n° de commande
        self.assertIsNone(amazon.parse_order_summary(f"Numéro de commande {ORD}\nTotal : 12,50 €"))  # pas de total TTC
        self.assertIsNone(amazon.parse_order_summary(SUMMARY_TEXT, ORD))                          # autre commande


class G1CommandeReelle(unittest.TestCase):
    def setUp(self):
        self.docs = documents(C2_ORDER, range(1, 8))
        self.rec = Recorder(C2_SUMMARY)

    def test_les_six_debits_joints_le_159_72_avec_le_recapitulatif(self):
        step, attached = step_for(C2_TXS, {C2_ORDER: self.docs}, self.rec)
        self.assertEqual(step.prepare(), [])
        self.assertEqual(step.joined, 6)
        by = {}
        for t, name in attached:
            by.setdefault(t, set()).add(name)
        self.assertEqual(by["t159"], {f"{C2_ORDER}_4.pdf", f"{C2_ORDER}_5.pdf", f"Amazon_{C2_ORDER}_recapitulatif.pdf"})
        self.assertEqual(set(by), {t["id"] for t in C2_TXS})
        self.assertEqual(sum(1 for _, n in attached if n.endswith("recapitulatif.pdf")), 1)
        self.assertEqual(self.rec.reads, [C2_ORDER])
        self.assertEqual(self.rec.pdfs, [C2_ORDER])

    def test_ecart_justifie_par_le_recapitulatif_joint_sans_avertissement(self):
        step, _ = step_for(C2_TXS, {C2_ORDER: self.docs}, self.rec)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            step.prepare()
        self.assertEqual(step.report.warnings, [])
        self.assertEqual(step.report.errors, [])
        self.assertIn("remise Amazon de 1,22 € absente des factures, récapitulatif joint", out.getvalue())

    def test_les_debits_hors_periode_gardent_leurs_factures_et_ne_recoivent_rien(self):
        txs = [dict(t, settled_at="2026-11-30T10:00:00.000Z", emitted_at="2026-11-30T09:00:00.000Z")
               if t["id"] in ("t209", "t25") else t for t in C2_TXS]
        step, attached = step_for(txs, {C2_ORDER: self.docs}, self.rec)
        self.assertEqual(step.prepare(), [])
        self.assertEqual(sorted({t for t, _ in attached}), ["t129", "t159", "t21", "t87"])
        self.assertIn(("t159", f"Amazon_{C2_ORDER}_recapitulatif.pdf"), attached)

    def test_debit_deja_justifie_compte_comme_connu(self):
        txs = [dict(t, attachment_ids=["x"]) if t["id"] == "t209" else t for t in C2_TXS]
        step, attached = step_for(txs, {C2_ORDER: self.docs}, self.rec)
        self.assertEqual(step.prepare(), [])
        self.assertNotIn("t209", {t for t, _ in attached})
        self.assertEqual({t for t, n in attached if n.endswith("recapitulatif.pdf")}, {"t159"})

    def test_pdf_impossible_les_factures_sont_jointes_et_le_rapport_le_signale(self):
        rec = Recorder(C2_SUMMARY, pdf_fails=True)
        step, attached = step_for(C2_TXS, {C2_ORDER: self.docs}, rec)
        self.assertEqual(step.prepare(), [])
        got = {n for t, n in attached if t == "t159"}
        self.assertEqual(got, {f"{C2_ORDER}_4.pdf", f"{C2_ORDER}_5.pdf"})
        text = " ".join(" ".join(w) for w in step.report.warnings)
        self.assertIn("PDF du récapitulatif Amazon impossible", text)
        self.assertIn("remise Amazon de 1,22 € absente des factures, récapitulatif non joint", text)
        self.assertIn("159,72 € le", text)

    def test_total_du_recapitulatif_different_de_la_somme_des_debits_decision(self):
        rec = Recorder({"total": 631.0, "discount": 10.47})
        step, attached = step_for(C2_TXS, {C2_ORDER: self.docs}, rec)
        (transaction, found), = step.prepare()
        self.assertEqual((transaction["id"], found["kind"]), ("t159", "partial"))
        self.assertNotIn("t159", {t for t, _ in attached})

    def test_ecart_plus_grand_que_le_bon_de_reduction_decision(self):
        rec = Recorder({"total": 632.43, "discount": 1.0})
        step, attached = step_for(C2_TXS, {C2_ORDER: self.docs}, rec)
        (transaction, found), = step.prepare()
        self.assertEqual(found["kind"], "partial")
        self.assertNotIn("t159", {t for t, _ in attached})
        item = amazon.decision_item(transaction, found)
        self.assertIn("3 factures : 22,97 € + 97,49 € + 40,48 € = 160,94 € sur 159,72 € débités", item["cause"])
        self.assertIn("remise de 1,00 €", item["cause"])

    def test_recapitulatif_sans_bon_de_reduction_decision(self):
        step, _ = step_for(C2_TXS, {C2_ORDER: self.docs}, Recorder({"total": 632.43, "discount": None}))
        (_, found), = step.prepare()
        self.assertEqual(found["kind"], "partial")

    def test_debit_manquant_decision(self):
        """Un débit de la commande qui n'est pas connu de Qonto : la somme des débits n'est plus P."""
        step, attached = step_for([t for t in C2_TXS if t["id"] != "t21"], {C2_ORDER: self.docs}, self.rec)
        pending = step.prepare()
        self.assertNotIn("t159", {t for t, _ in attached})
        self.assertIn("t159", [t["id"] for t, _ in pending])

    def test_facture_manquante_decision(self):
        step, attached = step_for(C2_TXS, {C2_ORDER: self.docs[:3] + self.docs[3:4]}, self.rec)
        step.prepare()
        self.assertFalse(any(n.endswith("recapitulatif.pdf") for _, n in attached))

    def test_decision_sans_remise_lue_quand_le_recapitulatif_n_a_pas_ete_lu(self):
        step, _ = step_for(C2_TXS, {C2_ORDER: self.docs}, Recorder(None))
        (transaction, found), = step.prepare()
        self.assertNotIn("remise", amazon.decision_item(transaction, found)["cause"])


class G1Illisible(unittest.TestCase):
    def test_recapitulatif_illisible_decision_et_erreur(self):
        rec = Recorder(None)
        step, attached = step_for(C2_TXS, {C2_ORDER: documents(C2_ORDER, range(1, 8))}, rec)
        (transaction, found), = step.prepare()
        self.assertEqual(found["kind"], "partial")
        self.assertNotIn("t159", {t for t, _ in attached})
        self.assertEqual(len(step.report.errors), 1)
        self.assertIn("Récapitulatif de commande Amazon illisible", step.report.errors[0][0])
        self.assertEqual(amazon.decision_item(transaction, found)["choices"], [decision.ATTACH, decision.RETRY])

    def test_lecture_en_erreur_meme_traitement(self):
        step, _ = step_for(C2_TXS, {C2_ORDER: documents(C2_ORDER, range(1, 8))}, Recorder(IOError("réseau")))
        (_, found), = step.prepare()
        self.assertEqual(found["kind"], "partial")
        self.assertEqual(len(step.report.errors), 1)


class G1Cas(unittest.TestCase):
    def two_debits(self, units):
        docs = [doc(f"{i}.pdf", f"{'XYZW'[i - 1] * 12}", f"N{i}", total) for i, total in enumerate(units, 1)]
        return docs

    def test_deux_debits_capables_d_absorber_decision_rien_de_joint(self):
        docs = self.two_debits([6.0, 4.5, 5.5, 4.5])
        txs = [debit("a", 10.0, ORD, "QQQQQQQQQQQQ"), debit("b", 10.0, ORD, "RRRRRRRRRRRR")]
        rec = Recorder({"total": 20.0, "discount": 0.5})
        step, attached = step_for(txs, {ORD: docs}, rec)
        pending = step.prepare()
        self.assertEqual(attached, [])
        self.assertEqual(sorted(t["id"] for t, _ in pending), ["a", "b"])
        self.assertEqual(rec.reads, [ORD])          # une seule lecture par commande
        self.assertFalse(rec.pdfs)

    def test_un_debit_exact_joint_d_abord_l_autre_absorbe_l_ecart(self):
        docs = [doc("1.pdf", "XXXXXXXXXXXX", "N1", 10.0), doc("2.pdf", "YYYYYYYYYYYY", "N2", 10.5)]
        txs = [debit("a", 10.0, ORD, "XXXXXXXXXXXX"), debit("b", 10.0, ORD, "YYYYYYYYYYYY")]
        step, attached = step_for(txs, {ORD: docs}, Recorder({"total": 20.0, "discount": 0.5}))
        self.assertEqual(step.prepare(), [])
        self.assertEqual(sorted((t, n) for t, n in attached if t == "a"), [("a", "1.pdf")])
        self.assertEqual(sorted(n for t, n in attached if t == "b"), ["2.pdf", f"Amazon_{ORD}_recapitulatif.pdf"])

    def test_repartition_exacte_le_recapitulatif_n_est_jamais_lu(self):
        docs = [doc("1.pdf", "XXXXXXXXXXXX", "N1", 10.0), doc("2.pdf", "YYYYYYYYYYYY", "N2", 20.0)]
        txs = [debit("a", 10.0, ORD, "XXXXXXXXXXXX"), debit("b", 20.0, ORD, "YYYYYYYYYYYY")]
        rec = Recorder({"total": 30.0, "discount": 1.0})
        step, attached = step_for(txs, {ORD: docs}, rec)
        self.assertEqual(step.prepare(), [])
        self.assertEqual(rec.reads, [])
        self.assertEqual(len(attached), 2)

    def test_sans_ecart_pas_de_lecture(self):
        """Factures au total inférieur aux débits : aucun écart possible, le récapitulatif n'est pas lu."""
        docs = [doc("1.pdf", "XXXXXXXXXXXX", "N1", 10.0)]
        rec = Recorder({"total": 12.0, "discount": 1.0})
        step, _ = step_for([debit("a", 12.0, ORD, "XXXXXXXXXXXX")], {ORD: docs}, rec)
        (_, found), = step.prepare()
        self.assertEqual(found["kind"], "partial")
        self.assertEqual(rec.reads, [])

    def test_plan_gap_pur(self):
        docs = [doc("1.pdf", "XXXXXXXXXXXX", "N1", 10.0), doc("2.pdf", "YYYYYYYYYYYY", "N2", 21.0)]
        txs = [debit("a", 10.0, ORD, "XXXXXXXXXXXX"), debit("b", 20.0, ORD, "YYYYYYYYYYYY")]
        units = amazon.order_units(docs)
        result = amazon.plan_gap(txs, units, {"total": 30.0, "discount": 1.0}, ORD)
        self.assertEqual((result["state"], result["gap"]), ("ok", 1.0))
        self.assertEqual({k: ([u.path for u in s], a) for k, (s, a) in result["plan"].items()},
                         {"a": (["1.pdf"], False), "b": (["2.pdf"], True)})
        # une facture déjà jointe à un autre débit n'est pas réattribuée
        self.assertEqual(amazon.plan_gap(txs, units, {"total": 30.0, "discount": 1.0}, ORD, {"2.pdf": "a"})["state"], "none")
        # écart nul ou négatif
        self.assertEqual(amazon.plan_gap(txs, units, {"total": 31.0, "discount": 1.0}, ORD)["state"], "none")

    def test_sans_lecteur_injecte_aucun_changement(self):
        docs = documents(C2_ORDER, range(1, 8))
        found = amazon.find_invoice(C2_TXS[-1], lambda o: docs, siblings=C2_TXS)
        self.assertEqual(found["kind"], "partial")


if __name__ == "__main__":
    unittest.main()


class G1Relecture(unittest.TestCase):
    """Corrections après relecture : reconnexion, « Réessayer », pièce refusée, remise citée à bon escient."""

    def setUp(self):
        self.docs = documents(C2_ORDER, range(1, 8))

    def test_la_remise_n_est_pas_citee_quand_il_manque_un_debit(self):
        step, _ = step_for(C2_TXS, {C2_ORDER: self.docs}, Recorder({"total": 631.0, "discount": 10.47}))
        (transaction, found), = step.prepare()
        self.assertNotIn("remise", amazon.decision_item(transaction, found)["cause"])

    def test_reessayer_relit_le_recapitulatif(self):
        rec = Recorder(IOError("délai dépassé"))
        step, attached = step_for(C2_TXS, {C2_ORDER: self.docs}, rec)
        (transaction, found), = step.prepare()
        self.assertEqual(found["kind"], "partial")
        rec.summary = C2_SUMMARY
        found = step.find(transaction, refresh=True)
        self.assertEqual((found["kind"], found.get("gap")), ("ok", 1.22))
        self.assertEqual(rec.reads, [C2_ORDER, C2_ORDER])

    def test_recapitulatif_refuse_par_qonto_les_factures_restent_jointes(self):
        attached = []

        def attach(transaction, path, name):
            if name.endswith("_recapitulatif.pdf"):
                return False
            attached.append((transaction["id"], name))
            return True
        rec = Recorder(C2_SUMMARY)
        step = amazon.AmazonStep("adn-dev", 2026, 12, attach, Report(),
                                 invoices_for_order=lambda o: self.docs if o == C2_ORDER else [],
                                 transactions=C2_TXS, order_summary=rec.read, summary_pdf=rec.pdf)
        self.assertEqual(step.prepare(), [])
        self.assertIn(("t159", f"{C2_ORDER}_4.pdf"), attached)
        text = " ".join(" ".join(w) for w in step.report.warnings)
        self.assertIn("remise Amazon de 1,22 € absente des factures, récapitulatif non joint", text)


class FakeBrowser:
    def __init__(self, fails):
        self.fails, self.opened = fails, []

    def order_summary(self, order):
        if self.fails:
            self.fails -= 1
            raise amazon.AmazonLoginRequired()
        return SUMMARY_TEXT, b"%PDF-1.4 page lue"

    def open_summary(self, order):
        self.opened.append(order)


class ReconnexionDuRecapitulatif(unittest.TestCase):
    def test_connexion_redemandee_puis_lecture_et_pdf_de_la_meme_page(self):
        fake = FakeBrowser(fails=1)
        original = amazon.browser
        amazon.browser = lambda: fake
        try:
            step = amazon.AmazonStep("adn-dev", 2026, 12, lambda *a: True, Report(), transactions=[])
            self.assertEqual(step._read_order_summary(C2_ORDER), C2_SUMMARY)
            dest = os.path.join(step._tmp, "r.pdf")
            step._make_summary_pdf(C2_ORDER, dest)
        finally:
            amazon.browser = original
        self.assertEqual(fake.opened, [C2_ORDER])
        with open(dest, "rb") as handle:
            self.assertEqual(handle.read(), b"%PDF-1.4 page lue")

    def test_pdf_absent_de_la_lecture_erreur_sans_seconde_requete(self):
        step = amazon.AmazonStep("adn-dev", 2026, 12, lambda *a: True, Report(), transactions=[])
        with self.assertRaises(IOError):
            step._make_summary_pdf(C2_ORDER, os.path.join(step._tmp, "r.pdf"))

    def test_attente_de_connexion_terminee_seulement_sur_le_recapitulatif(self):
        class Page:
            url = ""
        b = amazon.AmazonBrowser(session=object())
        b._page = Page()
        b._summary_order = C2_ORDER
        for url, ok in [("https://www.amazon.fr/your-orders/orders", False),
                        ("https://www.amazon.fr/ap/signin?max_auth_age=3600", False),
                        ("https://evil.example/gp/css/summary/print.html", False),
                        (amazon.SUMMARY_URL.format(C2_ORDER), True)]:
            Page.url = url
            self.assertEqual(b._logged_in(), ok, url)
        b._summary_order = None
        Page.url = "https://www.amazon.fr/your-orders/orders"
        self.assertTrue(b._logged_in())
