"""Spec 005 — factures groupées, avoirs vendeur, connexion Bouygues par l'API. PDF, Amazon et navigateur simulés."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import amazon  # noqa: E402
import decision  # noqa: E402
import telecom  # noqa: E402
from test_004_connexion import Context, Page, api_response, end_after, make  # noqa: E402

FIXTURES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")


def fixture(name):
    with open(os.path.join(FIXTURES, name), encoding="utf-8") as handle:
        return handle.read()


GROUPED = fixture("amazon_invoices_407-4567108-5291564.txt")
CREDIT = fixture("amazon_credit_402-1401898-6041942.txt")
ORDER = "407-4567108-5291564"
CREDIT_ORDER = "402-1401898-6041942"
REF = "PEGP3C88A2EFLZ5Y"


def tx(id, amount, order=ORDER, ref=REF, side="debit"):
    return {"id": id, "amount": amount, "side": side, "reference": f"{order} AMZN Mktp FR {ref}",
            "label": "AMAZON PAYMENTS EUROPE S  C  A", "settled_at": "2026-11-20T10:00:00.000Z",
            "emitted_at": "2026-11-20T09:00:00.000Z", "attachment_ids": []}


def doc(path, text):
    return amazon.Document.from_text(path, text)


def finder(documents):
    return lambda order: documents


class C1FacturesGroupees(unittest.TestCase):
    def test_un_pdf_deux_factures(self):
        self.assertEqual(amazon.parse_invoices(GROUPED), [(REF, 13.99), (REF, 28.98)])

    def test_pdf_simple_inchange(self):
        text = "Facture\nRéférence de paiement 1JTXNXF887QYEJWP\nTotal à payer 8,99 €\nFacture Total 8,99 €\n"
        self.assertEqual(amazon.parse_invoices(text), [("1JTXNXF887QYEJWP", 8.99)])

    def test_somme_egale_au_debit_ok_un_seul_fichier(self):
        found = amazon.find_invoice(tx("a", 42.97), finder([doc("g.pdf", GROUPED)]))
        self.assertEqual(found["kind"], "ok")
        self.assertEqual(found["files"], ["g.pdf"])
        self.assertAlmostEqual(found["total"], 42.97)

    def test_somme_differente_partielle_avec_le_detail(self):
        found = amazon.find_invoice(tx("a", 50.0), finder([doc("g.pdf", GROUPED)]))
        self.assertEqual(found["kind"], "partial")
        item = amazon.decision_item(tx("a", 50.0), found)
        self.assertIn("2 factures : 13,99 € + 28,98 € = 42,97 € sur 50,00 € débités", item["cause"])
        self.assertEqual(item["choices"], [decision.ATTACH, decision.RETRY])

    def test_deux_pdf_distincts_meme_reference_somme_et_deux_fichiers(self):
        one = "Référence de paiement %s\nTotal à payer 13,99 €\n" % REF
        two = "Référence de paiement %s\nTotal à payer 28,98 €\n" % REF
        found = amazon.find_invoice(tx("a", 42.97), finder([doc("1.pdf", one), doc("2.pdf", two)]))
        self.assertEqual((found["kind"], found["files"]), ("ok", ["1.pdf", "2.pdf"]))

    def test_ancien_format_de_tuple_toujours_accepte(self):
        found = amazon.find_invoice(tx("a", 13.99), finder([("x.pdf", REF, 13.99)]))
        self.assertEqual((found["kind"], found["file"]), ("ok", "x.pdf"))

    def test_l_etape_joint_chaque_pdf_une_fois(self):
        calls = []
        step = amazon.AmazonStep("adn-dev", 2026, 11, lambda t, path, name: calls.append(path) or True,
                                 report=None, invoices_for_order=finder([doc("g.pdf", GROUPED)]),
                                 transactions=[tx("a", 42.97)])
        found = step.find(tx("a", 42.97))
        self.assertTrue(step._attach(tx("a", 42.97), found))
        self.assertEqual(calls, ["g.pdf"])


class C2AvoirVendeur(unittest.TestCase):
    refund = tx("r", 10.90, order=CREDIT_ORDER, ref="ABCDEFGHIJ12", side="credit")

    def test_lecture_de_l_avoir_reel(self):
        document = doc("c.pdf", CREDIT)
        self.assertFalse(document.has_reference)
        self.assertIn(CREDIT_ORDER, document.orders)
        self.assertTrue(document.credit)
        self.assertEqual(document.amounts[0], 10.90)

    def test_avoir_exact_joint_automatiquement(self):
        found = amazon.find_invoice(self.refund, finder([doc("c.pdf", CREDIT)]))
        self.assertEqual((found["kind"], found["file"]), ("ok", "c.pdf"))

    def test_montant_different_decision_avec_joindre_quand_meme(self):
        refund = tx("r", 12.0, order=CREDIT_ORDER, ref="ABCDEFGHIJ12", side="credit")
        found = amazon.find_invoice(refund, finder([doc("c.pdf", CREDIT)]))
        self.assertEqual(found["kind"], "noref")
        item = amazon.decision_item(refund, found)
        self.assertIn("montant du document (10,90 €) diffère de 12,00 €", item["cause"])
        self.assertEqual(item["choices"], [decision.ATTACH, decision.RETRY])
        self.assertEqual(item["attachLabel"], "Joindre quand même")

    def test_numero_de_commande_absent_decision(self):
        text = CREDIT.replace(CREDIT_ORDER, "000-0000000-0000000")
        found = amazon.find_invoice(self.refund, finder([doc("c.pdf", text)]))
        self.assertEqual(found["kind"], "noref")
        self.assertIn("ne cite pas le numéro de la commande", amazon.decision_item(self.refund, found)["cause"])

    def test_document_deja_joint_non_reutilise(self):
        found = amazon.find_invoice(self.refund, finder([doc("c.pdf", CREDIT)]), used={"c.pdf"})
        self.assertEqual(found["kind"], "noref")
        self.assertIn("déjà joint", amazon.decision_item(self.refund, found)["cause"])

    def test_deux_remboursements_identiques_un_seul_automatique(self):
        calls = []
        second = tx("r2", 10.90, order=CREDIT_ORDER, ref="ZZZZZZZZZZ12", side="credit")
        step = amazon.AmazonStep("adn-dev", 2026, 11, lambda t, p, n: calls.append(t["id"]) or True,
                                 report=None, invoices_for_order=finder([doc("c.pdf", CREDIT)]))
        first = step.find(self.refund)
        self.assertEqual(first["kind"], "ok")
        step._attach(self.refund, first)
        self.assertEqual(step.find(second)["kind"], "noref")

    def test_un_avoir_n_est_pas_pris_pour_un_debit(self):
        debit = tx("d", 10.90, order=CREDIT_ORDER, ref="ABCDEFGHIJ12")
        found = amazon.find_invoice(debit, finder([doc("c.pdf", CREDIT)]))
        self.assertEqual(found["kind"], "noref")

    def test_facture_vendeur_sans_reference_pour_un_debit(self):
        text = ("Rechnung\nRechnungsbetrag: 10,90 €\nAmazon-Bestell-Nr.: %s\n" % CREDIT_ORDER)
        debit = tx("d", 10.90, order=CREDIT_ORDER, ref="ABCDEFGHIJ12")
        found = amazon.find_invoice(debit, finder([doc("f.pdf", text)]))
        self.assertEqual(found["kind"], "ok")

    def test_la_reference_de_paiement_garde_la_priorite(self):
        found = amazon.find_invoice(tx("a", 42.97), finder([doc("c.pdf", CREDIT), doc("g.pdf", GROUPED)]))
        self.assertEqual((found["kind"], found["files"]), ("ok", ["g.pdf"]))


SELLER_INVOICE = """RECHNUNG
Amazon-Bestell-Nr.: 402-1401898-6041942
Rechnungsbetrag: 30,00 €
Aucun avoir ne sera émis sans retour du produit.
"""
SELLER_CREDIT_25 = """STORNO-RECHNUNG
Amazon-Bestell-Nr.: 402-1401898-6041942
1 -9,08 € 20,00 % -10,90 € -10,90 €
1 -11,75 € 20,00 % -14,10 € -14,10 €
Rechnungsbetrag: -25,00 €
"""


class Revue005(unittest.TestCase):
    """Constats de la relecture de la spec 005."""

    def refund(self, amount):
        return tx("r", amount, order=CREDIT_ORDER, ref="ABCDEFGHIJ12", side="credit")

    def test_ligne_d_article_negative_ne_remplace_pas_le_total(self):
        found = amazon.find_invoice(self.refund(10.90), finder([doc("c25.pdf", SELLER_CREDIT_25)]))
        self.assertNotEqual(found["kind"], "ok")

    def test_mot_avoir_dans_une_phrase_ne_fait_pas_un_avoir(self):
        self.assertFalse(doc("f.pdf", SELLER_INVOICE).credit)
        found = amazon.find_invoice(self.refund(30.0), finder([doc("f.pdf", SELLER_INVOICE)]))
        self.assertNotEqual(found["kind"], "ok")

    def test_joindre_quand_meme_propose_le_document_du_bon_type(self):
        documents = [doc("f.pdf", SELLER_INVOICE), doc("c.pdf", CREDIT)]
        found = amazon.find_invoice(self.refund(12.0), finder(documents))
        self.assertEqual((found["kind"], found["file"]), ("noref", "c.pdf"))

    def test_meme_facture_listee_deux_fois_comptee_une_fois(self):
        found = amazon.find_invoice(tx("a", 42.97), finder([doc("1.pdf", GROUPED), doc("2.pdf", GROUPED)]))
        self.assertEqual((found["kind"], found["total"]), ("ok", 42.97))

    def test_echec_partiel_de_l_ajout_jamais_deux_fois_le_meme_pdf(self):
        sent, fail = [], {"2.pdf"}

        def attach(transaction, path, name):
            sent.append(path)
            if path in fail:
                fail.discard(path)
                return False
            return True
        step = amazon.AmazonStep.__new__(amazon.AmazonStep)
        step.attach, step._attached, step._used = attach, {}, set()
        step._used_units, step._done, step._claimed = set(), set(), set()
        found = {"kind": "ok", "files": ["1.pdf", "2.pdf"], "file": "1.pdf"}
        self.assertFalse(step._attach({"id": "t"}, found))
        self.assertTrue(step._attach({"id": "t"}, found))
        self.assertEqual(sent, ["1.pdf", "2.pdf", "2.pdf"])
        cause = amazon.decision_item(tx("t", 42.97), dict(found, order=ORDER, total=42.97))["cause"]
        self.assertIn("l'ajout dans Qonto a échoué", cause)


class Row:
    def __init__(self, visible_after_polls=None, page=None):
        self.waits = 0
        self.visible_after = visible_after_polls
        self.page = page

    def wait_for(self, state=None, timeout=None):
        self.waits += 1
        assert timeout == 30000
        if self.visible_after is None or self.page.gotos == [] and self.visible_after > 0:
            raise TimeoutError("row")

    def get_by_text(self, *_, **__):
        raise RuntimeError("clic atteint")


class Locator:
    def __init__(self, row):
        self.first = row

    def filter(self, **_):
        return self

    def __getattr__(self, _):
        return lambda *a, **k: self


class BouyguesPage(Page):
    def __init__(self, row_factory):
        super().__init__(telecom.BOUYGUES_HOME)
        self.row = row_factory(self)

    def locator(self, *_):
        return Locator(self.row)

    def expect_download(self, **_):
        raise RuntimeError("clic atteint")


class C3Bouygues(unittest.TestCase):
    DASHBOARD = "https://www.bouyguestelecom.fr/mon-compte/dashboard"

    def test_adresse_mon_compte_sans_reponse_api_aucune_navigation(self):
        site = []
        for url in (self.DASHBOARD, "https://www.bouyguestelecom.fr/mon-compte/all/callback.html",
                    "https://www.mon-compte.bouyguestelecom.fr/cas/login"):
            page = Page(url, end_after(40, lambda p: site[0].__setattr__("_response", object())))
            site[:] = [make(telecom.BouyguesBrowser, page)]
            site[0]._wait_login()
            self.assertEqual(page.gotos, [], url)

    def test_reponse_api_200_authentifiee_une_navigation(self):
        context = Context()
        site = []

        def script(page, polls):
            if polls == 6:
                context.handlers[0](api_response(page))
            if page.gotos:
                site[0]._response = object()
        page = Page("https://oauth2.bouyguestelecom.fr/code", script)
        site.append(make(telecom.BouyguesBrowser, page, context))
        site[0]._watch()
        site[0]._wait_login()
        self.assertEqual(page.gotos, [telecom.BOUYGUES_HOME])

    def test_reponses_qui_ne_prouvent_rien(self):
        for kwargs in ({"status": 401}, {"headers": {}}, {"url": "https://www.bouyguestelecom.fr/api/x"}):
            context = Context()
            site = make(telecom.BouyguesBrowser, Page(self.DASHBOARD), context)
            site._watch()
            site._begin_wait()
            context.handlers[0](api_response(site._page, **kwargs))
            self.assertFalse(site._connected(), kwargs)

    def test_en_tete_authorization_insensible_a_la_casse(self):
        context = Context()
        site = make(telecom.BouyguesBrowser, Page(self.DASHBOARD), context)
        site._watch()
        context.handlers[0](api_response(site._page, headers={"Authorization": "Bearer x"}))
        self.assertTrue(site._connected())

    def test_preuve_effacee_au_chargement_puis_gardee_pendant_l_attente(self):
        """Revue 005 : la preuve vue en chargeant « Mes factures » compte (session déjà valide)."""
        context = Context()

        class Loading(Page):
            def goto(self, url, **_):
                super().goto(url)
                if url == telecom.BOUYGUES_HOME and self.emit:
                    context.handlers[0](api_response(self))
        page = Loading(self.DASHBOARD)
        page.emit = False
        site = make(telecom.BouyguesBrowser, page, context)
        site.session.page = lambda _name: page
        site._watch()
        context.handlers[0](api_response(page))          # preuve d'avant : effacée par le chargement
        site._goto_home()
        self.assertFalse(site._connected())
        page.emit = True                                 # session valide : l'API répond au chargement
        site._goto_home()
        site._begin_wait()
        self.assertTrue(site._connected())

    def test_journal_des_adresses_sans_parametres(self):
        import contextlib
        import io
        page = Page("https://oauth2.bouyguestelecom.fr/login?code=SECRET&state=abc",
                    end_after(3, lambda p: setattr(p, "url", self.DASHBOARD + "?token=SECRET")))
        site = make(telecom.BouyguesBrowser, page)
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            site._begin_wait()
            for _ in range(4):
                page.wait_for_timeout(0)
                site._each_poll()
        out = buffer.getvalue()
        self.assertIn("oauth2.bouyguestelecom.fr/login", out)
        self.assertIn("www.bouyguestelecom.fr/mon-compte/dashboard", out)
        self.assertNotIn("SECRET", out)
        self.assertNotIn("?", out)

    def test_tableau_absent_un_rechargement_puis_erreur_claire(self):
        page = BouyguesPage(lambda p: Row(None, p))
        site = make(telecom.BouyguesBrowser, page)
        site._dates["42"] = telecom.datetime(2026, 11, 27).date()
        with self.assertRaises(IOError) as error:
            site.download("42", "/tmp")
        self.assertEqual(page.gotos, [telecom.BOUYGUES_HOME])
        self.assertEqual(page.row.waits, 2)
        self.assertEqual(str(error.exception),
                         "Facture Bouygues du 27/11/2026 : la page Mes factures ne s'affiche pas")

    def test_tableau_present_aucun_rechargement(self):
        page = BouyguesPage(lambda p: Row(0, p))
        site = make(telecom.BouyguesBrowser, page)
        page.url = telecom.BOUYGUES_HOME
        with self.assertRaises(RuntimeError):       # le clic « Télécharger » est atteint
            site.download("42", "/tmp")
        self.assertEqual(page.gotos, [])

    def test_tableau_apparu_apres_rechargement_le_clic_est_atteint(self):
        page = BouyguesPage(lambda p: Row(1, p))
        site = make(telecom.BouyguesBrowser, page)
        page.url = telecom.BOUYGUES_HOME
        with self.assertRaises(RuntimeError):
            site.download("42", "/tmp")
        self.assertEqual(page.gotos, [telecom.BOUYGUES_HOME])


if __name__ == "__main__":
    unittest.main()
