"""Spec 006 — justificatifs Zoomalia. Site, rendu PDF et Qonto simulés (aucun navigateur, aucun réseau)."""

import io
import os
import sys
import unittest
from datetime import date
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import decision  # noqa: E402
import sources  # noqa: E402
import status  # noqa: E402
import zoomalia  # noqa: E402

FIXTURE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "zoomalia_facture_NO2649040989.html")
N = 60


def fixture_html():
    with open(FIXTURE, encoding="utf-8") as handle:
        return handle.read()


def invoice_html(order, number, net, due, issued="16/11/2026"):
    """La facture de la fixture, avec d'autres numéros, montant et échéance."""
    html = fixture_html().replace("NO2649040989", order).replace("FA26111449040989", number)
    html = html.replace("Le 16/11/2026", "Le " + issued).replace("14/11/2026", due)
    return html.replace("173,94€", net)


def tx(id, amount, day_, label="HPY*ZOOMALIA.COM", side="debit", attachments=None, counterparty=None):
    return {"id": id, "amount": amount, "reference": "", "label": label, "side": side,
            "clean_counterparty_name": counterparty if counterparty is not None else label,
            "settled_at": day_ + "T10:00:00.000Z", "emitted_at": day_ + "T06:00:00.000Z",
            "attachment_ids": attachments or []}


class FakeAsk:
    def __init__(self, *rounds):
        self.rounds = list(rounds)
        self.asked = []

    def __call__(self, society, period, items):
        self.asked.append(items)
        return self.rounds.pop(0) if self.rounds else {}


class Base(unittest.TestCase):
    def setUp(self):
        self.attached = []
        self.report = status.Report("adn-dev")
        self.pdf = {}
        self.reads = []
        self.rendered = []
        self.pdf_override = None

    def attach(self, transaction, path, name):
        self.attached.append((transaction["id"], name))
        return True

    def fake_pdf_text(self, path):
        return self.pdf.get(os.path.basename(path), "")

    def step(self, transactions, invoices, year=2026, month=11, ask=None, names=None, others=None):
        """`invoices` : [(commande, facture, net, échéance JJ/MM/AAAA)], récentes d'abord."""
        pages = {o: invoice_html(o, f, n, d) for o, f, n, d in invoices}

        def html(order):
            self.reads.append(order)
            return pages[order]

        def render(content, path):
            self.rendered.append(os.path.basename(path))
            info = zoomalia.parse_invoice(content)
            net = f"{info['net']:.2f}".replace(".", ",")
            self.pdf[os.path.basename(path)] = (self.pdf_override if self.pdf_override is not None else
                                                f"Facture {info['invoice']} Commande {info['order']} Net à Payer {net}€")
        return zoomalia.ZoomaliaStep("adn-dev", year, month, self.attach, self.report, ask=ask or FakeAsk(),
                                     transactions=transactions, orders=lambda: [i[0] for i in invoices],
                                     html=html, render=render,
                                     names_of=lambda t: (names or {}).get(t["id"], []),
                                     other_names=lambda: others or [])

    def run_steps(self, steps, ask=None):
        out = io.StringIO()
        with mock.patch("sys.stdout", out), mock.patch("sources.pdf_text", self.fake_pdf_text):
            sources.run_steps("adn-dev", "test", steps, ask or FakeAsk())
        self.output = out.getvalue()
        return steps


NOV = [("NO2649040989", "FA26111449040989", "173,94€", "14/11/2026")]


