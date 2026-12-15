"""Spec 012 — factures Amazon rapprochées par commande et par somme exacte. Amazon et Qonto sont simulés."""

import datetime
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import amazon  # noqa: E402
import decision  # noqa: E402

FIXTURES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")


def fixture(name):
    with open(os.path.join(FIXTURES, name), encoding="utf-8") as handle:
        return handle.read()


def tx(id, amount, reference, date="2026-12-11", side="debit", label="AMAZON PAYMENTS EUROPE S  C  A"):
    return {"id": id, "amount": amount, "side": side, "reference": reference, "label": label,
            "settled_at": date + "T10:00:00.000Z", "emitted_at": date + "T09:00:00.000Z", "attachment_ids": []}


def debit(id, amount, order, ref, **kw):
    return tx(id, amount, f"{order} AMZN Mktp FR {ref}", **kw)


class Report:
    def __init__(self):
        self.errors, self.warnings = [], []

    def error(self, *a):
        self.errors.append(a)

    def warning(self, *a):
        self.warnings.append(a)


def make_step(transactions, invoices=None, history=None, month=12, year=2026, summary=lambda order: None):
    attached = []

    def attach(transaction, path, name):
        attached.append((transaction["id"], path))
        return True
    step = amazon.AmazonStep("adn-dev", year, month, attach, Report(),
                             invoices_for_order=lambda order: (invoices or {}).get(order, []),
                             transactions=transactions, order_history=history, order_summary=summary)
    return step, attached


def documents(order, names):
    return [amazon.Document.from_text(f"{order}_{n}.pdf", fixture(f"amazon_{order}_{n}.txt")) for n in names]


# --- C1 : références de paiement croisées (commande 406-3780809-0517145) ------------------------------

C1_ORDER = "406-3780809-0517145"
C1_TXS = [debit("a", 7.95, C1_ORDER, "3BV4DZJVDT6CGVF7"),
          debit("b", 112.99, C1_ORDER, "KMPL15NNBFN2PYCV"),
          debit("c", 15.9, C1_ORDER, "1UA2Z9PX9FZHB0E3")]


class C1ReferencesCroisees(unittest.TestCase):
    def test_trois_debits_trois_factures_au_montant(self):
        step, attached = make_step(C1_TXS, {C1_ORDER: documents(C1_ORDER, [1, 2, 3])})
        self.assertEqual(step.prepare(), [])
        self.assertEqual(sorted(attached), [("a", f"{C1_ORDER}_1.pdf"), ("b", f"{C1_ORDER}_2.pdf"),
                                            ("c", f"{C1_ORDER}_3.pdf")])
        self.assertEqual(step.joined, 3)

    def test_la_reference_croisee_n_est_plus_prise_pour_un_montant_partiel(self):
        docs = documents(C1_ORDER, [1, 2, 3])
        found = amazon.find_invoice(C1_TXS[1], lambda o: docs, siblings=C1_TXS)
        self.assertEqual((found["kind"], found["files"], found["total"]), ("ok", [f"{C1_ORDER}_2.pdf"], 112.99))
        found = amazon.find_invoice(C1_TXS[2], lambda o: docs, siblings=C1_TXS)
        self.assertEqual((found["kind"], found["files"]), ("ok", [f"{C1_ORDER}_3.pdf"]))

    def test_un_debit_d_une_autre_periode_chaque_debit_seul(self):
        """Pas de répartition complète (un débit hors période) : chacun seul, au montant exact unique."""
        docs = documents(C1_ORDER, [1, 2, 3])
        absent = debit("z", 50.0, C1_ORDER, "ZZZZZZZZZZZZ")
        found = amazon.find_invoice(C1_TXS[1], lambda o: docs, siblings=C1_TXS + [absent])
        self.assertEqual((found["kind"], found["files"]), ("ok", [f"{C1_ORDER}_2.pdf"]))
        self.assertNotEqual(amazon.find_invoice(absent, lambda o: docs, siblings=C1_TXS + [absent])["kind"], "ok")


