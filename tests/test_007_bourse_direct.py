"""Spec 007 — relevés Bourse Direct. Page, contexte, requêtes et pdf_text simulés (aucun réseau)."""

import contextlib
import io
import os
import shutil
import sys
import tempfile
import unittest
from datetime import datetime
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import boursedirect as bd  # noqa: E402
import getTransactionAttachments as gta  # noqa: E402
import status  # noqa: E402

FIXTURES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "bourse_direct")
NOV = datetime(2026, 11, 30)
OCT = datetime(2026, 10, 31)
ACCOUNT = "508TI00085608154EUR"
PDF = b"%PDF-1.4\n%fake\n"


def fixture(name):
    with open(os.path.join(FIXTURES, name), encoding="utf-8") as handle:
        return handle.read()


GET, NOVEMBRE, OCTOBRE = fixture("releves_get.html"), fixture("releves_novembre.html"), fixture("releves_octobre.html")


def pdf_text_for(kind, dt):
    """Texte du PDF tel que sources.pdf_text le rend (B-F4)."""
    d = f"{dt[6:8]}/{dt[4:6]}/{dt[:4]}"
    if kind == "compte":
        return f"RELEVE DE COMPTE\nCOMPTE N° {ACCOUNT}\nSOCIETE ADN GROUP\nLe {d}\nSolde au : {d}"
    return f"EVALUATION DE PORTEFEUILLE\n{ACCOUNT}\nLe {d}"


class Response:
    def __init__(self, text="", status=200, body=None, content_type="text/html"):
        self.status, self._text, self._body = status, text, body if body is not None else text.encode()
        self.ok = 200 <= status < 300
        self.headers = {"content-type": content_type}

    def text(self):
        return self._text

    def body(self):
        return self._body


class Request:
    """context.request : routes {url: Response ou liste de réponses}, journal des appels."""

    def __init__(self, routes=None, month_page=NOVEMBRE):
        self.routes = dict(routes or {})
        self.calls = []
        self.month_page = month_page

    def get(self, url, **_):
        self.calls.append(("GET", url))
        route = self.routes.get(url)
        if isinstance(route, list):
            route = route.pop(0) if len(route) > 1 else route[0]
        if route is None:
            raise AssertionError(f"GET inattendu : {url}")
        return route

    def post(self, url, form=None, **_):
        self.calls.append(("POST", url, form))
        return Response(self.month_page)


class Context:
    def __init__(self, request):
        self.request = request


class Page:
    def __init__(self, url="https://www.boursedirect.fr/fr/login", script=None):
        self.url, self.gotos, self.polls, self.script = url, [], 0, script

    def wait_for_timeout(self, _ms):
        self.polls += 1
        if self.script:
            self.script(self, self.polls)

    def goto(self, url, **_):
        self.gotos.append(url)
        self.url = url

    def is_closed(self):
        return False


class Session:
    def __init__(self, request, page=None):
        self.context = Context(request)
        self.shown = 0
        self._page = page or Page()

    def page(self, _key):
        return self._page

    def show(self):
        self.shown += 1


class Clock:
    """Chaque appel avance de 2 s : une boucle d'attente (2 s par tour) simulée."""

    def __init__(self, step=2.0):
        self.now, self.step = 0.0, step

    def __call__(self):
        self.now += self.step
        return self.now


def releves(page_text):
    return Response(page_text)


def pdf_routes(nc="1", rows=(("compte", "20261130"), ("titres", "20261130")), body=PDF):
    return {bd.pdf_url(kind, nc, dt): Response(status=200, body=body, content_type="application/pdf")
            for kind, dt in rows}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.out = os.path.join(self.tmp, "2026_11_adn-group")

    def run_fetch(self, request, when=NOV, account="", texts=None, report=None):
        report = report or status.Report("adn-group")
        browser = bd.BourseDirectBrowser(notify=lambda *_: None, session=Session(request))
        texts = texts or {}

        def fake_text(path):
            with open(path, "rb") as handle:
                data = handle.read()
            return texts.get(data, "")
        with mock.patch("sources.pdf_text", side_effect=fake_text), mock.patch("sys.stdout", io.StringIO()):
            saved = bd.fetch_statements(browser, self.out, when, report, wanted_account=account)
        return saved, report