class F1Reperage(Base):
    def test_les_24_debits_reels_reconnus(self):
        step = self.step([], NOV)
        labels = [("Zoomalia", "Zoomalia"), ("HPY*ZOOMALIA.COM", ""), ("HPY*ZOOMALIA.COM", "Zoomalia")]
        for i in range(24):
            label, counterparty = labels[i % 3]
            self.assertTrue(step.belongs(tx(f"t{i}", 50.0 + i, "2026-11-14", label=label, counterparty=counterparty)))
        self.assertFalse(step.belongs(tx("x", 9.0, "2026-11-14", label="AMAZON PAYMENTS")))

    def test_credit_part_en_decision_jamais_ignore(self):
        ask = FakeAsk({})
        refund = tx("r", 12.0, "2026-11-20", side="credit")
        step = self.step([refund], NOV, ask=ask)
        self.run_steps([step], ask)
        item = ask.asked[0][0]
        self.assertIn("crédit", item["cause"])
        self.assertEqual(item["source"], "Zoomalia")
        self.assertEqual(item["choices"], [decision.RETRY])
        self.assertEqual(item["links"], [{"href": zoomalia.ORDERS_URL, "label": "Voir mes commandes Zoomalia"}])
        self.assertEqual(step.left_ids, {"r"})

    def test_hors_periode_signale_et_justifiee_ignoree(self):
        ask = FakeAsk()
        step = self.step([tx("o", 60.0, "2026-10-06"), tx("j", 173.94, "2026-11-14", attachments=["a"])], NOV, ask=ask)
        with mock.patch("decision.summary") as summary:
            self.run_steps([step], ask)
        summary.assert_called_once()            # carte due au contrôle du justifié de novembre
        self.assertNotIn("hors période", summary.call_args[0][1])
        self.assertEqual(self.attached, [])
        self.assertEqual(ask.asked, [])
        self.assertFalse(any("hors période" in w for w in self.report.warnings))
        self.assertEqual(self.reads, [])        # rien à traiter : le site n'est pas ouvert


class F2Lecture(unittest.TestCase):
    def test_facture_reelle_anonymisee(self):
        info = zoomalia.parse_invoice(fixture_html())
        self.assertEqual((info["invoice"], info["order"]), ("FA26111449040989", "NO2649040989"))
        self.assertAlmostEqual(info["net"], 173.94)
        self.assertEqual(info["due"], date(2026, 11, 14))
        self.assertEqual(info["issued"], date(2026, 11, 16))

    def test_net_a_payer_et_non_le_total_ht(self):
        info = zoomalia.parse_invoice(fixture_html().replace("<td>173,94€</td></tr>", "<td>170,00€</td></tr>"))
        self.assertAlmostEqual(info["net"], 170.0)

    def test_totaux_en_paires_libelle_valeur(self):
        html = fixture_html()
        start, end = html.index('<table id="totaux"'), html.index("</table>", html.index('<table id="totaux"')) + 8
        pairs = ('<table id="totaux"><tr><td>Total HT</td><td>144,95€</td></tr><tr><td>Total TTC</td><td>173,94€</td></tr>'
                 '<tr><td>Net à Payer</td><td>171,00€</td></tr></table>')
        self.assertAlmostEqual(zoomalia.parse_invoice(html[:start] + pairs + html[end:])["net"], 171.0)

    def test_element_manquant_jamais_devine(self):
        with self.assertRaises(ValueError):
            zoomalia.parse_invoice(fixture_html().replace("Net à Payer", "Reste"))
        with self.assertRaises(ValueError):
            zoomalia.parse_invoice("<html><body>Connexion</body></html>")

    def test_numeros_de_commande_des_liens(self):
        hrefs = ["https://www.zoomalia.com/mesachats/voirfacture/id/NO2649040989",
                 "/mesachats/voirfacture/id/SE2648171801/",
                 "https://www.zoomalia.com/mesachats/voirfacture/id/NO2649040989",
                 "https://www.zoomalia.com/autre"]
        self.assertEqual(zoomalia.order_numbers(hrefs), ["NO2649040989", "SE2648171801"])