# --- C2 : commande 406-0856030-9081921 -----------------------------------------------------------------

C2_ORDER = "406-0856030-9081921"
C2_TXS = [debit("t209", 209.23, C2_ORDER, "6VHKQIDZ5C91MWKD", date="2026-12-01"),
          debit("t25", 25.22, C2_ORDER, "4BSI0FNWIYSOC9EQ", date="2026-12-01"),
          debit("t87", 87.28, C2_ORDER, "48T39TSB20CSOAW5", date="2026-12-01"),
          debit("t129", 129.82, C2_ORDER, "30V0JF24MSCTSZ9J", date="2026-12-01"),
          debit("t21", 21.16, C2_ORDER, "5FXN1KYN4MN6KI9V", date="2026-12-01"),
          debit("t159", 159.72, C2_ORDER, "6ZCVKZ9AOMCN3IUI", date="2026-12-01")]


class C2VendeurAnglais(unittest.TestCase):
    def setUp(self):
        self.docs = documents(C2_ORDER, range(1, 8))

    def test_pdf_4_lu_a_40_48(self):
        self.assertEqual(self.docs[3].invoices, [(None, 40.48)])
        self.assertIn(C2_ORDER, self.docs[3].orders)
        self.assertEqual(amazon.parse_invoices(fixture(f"amazon_{C2_ORDER}_4.txt")), [(None, 40.48)])

    def test_les_cinq_debits_justes_restent_joints_le_dernier_en_decision(self):
        step, attached = make_step(C2_TXS, {C2_ORDER: self.docs}, month=12)
        pending = step.prepare()
        self.assertEqual(sorted({t for t, _ in attached}), ["t129", "t209", "t21", "t25", "t87"])
        by = {}
        for t, path in attached:
            by.setdefault(t, set()).add(path)
        self.assertEqual(by["t129"], {f"{C2_ORDER}_1.pdf"})
        self.assertEqual(by["t209"], {f"{C2_ORDER}_3.pdf"})
        self.assertEqual([t["id"] for t, _ in pending], ["t159"])

    def test_decision_du_159_72_montre_les_factures_et_l_ecart(self):
        step, attached = make_step(C2_TXS, {C2_ORDER: self.docs})
        (transaction, found), = step.prepare()
        self.assertEqual(found["kind"], "partial")
        item = amazon.decision_item(transaction, found)
        self.assertIn("3 factures : 22,97 € + 97,49 € + 40,48 € = 160,94 € sur 159,72 € débités", item["cause"])
        self.assertEqual(item["choices"], [decision.ATTACH, decision.RETRY])

    def test_joindre_quand_meme_joint_les_trois_factures(self):
        step, attached = make_step(C2_TXS, {C2_ORDER: self.docs})
        (transaction, found), = step.prepare()
        attached.clear()
        self.assertFalse(step.resolve(transaction, found, decision.ATTACH))
        self.assertEqual(sorted(path for _, path in attached), [f"{C2_ORDER}_4.pdf", f"{C2_ORDER}_5.pdf"])


# --- F-F1 : cas de la répartition ----------------------------------------------------------------------

def invoice_text(ref, number, total, order="406-1111111-2222222"):
    return (f"Facture\nRéférence de paiement {ref}\nNuméro de la facture {number}\nTotal à payer {total}\n"
            f"Numéro de la commande {order}\nFacture Total {total}\n")


def doc(path, ref, number, total, order="406-1111111-2222222"):
    return amazon.Document.from_text(path, invoice_text(ref, number, f"{total:.2f}".replace(".", ",") + " €", order))


ORD = "406-1111111-2222222"