class Lecture(Base):
    """B-F3 : lecture des fixtures réelles."""

    def test_mois_novembre_est_rlvcombo_1(self):
        self.assertEqual(bd.find_month_value(bd.parse_months(GET), NOV), "1")

    def test_mois_octobre_est_rlvcombo_2_et_accents_decodes(self):
        self.assertEqual(bd.find_month_value(bd.parse_months(GET), OCT), "2")
        self.assertEqual(bd.find_month_value(bd.parse_months(GET), datetime(2026, 8, 31)), "4")     # Août
        self.assertEqual(bd.find_month_value(bd.parse_months(GET), datetime(2026, 2, 28)), "10")    # Février

    def test_mois_absent(self):
        self.assertIsNone(bd.find_month_value(bd.parse_months(GET), datetime(2026, 12, 31)))
        self.assertIsNone(bd.find_month_value(bd.parse_months(GET), datetime(2024, 12, 31)))

    def test_compte_unique(self):
        accounts = bd.parse_accounts(GET)
        self.assertEqual(len(accounts), 1)
        self.assertEqual(bd.account_number(accounts[0][1]), ACCOUNT)
        self.assertEqual(bd.pick_account(accounts)[0], accounts[0])

    def test_plusieurs_comptes_celui_de_la_configuration(self):
        accounts = [("1", "111AAA SOCIETE X"), ("2", f"{ACCOUNT} SOCIETE ADN GROUP")]
        self.assertEqual(bd.pick_account(accounts, ACCOUNT)[0], ("2", f"{ACCOUNT} SOCIETE ADN GROUP"))

    def test_plusieurs_comptes_sans_configuration_ou_inconnu_est_une_erreur(self):
        accounts = [("1", "111AAA SOCIETE X"), ("2", "222BBB SOCIETE Y")]
        self.assertIsNone(bd.pick_account(accounts, "")[0])
        self.assertIsNone(bd.pick_account(accounts, ACCOUNT)[0])
        self.assertIsNone(bd.pick_account([], ACCOUNT)[0])

    def test_dt_novembre(self):
        self.assertEqual(bd.statement_dates(NOVEMBRE, "compte"), ["20261130"])
        self.assertEqual(bd.statement_dates(NOVEMBRE, "titres"), ["20261130"])

    def test_dt_octobre_dernier_jour_ouvre_pour_le_compte(self):
        self.assertEqual(bd.statement_dates(OCTOBRE, "compte"), ["20261030"])      # pas le 31
        self.assertEqual(bd.statement_dates(OCTOBRE, "titres"), ["20261031"])

    def test_dt_dans_le_mois(self):
        self.assertTrue(bd.in_month("20261030", OCT))
        self.assertFalse(bd.in_month("20261130", OCT))

    def test_formulaire_frmrlv(self):
        self.assertTrue(bd.has_months_form(GET))
        self.assertFalse(bd.has_months_form("<html><form id='login'></form></html>"))

    def test_url_pdf(self):
        self.assertEqual(bd.pdf_url("compte", "1", "20261030"),
                         "https://www.boursedirect.fr/priv/new/releveCompte.php?nc=1&type=RE&dt=20261030&trash=/avis.pdf&pdf=1")
        self.assertEqual(bd.pdf_url("titres", "1", "20261031"),
                         "https://www.boursedirect.fr/priv/new/releveTitres.php?nc=1&type=RT&dt=20261031&trash=/avis.pdf&pdf=1")