class F2Rapprochement(Base):
    def test_debit_du_14_11_joint_sans_rien_demander(self):
        ask = FakeAsk()
        self.run_steps([self.step([tx("d", 173.94, "2026-11-14")], NOV, ask=ask)], ask)
        self.assertEqual(self.attached, [("d", "Zoomalia_FA26111449040989.pdf")])
        self.assertEqual(ask.asked, [])

    def test_seule_candidate_a_20_jours_jointe_z3(self):
        ask = FakeAsk()
        invoices = [("NO1", "FA1", "173,94€", "04/12/2026")]
        self.run_steps([self.step([tx("d", 173.94, "2026-11-14")], invoices, ask=ask)], ask)
        self.assertEqual(self.attached, [("d", "Zoomalia_FA1.pdf")])
        self.assertEqual(ask.asked, [])

    def test_au_dela_de_45_jours_aucune(self):
        ask = FakeAsk({})
        invoices = [("NO1", "FA1", "173,94€", "05/01/2027")]
        self.run_steps([self.step([tx("d", 173.94, "2026-11-14")], invoices, ask=ask)], ask)
        self.assertEqual(self.attached, [])
        self.assertIn("Aucune facture Zoomalia", ask.asked[0][0]["cause"])

    def test_montant_different_pas_candidate(self):
        ask = FakeAsk({})
        self.run_steps([self.step([tx("d", 100.0, "2026-11-14")], NOV, ask=ask)], ask)
        self.assertEqual(self.attached, [])
        self.assertEqual(len(ask.asked), 1)

    def test_deux_candidates_une_seule_a_3_jours(self):
        invoices = [("NO2", "FA2", "173,94€", "14/11/2026"), ("NO1", "FA1", "173,94€", "24/10/2026")]
        self.run_steps([self.step([tx("d", 173.94, "2026-11-14")], invoices)])
        self.assertEqual(self.attached, [("d", "Zoomalia_FA2.pdf")])

    def test_deux_candidates_a_plus_de_3_jours_decision(self):
        ask = FakeAsk({})
        invoices = [("NO2", "FA2", "173,94€", "25/11/2026"), ("NO1", "FA1", "173,94€", "01/11/2026")]
        self.run_steps([self.step([tx("d", 173.94, "2026-11-14")], invoices, ask=ask)], ask)
        self.assertEqual(self.attached, [])
        cause = ask.asked[0][0]["cause"]
        self.assertIn("Plusieurs factures Zoomalia possibles", cause)
        self.assertIn("NO1", cause)
        self.assertIn("NO2", cause)

    def test_deux_candidates_toutes_deux_a_3_jours_decision(self):
        ask = FakeAsk({})
        invoices = [("NO2", "FA2", "173,94€", "15/11/2026"), ("NO1", "FA1", "173,94€", "13/11/2026")]
        self.run_steps([self.step([tx("d", 173.94, "2026-11-14")], invoices, ask=ask)], ask)
        self.assertEqual(self.attached, [])
        self.assertIn("Plusieurs", ask.asked[0][0]["cause"])

    def test_deja_jointe_sur_l_autre_societe_nouveau_nom_exclue(self):
        ask = FakeAsk({})
        step = self.step([tx("d", 173.94, "2026-11-14")], NOV, ask=ask,
                         others=[("solio, 173,94 € le 14/11/2026", ["Zoomalia_FA26111449040989.pdf"])])
        self.run_steps([step], ask)
        self.assertEqual(self.attached, [])
        self.assertEqual(len(ask.asked), 1)

    def test_deja_jointe_sur_l_autre_societe_ancien_nom_exclue(self):
        ask = FakeAsk({})
        step = self.step([tx("d", 173.94, "2026-11-14")], NOV, ask=ask,
                         others=[("solio", ["Facture_n_NO2649040989_chien.pdf"])])
        self.run_steps([step], ask)
        self.assertEqual(self.attached, [])

    def test_deja_jointe_dans_la_societe_exclue(self):
        ask = FakeAsk({})
        step = self.step([tx("d", 173.94, "2026-11-14"), tx("old", 173.94, "2026-10-01", attachments=["a"])],
                         NOV, ask=ask, names={"old": ["Facture_n_NO2649040989.pdf"]})
        self.run_steps([step], ask)
        self.assertEqual(self.attached, [])

    def test_commande_deja_retenue_dans_ce_traitement(self):
        ask = FakeAsk({})
        step = self.step([tx("a", 173.94, "2026-11-14"), tx("b", 173.94, "2026-11-15")], NOV, ask=ask)
        self.run_steps([step], ask)
        self.assertEqual(self.attached, [("a", "Zoomalia_FA26111449040989.pdf")])
        self.assertEqual([i["id"] for i in ask.asked[0]], ["b"])

    def test_arret_de_la_lecture_apres_45_jours(self):
        invoices = [("NO5", "FA5", "10,00€", "20/11/2026"), ("NO4", "FA4", "11,00€", "30/10/2026"),
                    ("NO3", "FA3", "12,00€", "10/09/2026"), ("NO2", "FA2", "13,00€", "01/08/2026"),
                    ("NO1", "FA1", "14,00€", "01/07/2026")]
        self.run_steps([self.step([tx("d", 173.94, "2026-11-14")], invoices)])
        # limite : 14/11 - 45 j = 30/09 ; NO3 (10/09) est la première en dessous, on s'arrête là.
        self.assertEqual(self.reads, ["NO5", "NO4", "NO3"])

    def test_chaque_facture_lue_une_seule_fois_pour_plusieurs_transactions(self):
        invoices = [("NO2", "FA2", "50,00€", "16/11/2026"), ("NO1", "FA1", "60,00€", "02/11/2026")]
        self.run_steps([self.step([tx("a", 60.0, "2026-11-02"), tx("b", 50.0, "2026-11-16")], invoices)])
        self.assertEqual(len(self.reads), len(set(self.reads)))
        self.assertEqual(len(self.attached), 2)

    def test_site_illisible_rouge_sans_joindre(self):
        def broken():
            raise IOError("page changée")
        ask = FakeAsk({})
        step = self.step([tx("d", 173.94, "2026-11-14")], NOV, ask=ask)
        step._orders_source = broken
        self.run_steps([step], ask)
        self.assertEqual(self.attached, [])
        self.assertEqual(self.report.level, status.Level.ERROR)

    def test_reessayer_relit_la_liste(self):
        state = {"n": 0}

        def orders():
            state["n"] += 1
            return [] if state["n"] == 1 else ["NO2649040989"]
        ask = FakeAsk({"d": decision.RETRY})
        step = self.step([tx("d", 173.94, "2026-11-14")], NOV, ask=ask)
        step._orders_source = orders
        self.run_steps([step], ask)
        self.assertEqual(len(self.attached), 1)