class F1Repartition(unittest.TestCase):
    def test_un_debit_trois_factures_dont_la_somme_est_egale(self):
        docs = [doc("1.pdf", "AAAAAAAAAAAA", "N1", 10.0), doc("2.pdf", "BBBBBBBBBBBB", "N2", 20.0),
                doc("3.pdf", "CCCCCCCCCCCC", "N3", 5.5)]
        transaction = debit("a", 35.5, ORD, "DDDDDDDDDDDD")
        found = amazon.find_invoice(transaction, lambda o: docs)
        self.assertEqual((found["kind"], found["files"]), ("ok", ["1.pdf", "2.pdf", "3.pdf"]))
        step, attached = make_step([transaction], {ORD: docs})
        self.assertEqual(step.prepare(), [])
        self.assertEqual(sorted(path for _, path in attached), ["1.pdf", "2.pdf", "3.pdf"])

    def test_deux_repartitions_departagees_par_la_reference(self):
        docs = [doc("1.pdf", "XXXXXXXXXXXX", "N1", 10.0), doc("2.pdf", "YYYYYYYYYYYY", "N2", 10.0)]
        txs = [debit("a", 10.0, ORD, "XXXXXXXXXXXX"), debit("b", 10.0, ORD, "YYYYYYYYYYYY")]
        step, attached = make_step(txs, {ORD: docs})
        self.assertEqual(step.prepare(), [])
        self.assertEqual(sorted(attached), [("a", "1.pdf"), ("b", "2.pdf")])

    def test_deux_repartitions_non_departagees_decision_rien_de_joint(self):
        docs = [doc("1.pdf", "XXXXXXXXXXXX", "N1", 10.0), doc("2.pdf", "YYYYYYYYYYYY", "N2", 10.0)]
        txs = [debit("a", 10.0, ORD, "QQQQQQQQQQQQ"), debit("b", 10.0, ORD, "RRRRRRRRRRRR")]
        step, attached = make_step(txs, {ORD: docs})
        pending = step.prepare()
        self.assertEqual(attached, [])
        self.assertEqual([f["kind"] for _, f in pending], ["ambiguous", "ambiguous"])
        item = amazon.decision_item(*pending[0])
        self.assertIn("Plusieurs combinaisons", item["cause"])
        self.assertEqual(item["choices"], [decision.RETRY])

    def test_un_debit_a_groupe_unique_l_autre_ambigu(self):
        """Un débit dont le groupe est le même dans toutes les répartitions retenues est joint."""
        docs = [doc("1.pdf", "XXXXXXXXXXXX", "N1", 10.0), doc("2.pdf", "YYYYYYYYYYYY", "N2", 10.0),
                doc("3.pdf", "WWWWWWWWWWWW", "N3", 7.0)]
        txs = [debit("a", 7.0, ORD, "QQQQQQQQQQQQ"), debit("b", 10.0, ORD, "RRRRRRRRRRRR"),
               debit("c", 10.0, ORD, "SSSSSSSSSSSS")]
        step, attached = make_step(txs, {ORD: docs})
        pending = step.prepare()
        self.assertEqual(attached, [("a", "3.pdf")])
        self.assertEqual(sorted(t["id"] for t, _ in pending), ["b", "c"])

    def test_une_facture_deja_jointe_n_est_pas_reutilisee(self):
        docs = [doc("1.pdf", "XXXXXXXXXXXX", "N1", 10.0)]
        txs = [debit("a", 10.0, ORD, "XXXXXXXXXXXX"), debit("b", 10.0, ORD, "XXXXXXXXXXXX")]
        step, attached = make_step(txs, {ORD: docs})
        pending = step.prepare()
        self.assertEqual(attached, [("a", "1.pdf")])
        self.assertEqual([t["id"] for t, _ in pending], ["b"])

    def test_somme_toujours_verifiee_jamais_de_jointure_approximative(self):
        docs = [doc("1.pdf", "XXXXXXXXXXXX", "N1", 10.0), doc("2.pdf", "YYYYYYYYYYYY", "N2", 20.0)]
        found = amazon.find_invoice(debit("a", 29.99, ORD, "XXXXXXXXXXXX"), lambda o: docs)
        self.assertNotEqual(found["kind"], "ok")

    def test_montant_exact_d_une_seule_facture_malgre_la_reference_d_une_autre(self):
        """Arbitrage F1 : référence incohérente mais une seule facture au montant exact."""
        docs = [doc("1.pdf", "XXXXXXXXXXXX", "N1", 10.0), doc("2.pdf", "YYYYYYYYYYYY", "N2", 20.0)]
        found = amazon.find_invoice(debit("a", 20.0, ORD, "XXXXXXXXXXXX"), lambda o: docs)
        self.assertEqual((found["kind"], found["files"]), ("ok", ["2.pdf"]))

    def test_facture_d_une_autre_commande_jamais_jointe(self):
        other = amazon.Document.from_text("v.pdf", "Rechnung\nRechnungsbetrag: 10,00 €\nAmazon-Bestell-Nr.: 406-9999999-8888888\n")
        found = amazon.find_invoice(debit("a", 10.0, ORD, "XXXXXXXXXXXX"), lambda o: [other])
        self.assertEqual(found["kind"], "noref")

    def test_remboursement_jamais_croise_avec_les_factures(self):
        invoice = doc("1.pdf", "XXXXXXXXXXXX", "N1", 10.0)
        refund = tx("r", 10.0, f"{ORD} AMZN Mktp FR XXXXXXXXXXXX", side="credit")
        self.assertNotEqual(amazon.find_invoice(refund, lambda o: [invoice])["kind"], "ok")

    def test_remboursements_entre_avoirs(self):
        credit = amazon.Document.from_text("c.pdf", "Avoir\nRéférence de paiement XXXXXXXXXXXX\nNuméro de la facture C1AAAA\n"
                                           "Avoir Total -10,00 €\n")
        refund = tx("r", 10.0, f"{ORD} AMZN Mktp FR XXXXXXXXXXXX", side="credit")
        self.assertEqual(amazon.find_invoice(refund, lambda o: [credit])["kind"], "ok")
        debit_tx = debit("d", 10.0, ORD, "XXXXXXXXXXXX")
        self.assertNotEqual(amazon.find_invoice(debit_tx, lambda o: [credit])["kind"], "ok")

    def test_plus_de_16_factures_regle_par_reference(self):
        docs = [doc(f"{i}.pdf", "XXXXXXXXXXXX", f"N{i}", 1.0 + i) for i in range(17)]
        total = sum(1.0 + i for i in range(17))
        found = amazon.find_invoice(debit("a", 1.0, ORD, "XXXXXXXXXXXX"), lambda o: docs)
        self.assertEqual(found["kind"], "partial")          # pas de recherche de somme : règle par référence
        found = amazon.find_invoice(debit("a", total, ORD, "XXXXXXXXXXXX"), lambda o: docs)
        self.assertEqual((found["kind"], len(found["files"])), ("ok", 17))