class Connexion(Base):
    """B-F1/B-F2 : connexion par requête, aucune navigation de l'onglet."""

    def browser(self, routes, script=None):
        page = Page(script=script)
        request = Request(routes)
        session = Session(request, page)
        return bd.BourseDirectBrowser(notify=lambda *_: None, session=session, clock=Clock()), page, session, request

    def test_deja_connecte_ni_fenetre_ni_goto(self):
        browser, page, session, request = self.browser({bd.RELEVES_URL: releves(GET)})
        browser.open()
        self.assertEqual(session.shown, 0)
        self.assertEqual(page.gotos, [])
        self.assertEqual(len(request.calls), 1)

    def test_sans_frmrlv_fenetre_et_zero_goto_pendant_l_attente(self):
        login = Response("<html>Connexion</html>")
        # Les 12 premiers GET : non connecté ; le 13e : connecté.
        browser, page, session, request = self.browser({bd.RELEVES_URL: [login] * 12 + [releves(GET)]})
        notes = []
        browser.notify = notes.append
        browser.open()
        self.assertEqual(session.shown, 1)
        # Seuls gotos : la page de connexion à l'ouverture, avant l'attente (comme les autres sites).
        self.assertEqual(page.gotos, [bd.LOGIN_URL, bd.LOGIN_URL])
        self.assertTrue(page.polls >= 10)
        self.assertTrue(any("connexion détectée" in n for n in notes))

    def test_aucun_goto_pendant_la_boucle_d_attente(self):
        login = Response("<html>Connexion</html>")
        browser, page, session, request = self.browser({bd.RELEVES_URL: [login] * 30 + [releves(GET)]})
        browser._page = page
        browser._checked_at = None
        page.gotos.clear()
        browser._wait_login()
        self.assertEqual(page.gotos, [])
        self.assertGreater(page.polls, 20)

    def test_get_de_controle_au_plus_toutes_les_5_secondes(self):
        login = Response("<html>Connexion</html>")
        browser, page, session, request = self.browser({bd.RELEVES_URL: [login] * 40 + [releves(GET)]})
        browser._page = page
        browser._wait_login()          # horloge simulée : 2 s par appel, boucle à 2 appels par tour
        gets = len(request.calls)
        # chaque tour lit l'horloge 2 fois (4 s) : jamais plus d'un GET par 5 s simulées
        self.assertLessEqual(gets * bd.CHECK_EVERY, browser.clock.now + bd.CHECK_EVERY)

    def test_message_au_bout_de_60_s_sans_limite(self):
        login = Response("<html>Connexion</html>")
        page = Page(url="https://www.boursedirect.fr/fr/ailleurs")
        request = Request({bd.RELEVES_URL: [login] * 100 + [releves(GET)]})
        browser = bd.BourseDirectBrowser(notify=lambda *_: None, session=Session(request, page), clock=Clock())
        notes = []
        browser.notify = notes.append
        browser._page = page
        browser._wait_login()
        self.assertEqual(sum(n == bd.BourseDirectBrowser.hold_message for n in notes), 1)
        self.assertFalse(any("page des factures" in n for n in notes))

    def test_reponse_en_erreur_n_est_pas_connecte(self):
        browser, page, session, request = self.browser({bd.RELEVES_URL: Response(GET, status=302)})
        self.assertFalse(browser._logged_in())