class Z3IndependantDeLOrdre(Base):
    def test_deux_debits_identiques_une_facture_dans_les_deux_ordres(self):
        invoices = [("NO1", "FA1", "50,00€", "25/11/2026")]
        for order in (("a", "b"), ("b", "a")):
            with self.subTest(order=order):
                self.setUp()
                ask = FakeAsk({})
                txs = {"a": tx("a", 50.0, "2026-11-03"), "b": tx("b", 50.0, "2026-11-25")}
                self.run_steps([self.step([txs[k] for k in order], invoices, ask=ask)], ask)
                self.assertEqual(self.attached, [("b", "Zoomalia_FA1.pdf")])
                self.assertEqual([i["id"] for i in ask.asked[0]], ["a"])


class FactureIllisible(Base):
    def step_with(self, transactions, invoices, broken, ask=None):
        step = self.step(transactions, invoices, ask=ask)
        orders = [i[0] for i in invoices]
        for number in broken:
            orders.insert(0, number)
        step._orders_source = lambda: orders
        real = step._html_source
        step._html_source = lambda o: "<html>cassée</html>" if o in broken else real(o)
        return step

    def test_illisible_pas_de_z3_decision(self):
        ask = FakeAsk({})
        step = self.step_with([tx("d", 50.0, "2026-11-03")], [("NO1", "FA1", "50,00€", "25/11/2026")], ["NO9"], ask)
        self.run_steps([step], ask)
        self.assertEqual(self.attached, [])
        self.assertIn("Facture illisible : NO9", ask.asked[0][0]["cause"])

    def test_illisible_mise_en_cache_lue_une_fois(self):
        ask = FakeAsk({})
        step = self.step_with([tx("a", 50.0, "2026-11-03"), tx("b", 51.0, "2026-11-04")],
                              [("NO1", "FA1", "50,00€", "25/11/2026")], ["NO9"], ask)
        calls = []
        inner = step._html_source
        step._html_source = lambda o: calls.append(o) or inner(o)
        self.run_steps([step], ask)
        self.assertEqual(calls.count("NO9"), 1)

    def test_correspondance_exacte_unique_reste_jointe(self):
        step = self.step_with([tx("d", 50.0, "2026-11-24")], [("NO1", "FA1", "50,00€", "25/11/2026")], ["NO9"])
        self.run_steps([step])
        self.assertEqual(self.attached, [("d", "Zoomalia_FA1.pdf")])


class MontantMille(Base):
    def test_montants_a_quatre_chiffres(self):
        for text in ("Net à payer 1 234,56 €", "Net 1\u00a0234,56", "Net 1\u202f234,56", "Net 1234,56"):
            with self.subTest(text=text):
                self.setUp()
                self.pdf_override = "Commande NO1 " + text
                ask = FakeAsk()
                step = self.step([tx("d", 1234.56, "2026-11-25")], [("NO1", "FA1", "1234,56€", "25/11/2026")], ask=ask)
                self.run_steps([step], ask)
                self.assertEqual(self.attached, [("d", "Zoomalia_FA1.pdf")], text)