# --- F-F3 / F-F4 ---------------------------------------------------------------------------------------

class F3Formats(unittest.TestCase):
    def test_totaux_anglais(self):
        self.assertEqual(amazon.parse_invoices("Invoice Total 40,48 EUR\n"), [(None, 40.48)])
        self.assertEqual(amazon.parse_invoices("Invoice amount 12,30 EUR\n"), [(None, 12.30)])

    def test_devise_devant_point_decimal(self):
        self.assertEqual(amazon.parse_invoices("Total à payer EUR 69.90\n"), [(None, 69.9)])
        self.assertEqual(amazon.parse_invoices("Facture Total EUR 1 369.90\n"), [(None, 1369.9)])

    def test_canal_amzn_business(self):
        parsed = amazon.parse_reference("406-0150793-5449153 AMZNBusiness 6H9QQUHEDVN3G76R")
        self.assertEqual(parsed, ("406-0150793-5449153", "AMZNBusiness", "6H9QQUHEDVN3G76R"))
        self.assertTrue(amazon.is_amazon(tx("x", 5, "406-0150793-5449153 AMZNBusiness 6H9QQUHEDVN3G76R", label="CB")))

    def test_prime_facture_reelle_69_90_jointe(self):
        order = "D01-6046630-7538252"
        prime = amazon.Document.from_text("prime.pdf", fixture("amazon_prime_D01-6046630-7538252.txt"))
        self.assertEqual(prime.invoices, [(None, 69.9)])
        transaction = tx("p", 69.9, f"{order} Amazon Prime FR 5V16UH8IBF537R4I", date="2026-09-07")
        step, attached = make_step([transaction], {order: [prime]}, month=9)
        self.assertEqual(step.prepare(), [])
        self.assertEqual(attached, [("p", "prime.pdf")])