class Telechargement(Base):
    """B-F4 / B-F3 : relevés téléchargés, contrôlés, enregistrés."""

    def good_texts(self, dt_compte="20261130", dt_titres="20261130"):
        return {PDF + b"C": pdf_text_for("compte", dt_compte), PDF + b"T": pdf_text_for("titres", dt_titres)}

    def request(self, month_page=NOVEMBRE, dts=(("compte", "20261130"), ("titres", "20261130")), bodies=None):
        bodies = bodies or {"compte": PDF + b"C", "titres": PDF + b"T"}
        routes = {bd.RELEVES_URL: releves(GET)}
        for kind, dt in dts:
            routes[bd.pdf_url(kind, "1", dt)] = Response(status=200, body=bodies[kind], content_type="application/pdf")
        return Request(routes, month_page)

    def test_deux_pdf_corrects_enregistres(self):
        saved, report = self.run_fetch(self.request(), texts=self.good_texts())
        self.assertEqual(report.errors, [])
        self.assertEqual(sorted(os.listdir(self.out)),
                         ["Relevé_de_compte_Bourse_Direct.pdf", "Relevé_de_titres_Bourse_Direct.pdf"])
        self.assertEqual(saved, {"compte": "20261130", "titres": "20261130"})
        self.assertEqual(bd.summary_line(saved),
                         "Bourse Direct : relevé de compte du 30/11/2026, relevé de titres du 30/11/2026")

    def test_page_en_iso_8859_15_lue_sans_erreur(self):
        request = self.request()
        page = releves(GET)
        raw = page.body().replace(b"</form>", "Relevés à télécharger</form>".encode("iso-8859-15"), 1)
        request.routes[bd.RELEVES_URL] = Response(status=200, body=raw, content_type="text/html; charset=ISO-8859-15")
        saved, report = self.run_fetch(request, texts=self.good_texts())
        self.assertEqual(report.errors, [])
        self.assertEqual(saved, {"compte": "20261130", "titres": "20261130"})

    def test_ecriture_impossible_rouge_sans_interrompre(self):
        with mock.patch("shutil.move", side_effect=OSError("disque plein")):
            saved, report = self.run_fetch(self.request(), texts=self.good_texts())
        self.assertEqual(saved, {})
        self.assertEqual(len(report.errors), 2)
        self.assertIn("non enregistré", report.errors[0])

    def test_post_avec_nc_et_rlvcombo_lus(self):
        request = self.request()
        self.run_fetch(request, texts=self.good_texts())
        self.assertIn(("POST", bd.RELEVES_URL + "?", {"nc": "1", "RlvCombo": "1"}), request.calls)

    def test_octobre_utilise_les_dt_de_la_page(self):
        request = self.request(OCTOBRE, dts=(("compte", "20261030"), ("titres", "20261031")))
        saved, report = self.run_fetch(request, when=OCT,
                                       texts=self.good_texts("20261030", "20261031"))
        self.assertEqual(report.errors, [])
        self.assertIn(("POST", bd.RELEVES_URL + "?", {"nc": "1", "RlvCombo": "2"}), request.calls)
        self.assertEqual(saved, {"compte": "20261030", "titres": "20261031"})

    def test_mois_absent_rouge(self):
        saved, report = self.run_fetch(self.request(), when=datetime(2026, 12, 31), texts={})
        self.assertEqual(report.errors, ["Relevé Bourse Direct de décembre 2026 pas encore disponible"])
        self.assertFalse(os.path.exists(self.out))

    def test_dt_hors_du_mois_rouge_et_rien_telecharge(self):
        request = self.request(NOVEMBRE)       # la page de novembre répond pour un mois d'octobre demandé
        saved, report = self.run_fetch(request, when=OCT, texts=self.good_texts())
        self.assertEqual(saved, {})
        self.assertEqual(len(report.errors), 2)
        self.assertIn("Relevé de compte Bourse Direct d'un autre mois", report.errors[0])
        self.assertEqual([c for c in request.calls if c[0] == "GET"], [("GET", bd.RELEVES_URL)])

    def test_reponse_html_au_lieu_du_pdf_rouge(self):
        request = self.request()
        request.routes[bd.pdf_url("compte", "1", "20261130")] = Response("<html>login</html>", content_type="text/html")
        saved, report = self.run_fetch(request, texts=self.good_texts())
        self.assertEqual(list(saved), ["titres"])
        self.assertEqual(len(report.errors), 1)
        self.assertIn("Relevé de compte Bourse Direct non téléchargé", report.errors[0])
        self.assertEqual(os.listdir(self.out), ["Relevé_de_titres_Bourse_Direct.pdf"])

    def test_pdf_sans_signature_rouge(self):
        request = self.request()
        request.routes[bd.pdf_url("titres", "1", "20261130")] = Response(
            status=200, body=b"<html>", content_type="application/pdf")
        saved, report = self.run_fetch(request, texts=self.good_texts())
        self.assertEqual(list(saved), ["compte"])
        self.assertIn("Relevé de titres Bourse Direct non téléchargé", report.errors[0])

    def test_refus_http_rouge(self):
        request = self.request()
        request.routes[bd.pdf_url("compte", "1", "20261130")] = Response(status=403, content_type="text/html")
        saved, report = self.run_fetch(request, texts=self.good_texts())
        self.assertIn("403", report.errors[0])

    def test_date_precedee_d_un_mot_en_le_refusee(self):
        text = "RELEVE DE COMPTE " + ACCOUNT + " DISPONIBLE 30/11/2026"
        self.assertEqual(bd.check_pdf_text(text, "compte", ACCOUNT, "20261130"), "« Le 30/11/2026 » absent")
        self.assertIsNone(bd.check_pdf_text("RELEVE DE COMPTE " + ACCOUNT + " Le 30/11/2026", "compte", ACCOUNT, "20261130"))

    def test_texte_sans_la_date_rouge(self):
        texts = self.good_texts()
        texts[PDF + b"C"] = pdf_text_for("compte", "20261031")
        saved, report = self.run_fetch(self.request(), texts=texts)
        self.assertEqual(list(saved), ["titres"])
        self.assertEqual(report.errors, ["Relevé de compte Bourse Direct illisible ou d'un autre mois — « Le 30/11/2026 » absent"])
        self.assertFalse(os.path.exists(os.path.join(self.out, "Relevé_de_compte_Bourse_Direct.pdf")))

    def test_titres_sans_evaluation_rouge_compte_quand_meme_enregistre(self):
        texts = self.good_texts()
        texts[PDF + b"T"] = "RELEVE DE COMPTE\n" + ACCOUNT + "\nLe 30/11/2026"
        saved, report = self.run_fetch(self.request(), texts=texts)
        self.assertEqual(list(saved), ["compte"])
        self.assertEqual(len(report.errors), 1)
        self.assertIn("Relevé de titres Bourse Direct illisible ou d'un autre mois", report.errors[0])
        self.assertEqual(os.listdir(self.out), ["Relevé_de_compte_Bourse_Direct.pdf"])

    def test_texte_illisible_rouge(self):
        saved, report = self.run_fetch(self.request(), texts={})
        self.assertEqual(saved, {})
        self.assertEqual(len(report.errors), 2)

    def test_mauvais_compte_dans_le_pdf_rouge(self):
        texts = self.good_texts()
        texts[PDF + b"C"] = texts[PDF + b"C"].replace(ACCOUNT, "999ZZ")
        saved, report = self.run_fetch(self.request(), texts=texts)
        self.assertEqual(list(saved), ["titres"])

    def test_page_sans_frmrlv_rouge(self):
        request = Request({bd.RELEVES_URL: releves("<html>Connexion</html>")})
        saved, report = self.run_fetch(request)
        self.assertEqual(report.errors, ["Page Relevés Bourse Direct inattendue — formulaire des mois introuvable"])

    def test_plusieurs_comptes_sans_configuration_rouge(self):
        two = GET.replace('<option value="1" selected>', '<option value="2">111AAA AUTRE</option>\n<option value="1" selected>')
        request = Request({bd.RELEVES_URL: releves(two)})
        saved, report = self.run_fetch(request, account="")
        self.assertIn("Compte Bourse Direct introuvable", report.errors[0])

    def test_plusieurs_comptes_celui_de_la_configuration_choisi(self):
        two = GET.replace('<option value="1" selected>', '<option value="2">111AAA AUTRE</option>\n<option value="1" selected>')
        request = self.request()
        request.routes[bd.RELEVES_URL] = releves(two)
        saved, report = self.run_fetch(request, account=ACCOUNT, texts=self.good_texts())
        self.assertEqual(report.errors, [])
        self.assertIn(("POST", bd.RELEVES_URL + "?", {"nc": "1", "RlvCombo": "1"}), request.calls)

    def test_reseau_en_panne_rouge(self):
        request = Request({})            # GET inattendu -> exception
        saved, report = self.run_fetch(request)
        self.assertIn("Bourse Direct injoignable", report.errors[0])