class F3Pdf(Base):
    def test_nom_et_pdf_rendu_depuis_le_html_lu(self):
        self.run_steps([self.step([tx("d", 173.94, "2026-11-14")], NOV)])
        self.assertEqual(self.rendered, ["Zoomalia_FA26111449040989.pdf"])

    def test_pdf_sans_le_numero_de_commande_decision_illisible(self):
        self.pdf_override = "Facture Net à Payer 173,94€"
        ask = FakeAsk({})
        self.run_steps([self.step([tx("d", 173.94, "2026-11-14")], NOV, ask=ask)], ask)
        self.assertEqual(self.attached, [])
        self.assertIn("PDF illisible", ask.asked[0][0]["cause"])
        self.assertIn("FA26111449040989", ask.asked[0][0]["ref"])

    def test_pdf_sans_le_montant_decision_illisible(self):
        self.pdf_override = "Commande NO2649040989"
        ask = FakeAsk({})
        self.run_steps([self.step([tx("d", 173.94, "2026-11-14")], NOV, ask=ask)], ask)
        self.assertIn("PDF illisible", ask.asked[0][0]["cause"])

    def test_base_href_ajoute_ou_remplace(self):
        html = zoomalia.with_base(fixture_html())
        self.assertEqual(html.count("<base"), 1)
        self.assertIn('<base href="https://www.zoomalia.com/">', html)
        other = zoomalia.with_base('<head><base href="/x/"></head>')
        self.assertEqual(other, '<head><base href="https://www.zoomalia.com/"></head>')
        self.assertTrue(zoomalia.with_base("<p>x</p>").startswith("<base"))

    def test_rendu_par_un_chrome_sans_fenetre_a_part(self):
        calls = []

        class Page:
            def set_content(self, html, wait_until):
                calls.append(("content", wait_until, "<base" in html))

            def emulate_media(self, media):
                calls.append(("media", media))

            def pdf(self, **kw):
                calls.append(("pdf", kw))

        class Browser:
            def new_context(self):
                return type("C", (), {"new_page": lambda self_: Page()})()

            def close(self):
                calls.append(("close",))

        class Chromium:
            def launch(self, **kw):
                calls.append(("launch", kw))
                return Browser()

        engine = type("E", (), {"chromium": Chromium()})()
        with mock.patch.object(zoomalia.chrome.SESSION, "playwright", lambda: engine):
            zoomalia.render_pdf(fixture_html(), "/tmp/x.pdf")
        self.assertEqual(calls[0], ("launch", {"channel": "chrome", "headless": True}))
        self.assertIn(("content", "load", True), calls)
        self.assertIn(("media", "print"), calls)
        self.assertIn(("pdf", {"path": "/tmp/x.pdf", "format": "A4", "print_background": True}), calls)
        self.assertEqual(calls[-1], ("close",))


class F4Decision(Base):
    def test_aucune_facture_laisser_ou_reessayer(self):
        ask = FakeAsk({})
        self.run_steps([self.step([tx("d", 77.0, "2026-11-14")], NOV, ask=ask)], ask)
        item = ask.asked[0][0]
        self.assertEqual(item["choices"], [decision.RETRY])
        self.assertTrue(any("Transaction Zoomalia sans justificatif" in w for w in self.report.warnings))