# --- F-F5 : historique ------------------------------------------------------------------------------------

def card(date, total, order, delivery=True):
    total_part = f"TOTAL {total} € " if total else ""
    ship = "LIVRAISON À Client Test " if delivery else ""
    return f"COMMANDE EFFECTUÉE LE {date}\n{total_part}{ship}N° DE COMMANDE {order}\nAfficher les détails de la commande"


class History:
    """Fausse page d'historique : {année: [cartes]}, dix par page."""

    def __init__(self, cards):
        self.cards = cards
        self.calls = []

    def fetch(self, year, start):
        self.calls.append((year, start))
        return self.cards.get(year, [])[start:start + 10]

    def source(self, date_from, date_to):
        return amazon.collect_history(self.fetch, date_from, date_to)


NO_REF_ORDER = "406-4246178-1414720"
NO_REF_TX = tx("n1", 9.59, "", date="2026-10-02", label="AMAZON PAYMENTS")


def order_doc(order, total, path="o.pdf"):
    return amazon.Document.from_text(path, invoice_text("ABCDEFGHIJKL", "FRNUM" + order[-3:], f"{total:.2f}".replace(".", ",") + " €", order))


class F5Historique(unittest.TestCase):
    def run_step(self, transactions, cards, invoices):
        history = History(cards)
        step, attached = make_step(transactions, invoices, history=history.source, month=10)
        return step, attached, history

    def test_lecture_d_une_carte(self):
        parsed = amazon.parse_order_card(card("30 septembre 2026", "9,59", NO_REF_ORDER))
        self.assertEqual(parsed, {"order": NO_REF_ORDER, "date": datetime.date(2026, 9, 30), "total": 9.59})
        self.assertEqual(amazon.parse_order_card(card("1 août 2026", "1 234,50", "D01-1234567-7654321", delivery=False))["total"], 1234.5)
        self.assertEqual(amazon.parse_order_card(card("3 février 2026", "5,00", NO_REF_ORDER))["date"], datetime.date(2026, 2, 3))

    def test_commande_annulee_ignoree(self):
        self.assertIsNone(amazon.parse_order_card(card("30 septembre 2026", None, NO_REF_ORDER)))

    def test_une_commande_au_montant_dans_la_fenetre_jointe(self):
        cards = {2026: [card("1 octobre 2026", "31,73", "406-3495312-9359568"),
                        card("30 septembre 2026", "9,59", NO_REF_ORDER),
                        card("1 septembre 2026", "9,59", "406-0000000-0000001")]}
        step, attached, _ = self.run_step([NO_REF_TX], cards, {NO_REF_ORDER: [order_doc(NO_REF_ORDER, 9.59)]})
        self.assertEqual(step.prepare(), [])
        self.assertEqual(attached, [("n1", "o.pdf")])

    def test_31_73_le_03_10(self):
        second = tx("n2", 31.73, "", date="2026-10-03", label="AMAZON PAYMENTS")
        cards = {2026: [card("1 octobre 2026", "31,73", "406-3495312-9359568"),
                        card("30 septembre 2026", "9,59", NO_REF_ORDER)]}
        step, attached, _ = self.run_step([second], cards, {"406-3495312-9359568": [order_doc("406-3495312-9359568", 31.73)]})
        self.assertEqual(step.prepare(), [])
        self.assertEqual(attached, [("n2", "o.pdf")])

    def test_deux_commandes_au_montant_decision_qui_les_cite(self):
        cards = {2026: [card("1 octobre 2026", "9,59", "406-0000000-0000002"),
                        card("30 septembre 2026", "9,59", NO_REF_ORDER)]}
        step, attached, _ = self.run_step([NO_REF_TX], cards, {})
        (transaction, found), = step.prepare()
        self.assertEqual(attached, [])
        self.assertEqual(found["kind"], "history")
        cause = amazon.decision_item(transaction, found)["cause"]
        self.assertIn(f"{NO_REF_ORDER} du 30/09/2026 (9,59 €)", cause)
        self.assertIn("406-0000000-0000002 du 01/10/2026 (9,59 €)", cause)

    def test_hors_fenetre_decision(self):
        cards = {2026: [card("5 octobre 2026", "9,59", "406-0000000-0000003"),     # après J+2
                        card("1 septembre 2026", "9,59", NO_REF_ORDER)]}           # avant J-30
        step, attached, _ = self.run_step([NO_REF_TX], cards, {})
        (transaction, found), = step.prepare()
        self.assertEqual((found["kind"], found["candidates"]), ("history", []))
        self.assertIn("Aucune commande Amazon", amazon.decision_item(transaction, found)["cause"])
        self.assertEqual(attached, [])

    def test_bornes_de_la_fenetre(self):
        cards = {2026: [card("4 octobre 2026", "9,59", "406-0000000-0000004"),     # J+2 : dans la fenêtre
                        card("2 septembre 2026", "9,59", "406-0000000-0000005")]}  # J-30 : dans la fenêtre
        history = History(cards)
        found = history.source(datetime.date(2026, 9, 2), datetime.date(2026, 10, 4))
        self.assertEqual(sorted(o["order"] for o in found), ["406-0000000-0000004", "406-0000000-0000005"])

    def test_commande_deja_prise_par_une_reference_ecartee(self):
        taken = debit("t", 12.0, NO_REF_ORDER, "AAAAAAAAAAAA", date="2026-10-02")
        cards = {2026: [card("30 septembre 2026", "9,59", NO_REF_ORDER)]}
        step, attached, _ = self.run_step([NO_REF_TX, taken], cards, {NO_REF_ORDER: [order_doc(NO_REF_ORDER, 9.59)]})
        found = step.find(NO_REF_TX)
        self.assertEqual((found["kind"], found["candidates"]), ("history", []))

    def test_remboursement_sans_reference_reste_une_decision(self):
        refund = tx("rf", 9.59, "", date="2026-10-02", side="credit", label="AMAZON PAYMENTS")
        cards = {2026: [card("30 septembre 2026", "9,59", NO_REF_ORDER)]}
        step, attached, history = self.run_step([refund], cards, {NO_REF_ORDER: [order_doc(NO_REF_ORDER, 9.59)]})
        (transaction, found), = step.prepare()
        self.assertEqual(found["kind"], "unknown")
        self.assertEqual((attached, history.calls), ([], []))

    def test_somme_des_factures_differente_pas_de_jointure(self):
        cards = {2026: [card("30 septembre 2026", "9,59", NO_REF_ORDER)]}
        step, attached, _ = self.run_step([NO_REF_TX], cards, {NO_REF_ORDER: [order_doc(NO_REF_ORDER, 5.0)]})
        (transaction, found), = step.prepare()
        self.assertEqual(attached, [])
        self.assertNotEqual(found["kind"], "ok")
        self.assertIn(NO_REF_ORDER, amazon.decision_item(transaction, found)["cause"])

    def test_pagination_arret_apres_la_fenetre_et_annee_precedente(self):
        page = [card(f"{20 - i} octobre 2026", "1,00", f"406-0000000-00000{i:02d}") for i in range(10)]
        older = [card(f"{10 - i} septembre 2026", "1,00", f"406-1000000-00000{i:02d}") for i in range(10)]
        history = History({2026: page + older + page})        # la 3e page ne doit jamais être lue
        history.source(datetime.date(2026, 9, 25), datetime.date(2026, 10, 25))
        self.assertEqual(history.calls, [(2026, 0), (2026, 10)])
        crossing = History({2027: [card("2 janvier 2027", "1,00", "406-0000000-0000010")],
                            2026: [card("28 décembre 2026", "1,00", "406-0000000-0000011")]})
        found = crossing.source(datetime.date(2026, 12, 20), datetime.date(2027, 1, 5))
        self.assertEqual([o["order"] for o in found], ["406-0000000-0000010", "406-0000000-0000011"])

    def test_historique_en_erreur_signale_et_ne_joint_rien(self):
        def broken(date_from, date_to):
            raise IOError("page changée")
        step, attached = make_step([NO_REF_TX], {}, history=broken, month=10)
        (transaction, found), = step.prepare()
        self.assertEqual((found["kind"], attached), ("unknown", []))
        self.assertTrue(step.report.errors)