class Etape(Base):
    """B-F1 / B-F5 : place de l'étape dans processSociety, aucun repli sur ~/Downloads."""

    def process(self, society, calls, downloads=None, real_step=False):
        class Fake:
            report = status.Report(society)
            attachments = {}     # spec 011 : aucun justificatif, le relevé HTML doit sortir sans erreur
            leftIds = {}

            def downloadStatement(self, directory):
                calls.append("qonto")
                return ["releve.pdf"], ""

            def run(self):
                return status.Report(society)

        def step(dir_name, when, report, browser=None):
            calls.append("bourse")
            return {}
        cwd = os.getcwd()
        os.chdir(self.tmp)
        self.addCleanup(os.chdir, cwd)
        patches = [mock.patch.object(gta, "buildQonto", return_value=Fake()), mock.patch("sys.stdout", io.StringIO()),
                   mock.patch.object(gta, "qontoMonthTransactions", return_value=[])]
        if not real_step:
            patches.append(mock.patch.object(gta.boursedirect, "download_statements", side_effect=step))
        if downloads:
            patches.append(mock.patch("extInfoAccess.getDownloadDir", return_value=downloads))
        with contextlib.ExitStack() as stack:
            for patch in patches:
                stack.enter_context(patch)
            return gta.processSociety(society, NOV, False)

    def test_adn_group_l_etape_tourne_avant_le_releve_qonto(self):
        calls = []
        self.process(gta.Society.ADN_GROUP, calls)
        self.assertEqual(calls[:2], ["bourse", "qonto"])

    def test_le_releve_html_sort_sans_erreur(self):
        # Garde-fou : sans ce point, ces tests passaient par le chemin d'échec du relevé sans le voir.
        for society in (gta.Society.ADN_GROUP, gta.Society.ADN_DEV):
            report = self.process(society, [])
            self.assertFalse([e for e in report.errors if "Relevé HTML" in str(e)], report.errors)

    def test_adn_dev_et_solio_jamais_appelee(self):
        for society in (gta.Society.ADN_DEV, gta.Society.SOLIO):
            calls = []
            self.process(society, calls)
            self.assertNotIn("bourse", calls)

    def test_adn_dev_n_ouvre_aucun_navigateur(self):
        with mock.patch.object(bd, "BourseDirectBrowser") as browser_class:
            self.process(gta.Society.ADN_DEV, [], real_step=True)
        browser_class.assert_not_called()

    def test_telechargement_en_echec_pdf_de_downloads_ignore(self):
        downloads = os.path.join(self.tmp, "Downloads")
        os.makedirs(downloads)
        stray = os.path.join(downloads, "pdf_123.pdf")
        with open(stray, "wb") as handle:
            handle.write(PDF)
        browser = mock.Mock()
        browser.open.return_value = None
        browser._fetch.side_effect = OSError("réseau")
        with mock.patch.object(bd, "BourseDirectBrowser", return_value=browser):
            report = self.process(gta.Society.ADN_GROUP, [], downloads=downloads, real_step=True)
        self.assertIn("Bourse Direct injoignable", " ".join(report.errors))
        self.assertTrue(os.path.exists(stray))
        dir_name = os.path.join(self.tmp, NOV.strftime("%Y_%m_") + "adn-group")
        self.assertFalse(os.path.exists(os.path.join(dir_name, "pdf_123.pdf")))
        self.assertFalse(os.path.exists(os.path.join(dir_name, "Relevé_de_compte_Bourse_Direct.pdf")))

    def test_manage_statement_supprime(self):
        self.assertFalse(hasattr(gta, "manageStatement"))

    def test_connexion_impossible_rouge(self):
        report = status.Report("adn-group")
        browser = mock.Mock()
        browser.open.side_effect = RuntimeError("Chrome introuvable")
        with mock.patch("sys.stdout", io.StringIO()):
            self.assertEqual(bd.download_statements(self.out, NOV, report, browser=browser), {})
        self.assertIn("Connexion Bourse Direct impossible", report.errors[0])


if __name__ == "__main__":
    unittest.main()