class F6Controle(Base):
    def check(self, transactions, names, others=None):
        step = self.step(transactions, NOV, names=names, others=others)
        with mock.patch("sys.stdout", io.StringIO()):
            step.check_existing()
        return step

    def test_meme_facture_deux_fois_ancien_et_nouveau_nom_orange(self):
        transactions = [tx("a", 173.94, "2026-11-14", attachments=["x"]),
                        tx("b", 173.94, "2026-11-15", attachments=["y"])]
        names = {"a": ["Facture_n_NO2649040989.pdf"], "b": ["Zoomalia_FA26111449040989.pdf"]}
        step = self.check(transactions, names)
        step._read["NO2649040989"] = zoomalia.parse_invoice(fixture_html())        # facture déjà lue
        step.checked_bad = step.checked_ok = 0
        self.report.warnings.clear()
        with mock.patch("sys.stdout", io.StringIO()):
            step.check_existing()
        self.assertEqual(step.checked_bad, 2)
        self.assertTrue(any("Justificatif Zoomalia à corriger" in w for w in self.report.warnings))

    def test_correspondance_inconnue_jamais_lue_sur_le_site(self):
        # Adapté (point 1) : ce test validait la lecture du site par le contrôle Z-F6 ; il n'ouvre plus
        # jamais le site, et sans correspondance facture/commande connue les deux noms ne sont pas comparés.
        transactions = [tx("a", 173.94, "2026-11-14", attachments=["x"]),
                        tx("b", 173.94, "2026-11-15", attachments=["y"])]
        names = {"a": ["Facture_n_NO2649040989.pdf"], "b": ["Zoomalia_FA26111449040989.pdf"]}
        step = self.check(transactions, names)
        self.assertEqual((step.checked_ok, step.checked_bad), (2, 0))
        self.assertEqual(self.reads, [])

    def test_controle_n_ouvre_jamais_le_site(self):
        transactions = [tx("a", 173.94, "2026-11-14", attachments=["x"]),
                        tx("b", 173.94, "2026-11-15", attachments=["y"])]
        step = self.step(transactions, NOV, names={"a": ["Facture_n_NO2649040989.pdf"],
                                                   "b": ["Zoomalia_FA26111449040989.pdf"]})
        step._orders_source = mock.Mock(side_effect=AssertionError("site ouvert"))
        step._html_source = mock.Mock(side_effect=AssertionError("site ouvert"))
        self.run_steps([step])
        step._orders_source.assert_not_called()
        step._html_source.assert_not_called()

    def test_meme_nom_sur_deux_transactions(self):
        transactions = [tx("a", 173.94, "2026-11-14", attachments=["x"]),
                        tx("b", 173.94, "2026-11-15", attachments=["y"])]
        names = {"a": ["Zoomalia_FA1.pdf"], "b": ["Zoomalia_FA1.pdf"]}
        self.assertEqual(self.check(transactions, names).checked_bad, 2)

    def test_meme_facture_jointe_dans_l_autre_societe(self):
        transactions = [tx("a", 173.94, "2026-11-14", attachments=["x"])]
        step = self.check(transactions, {"a": ["Zoomalia_FA1.pdf"]}, others=[("solio", ["Facture_n_NO1.pdf"])])
        step2 = self.check(transactions, {"a": ["Zoomalia_FA1.pdf"]}, others=[("solio", ["Zoomalia_FA1.pdf"])])
        self.assertEqual(step2.checked_bad, 1)
        self.assertEqual(step.checked_bad, 0)

    def test_pieces_differentes_conformes(self):
        transactions = [tx("a", 173.94, "2026-11-14", attachments=["x"]),
                        tx("b", 60.0, "2026-11-15", attachments=["y"])]
        step = self.check(transactions, {"a": ["Zoomalia_FA1.pdf"], "b": ["Facture_n_NO2.pdf"]})
        self.assertEqual((step.checked_ok, step.checked_bad), (2, 0))


class QontoEconome(Base):
    def counted(self, transactions, names=None):
        calls = {"others": 0, "names": 0}

        def other_names():
            calls["others"] += 1
            raise IOError("Qonto injoignable")

        def names_of(t):
            calls["names"] += 1
            return (names or {}).get(t["id"], [])
        step = self.step(transactions, NOV)
        step._other_names = other_names
        step.names_of = step._cached_names(names_of)
        return step, calls

    def test_rien_a_traiter_aucun_appel_qonto(self):
        step, calls = self.counted([tx("o", 60.0, "2026-10-06"), tx("x", 9.0, "2026-11-14", label="AMAZON")])
        self.run_steps([step])
        self.assertEqual(calls, {"others": 0, "names": 0})

    def test_echec_de_others_memorise_un_seul_appel(self):
        step, calls = self.counted([tx("d", 173.94, "2026-11-14")])
        step.inside = list(step.transactions)
        for _ in range(3):
            with self.assertRaises(IOError):
                step.others()
        self.assertEqual(calls["others"], 1)

    def test_autre_societe_que_adn_dev_et_solio_aucune_lecture(self):
        self.assertEqual(zoomalia.other_societies("autre"), [])
        self.assertEqual(zoomalia.other_societies("adn-dev"), ["solio"])
        self.assertEqual(zoomalia.other_societies("solio"), ["adn-dev"])