class FakePage:
    def __init__(self, texts, url="https://www.amazon.fr/your-orders/orders", header="74 commandes passées dans",
                 container=True):
        self.texts, self.url, self.gotos, self.waited = texts, url, [], []
        self.header, self.container = header, container

    def goto(self, url, **_):
        self.gotos.append(url)

    def wait_for_selector(self, selector, timeout=None):
        self.waited.append(selector)
        if selector == amazon.HISTORY_CONTAINER and not self.container:
            raise TimeoutError()
        if selector == amazon.CARD_SELECTOR and not self.texts:
            raise TimeoutError()

    def evaluate(self, script, arg=None):
        return self.header if arg == amazon.HISTORY_CONTAINER else self.texts


class NavigateurHistorique(unittest.TestCase):
    def test_la_page_rendue_est_lue_page_par_page(self):
        browser = amazon.AmazonBrowser.__new__(amazon.AmazonBrowser)
        browser._page = FakePage(["a", "b"])
        self.assertEqual(browser.order_card_texts(2026, 20), ["a", "b"])
        self.assertEqual(browser._page.gotos, ["https://www.amazon.fr/your-orders/orders?timeFilter=year-2026&startIndex=20"])
        self.assertIn(".order-card", browser._page.waited[-1])

    def _browser(self, page):
        browser = amazon.AmazonBrowser.__new__(amazon.AmazonBrowser)
        browser._page = page
        return browser

    def test_fin_de_liste_seulement_si_le_compteur_le_dit(self):
        self.assertEqual(self._browser(FakePage([])).order_card_texts(2026, 80), [])
        with self.assertRaises(IOError):        # 74 commandes : la page 20 ne peut pas être vide
            self._browser(FakePage([])).order_card_texts(2026, 20)
        with self.assertRaises(IOError):        # compteur absent
            self._browser(FakePage([], header="")).order_card_texts(2026, 80)

    def test_page_non_affichee_jamais_prise_pour_une_liste_vide(self):
        with self.assertRaises(IOError):
            self._browser(FakePage([], url="https://www.amazon.fr/errors/validateCaptcha")).order_card_texts(2026, 0)
        with self.assertRaises(IOError):
            self._browser(FakePage([], container=False)).order_card_texts(2026, 0)

    def test_historique_trop_long_signale(self):
        page = [card("15 décembre 2026", "1,00", "406-0000000-0000001")]
        with self.assertRaises(IOError):
            amazon.collect_history(lambda year, start: page, datetime.date(2026, 11, 1), datetime.date(2026, 12, 31))