class AnciensNoms(unittest.TestCase):
    def test_variantes_de_l_ancien_nom(self):
        for name in ("Facture_n_NO2649040989.pdf", "Facture n°NO2649040989.pdf", "Facture n_NO2649040989.pdf",
                     "Facture_n°NO2649040989.pdf", "Facture n° NO2649040989.pdf"):
            self.assertEqual(zoomalia.name_key(name), ("CMD", "NO2649040989"), name)
        self.assertIsNone(zoomalia.name_key("Facture_NO2649040989.pdf"))

    def test_next_page_sans_repli_sur_n_importe_quel_nav(self):
        scripts = []
        page = type("P", (), {"evaluate": lambda self, js: scripts.append(js)})()
        make(page)._next_page()
        self.assertNotIn("›", scripts[0])
        self.assertNotIn("»", scripts[0])
        self.assertIn("rel=\"next\"", scripts[0])


class FakeResponse:
    def __init__(self, body=b"", url="https://www.zoomalia.com/x", status=200, ctype=""):
        self._body, self.url, self.status = body, url, status
        self.ok = status < 400
        self.headers = {"content-type": ctype} if ctype else {}

    def body(self):
        return self._body

    def text(self):
        raise AssertionError("response.text() ne doit plus servir")


class FakeRequest:
    def __init__(self, responses):
        self.responses, self.urls = responses, []

    def get(self, url, timeout=0):
        self.urls.append(url)
        value = self.responses.get(url)
        if isinstance(value, Exception):
            raise value
        return value if value is not None else FakeResponse(status=404)


def site_with(request):
    session = type("Session", (), {"context": type("C", (), {"request": request})()})()
    return zoomalia.ZoomaliaBrowser(notify=lambda *_: None, session=session)


LOGO = "https://www.zoomalia.com//images/layout_responsive/img_logo_FR_black.png"


class Decodage(unittest.TestCase):
    def test_charset_de_l_entete_meta_et_repli_latin1(self):
        text = "<p>Net à payer é</p>"
        cases = ((text.encode("utf-8"), "text/html; charset=UTF-8"),
                 (("<meta charset=\"utf-8\">" + text).encode("utf-8"), "text/html"),
                 (("<meta http-equiv=\"Content-Type\" content=\"text/html; charset=iso-8859-1\">" + text).encode("latin-1"), "text/html"),
                 (text.encode("latin-1"), "text/html"))
        for body, ctype in cases:
            with self.subTest(ctype=ctype, body=body[:30]):
                url = zoomalia.INVOICE_URL + "NO1"
                html = site_with(FakeRequest({url: FakeResponse(body, url=url, ctype=ctype)})).invoice_html("NO1")
                self.assertIn("Net à payer é", html)


class ImagesIntegrees(unittest.TestCase):
    PAGE = f'<html><head></head><body><img class="l" src="{LOGO}"><img src="/img/b.gif"><img src="data:image/png;base64,AA=="></body></html>'

    def test_images_remplacees_par_des_data_uri(self):
        url = zoomalia.INVOICE_URL + "NO1"
        request = FakeRequest({
            url: FakeResponse(self.PAGE.encode(), url=url, ctype="text/html; charset=utf-8"),
            LOGO: FakeResponse(b"PNG", ctype="image/png"),
            "https://www.zoomalia.com/img/b.gif": FakeResponse(b"GIF", ctype="image/gif")})
        html = site_with(request).invoice_html("NO1")
        self.assertIn('src="data:image/png;base64,UE5H"', html)
        self.assertIn('src="data:image/gif;base64,R0lG"', html)
        self.assertNotIn(LOGO, html)
        self.assertIn('src="data:image/png;base64,AA=="', html)
        self.assertEqual(sorted(request.urls), sorted([url, LOGO, "https://www.zoomalia.com/img/b.gif"]))

    def test_telechargement_en_echec_image_laissee(self):
        url = zoomalia.INVOICE_URL + "NO1"
        request = FakeRequest({url: FakeResponse(self.PAGE.encode(), url=url, ctype="text/html; charset=utf-8"),
                               LOGO: IOError("réseau"),
                               "https://www.zoomalia.com/img/b.gif": FakeResponse(status=404)})
        html = site_with(request).invoice_html("NO1")
        self.assertIn(f'src="{LOGO}"', html)
        self.assertIn('src="/img/b.gif"', html)


# --- Z-F5 : connexion ---------------------------------------------------------------

class Page:
    def __init__(self, url, script=None, links=0, title=""):
        self.url = url
        self.polls = 0
        self.gotos = []
        self.script = script
        self.links = links
        self._title = title

    def wait_for_timeout(self, _ms):
        self.polls += 1
        if self.script:
            self.script(self, self.polls)

    def goto(self, url, **_):
        self.gotos.append(url)
        self.url = url

    def evaluate(self, _js):
        return self.links

    def title(self):
        return self._title


def make(page, notes=None):
    session = type("Session", (), {"context": object()})()
    site = zoomalia.ZoomaliaBrowser(notify=(notes.append if notes is not None else (lambda *_: None)), session=session)
    site._page = page
    return site


def end_after(n, then):
    def script(page, polls):
        if polls == n:
            then(page)
    return script


class F5Connexion(unittest.TestCase):
    def test_renvoi_vers_login_attente_sans_navigation(self):
        def done(p):
            p.url = zoomalia.ORDERS_URL
            p.links = 3
        page = Page("https://www.zoomalia.com/login/?r=%2Fmesachats%2Fcommandes%2F", end_after(N, done))
        site = make(page)
        self.assertTrue(site._on_login_page())
        site._wait_login()
        self.assertEqual(page.gotos, [])

    def test_page_cloudflare_attente_sans_navigation(self):
        for url, title in (("https://www.zoomalia.com/cdn-cgi/challenge-platform/h/b", ""),
                           ("https://www.zoomalia.com/login/", "Just a moment..."),
                           ("https://www.zoomalia.com/mesachats/commandes/", "Just a moment...")):
            def done(p):
                p.url, p._title, p.links = zoomalia.ORDERS_URL, "", 2
            page = Page(url, end_after(N, done), title=title)
            site = make(page)
            self.assertTrue(site._on_login_page(), url)
            site._wait_login()
            self.assertEqual(page.gotos, [], url)

    def test_compte_dashboard_une_seule_navigation_vers_les_commandes(self):
        def script(page, polls):
            if page.gotos:
                page.links = 4
        page = Page("https://www.zoomalia.com/compte/dashboard/", script)
        make(page)._wait_login()
        self.assertEqual(page.gotos, [zoomalia.ORDERS_URL])

    def test_mesachats_hors_login_est_un_signe_positif(self):
        site = make(Page("https://www.zoomalia.com/mesachats/commandes/?page=2"))
        self.assertTrue(site._connected())
        self.assertFalse(site._logged_in())         # aucun lien de facture lisible

    def test_login_et_autres_domaines_ne_sont_pas_un_signe_positif(self):
        for url in ("https://www.zoomalia.com/login/?connexion=1", "https://www.zoomalia.com/",
                    "https://example.com/compte/dashboard/"):
            self.assertFalse(make(Page(url))._connected(), url)

    def test_connecte_seulement_avec_des_liens_de_facture(self):
        self.assertTrue(make(Page(zoomalia.ORDERS_URL, links=5))._logged_in())
        self.assertFalse(make(Page(zoomalia.ORDERS_URL, links=0))._logged_in())
        self.assertFalse(make(Page("https://www.zoomalia.com/login/", links=5))._logged_in())

    def test_message_une_fois_apres_60_s(self):
        notes = []
        page = Page("https://www.zoomalia.com/", end_after(80, lambda p: setattr(p, "links", 1) or
                                                           setattr(p, "url", zoomalia.ORDERS_URL)))
        make(page, notes)._wait_login()
        self.assertEqual(notes, ["Zoomalia : si tu es connecté, ouvre la page des factures dans la fenêtre Chrome, "
                                 "l'application reprendra d'elle-même."])

    def test_facture_redirigee_vers_login_reconnexion_puis_refus(self):
        class Request:
            def __init__(self):
                self.urls = []

            def get(self, url, timeout=0):
                self.urls.append(url)
                return type("R", (), {"url": "https://www.zoomalia.com/login/?r=x", "status": 200, "ok": True,
                                      "text": lambda s: ""})()
        request = Request()
        session = type("Session", (), {"context": type("C", (), {"request": request})()})()
        site = zoomalia.ZoomaliaBrowser(notify=lambda *_: None, session=session)
        reopened = []
        site.open = lambda: reopened.append(1)
        with self.assertRaises(IOError) as raised:
            site.invoice_html("NO1")
        self.assertIn("refuse l'accès automatique", str(raised.exception))
        self.assertEqual(len(reopened), 1)
        self.assertEqual(len(request.urls), 2)


if __name__ == "__main__":
    unittest.main()