class FakeResponse:
    def __init__(self, status, body):
        self.status, self._body, self.ok = status, body, 200 <= status < 300

    def body(self):
        return self._body


class FakeRequest:
    def __init__(self, responses):
        self.responses, self.calls = list(responses), 0

    def get(self, url, timeout=None):
        self.calls += 1
        return self.responses.pop(0)


class Telechargement(unittest.TestCase):
    def _browser(self, responses):
        request = FakeRequest(responses)

        class Browser(amazon.AmazonBrowser):
            context = type("Ctx", (), {"request": request})()
        return Browser.__new__(Browser), request

    def test_503_reessaye(self):
        import tempfile
        browser, request = self._browser([FakeResponse(503, b""), FakeResponse(200, b"%PDF-1.4 x")])
        dest = os.path.join(tempfile.mkdtemp(), "f.pdf")
        browser.download("u", dest, pause=0)
        self.assertEqual(request.calls, 2)
        self.assertTrue(os.path.exists(dest))

    def test_refus_definitif_sans_reessai(self):
        browser, request = self._browser([FakeResponse(403, b"")])
        with self.assertRaises(IOError):
            browser.download("u", "/nonexistent/f.pdf", pause=0)
        self.assertEqual(request.calls, 1)


# --- Relecture : débits déjà justifiés, combinaisons nombreuses, débits hors historique ----------------

class Relecture(unittest.TestCase):
    def test_facture_d_un_debit_deja_justifie_jamais_rejointe(self):
        """T1 (novembre, déjà justifié) garde sa facture ; T2 n'a pas encore la sienne : décision."""
        docs = [doc("A.pdf", "R1R1R1R1R1R1", "N1", 10.0)]
        t1 = dict(debit("t1", 10.0, ORD, "R1R1R1R1R1R1", date="2026-11-20"), attachment_ids=["x"])
        t2 = debit("t2", 10.0, ORD, "R2R2R2R2R2R2")
        step, attached = make_step([t1, t2], {ORD: docs})
        pending = step.prepare()
        self.assertEqual(attached, [])
        self.assertEqual([t["id"] for t, _ in pending], ["t2"])

    def test_meme_sans_reference_le_debit_justifie_garde_sa_facture(self):
        docs = [doc("A.pdf", "ZZZZZZZZZZZZ", "N1", 10.0)]
        t1 = dict(debit("t1", 10.0, ORD, "R1R1R1R1R1R1", date="2026-11-20"), attachment_ids=["x"])
        t2 = debit("t2", 10.0, ORD, "R2R2R2R2R2R2")
        step, attached = make_step([t1, t2], {ORD: docs})
        step.prepare()
        self.assertEqual(attached, [])

    def test_sept_articles_au_meme_prix_chacun_sa_facture(self):
        refs = [f"REF{i:09d}" for i in range(7)]
        docs = [doc(f"{i}.pdf", refs[i], f"N{i}", 7.95) for i in range(7)]
        txs = [debit(f"t{i}", 7.95, ORD, refs[i]) for i in range(7)]
        step, attached = make_step(txs, {ORD: docs})
        self.assertEqual(step.prepare(), [])
        self.assertEqual(sorted(attached), sorted((f"t{i}", f"{i}.pdf") for i in range(7)))

    def test_un_debit_egal_a_quinze_factures(self):
        docs = [doc(f"{i}.pdf", "XXXXXXXXXXXX", f"N{i}", 1.0 + i) for i in range(15)]
        found = amazon.find_invoice(debit("a", sum(1.0 + i for i in range(15)), ORD, "XXXXXXXXXXXX"), lambda o: docs)
        self.assertEqual((found["kind"], len(found["files"])), ("ok", 15))

    def test_aws_jamais_cherche_dans_l_historique(self):
        aws = tx("w", 23.45, "", label="AMAZON WEB SERVICES EMEA SARL")
        calls = []
        step, attached = make_step([aws], history=lambda a, b: calls.append(1) or [])
        self.assertEqual(step.find(aws)["kind"], "unknown")
        self.assertEqual(calls, [])

    def test_reference_avec_commande_sous_un_canal_inconnu(self):
        other = tx("d", 23.45, "406-1234567-1234567 AMZN Mktp DE 5SC0HUQNCTU0ODQ4", label="AMZN Mktp DE")
        step, attached = make_step([other], history=lambda a, b: [])
        self.assertFalse(amazon.history_candidate(other))
        self.assertEqual(step.find(other)["kind"], "unknown")

    def test_total_payable_anglais_colle(self):
        self.assertEqual(amazon.parse_invoices("Invoice # X\nTotal payable28,49 €\n")[0][1], 28.49)

    def test_session_expiree(self):
        browser = amazon.AmazonBrowser.__new__(amazon.AmazonBrowser)
        browser._page = FakePage([], url="https://www.amazon.fr/ap/signin")
        with self.assertRaises(amazon.AmazonLoginRequired):
            browser.order_card_texts(2026, 0)


if __name__ == "__main__":
    unittest.main()
