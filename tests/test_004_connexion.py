"""Spec 004 — connexion sans rechargement. Pages, cookies et session simulés."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import amazon  # noqa: E402
import telecom  # noqa: E402

N = 60          # tours d'attente (2 s chacun) pour les scénarios « longue attente »


class Page:
    """Fausse page : `script(page, n)` est appelé à chaque tour et pilote le scénario ; `stop` la fin."""

    def __init__(self, url, script=None, stop=None):
        self.url = url
        self.polls = 0
        self.gotos = []
        self.script = script
        self.stop = stop

    def wait_for_timeout(self, _ms):
        self.polls += 1
        if self.script:
            self.script(self, self.polls)

    def goto(self, url, **_):
        self.gotos.append(url)
        self.url = url


class Context:
    def __init__(self, cookies=()):
        self._cookies = [{"name": n} for n in cookies]
        self.handlers = []
        self.asked = []

    def cookies(self, url=None):
        self.asked.append(url)
        return self._cookies

    def on(self, event, handler):
        self.handlers.append(handler)


def session(context):
    return type("Session", (), {"context": context})()


def make(cls, page, context=None, notes=None):
    site = cls(notify=(notes.append if notes is not None else (lambda *_: None)),
               session=session(context or Context()))
    site._page = page
    return site


def end_after(n, then):
    """Script : au n-ième tour, `then(page)` met fin à l'attente."""
    def script(page, polls):
        if polls == n:
            then(page)
    return script


class AmazonCase(unittest.TestCase):
    def amazon(self, page, cookies=(), notes=None):
        return make(amazon.AmazonBrowser, page, Context(cookies), notes)

    def test_cf1_page_inconnue_captcha_zero_goto(self):
        page = Page("https://www.amazon.fr/errors/validateCaptcha",
                    end_after(N, lambda p: setattr(p, "url", "https://www.amazon.fr/gp/css/order-history")))
        self.amazon(page, cookies=("at-acbfr",))._wait_login()
        self.assertEqual(page.gotos, [])

    def test_cf1_page_inconnue_sans_cookie_zero_goto(self):
        page = Page("https://www.amazon.fr/une/page/inconnue",
                    end_after(N, lambda p: setattr(p, "url", "https://www.amazon.fr/your-orders")))
        site = self.amazon(page)
        site._wait_login()
        self.assertEqual(page.gotos, [])
        self.assertEqual(site.context.asked[0], "https://www.amazon.fr")   # cookies lus dans la session

    def test_cf1_page_de_connexion_zero_goto(self):
        page = Page("https://www.amazon.fr/ap/signin",
                    end_after(N, lambda p: setattr(p, "url", "https://www.amazon.fr/gp/css/order-history")))
        self.amazon(page, cookies=("sess-at-acbfr",))._wait_login()
        self.assertEqual(page.gotos, [])

    def test_cf2_cookie_present_une_seule_navigation(self):
        for cookie in ("at-acbfr", "sess-at-acbfr"):
            page = Page("https://www.amazon.fr/", end_after(
                N, lambda p: setattr(p, "url", "https://www.amazon.fr/gp/css/order-history")))
            self.amazon(page, cookies=(cookie,))._wait_login()
            self.assertEqual(page.gotos, [amazon.ORDERS_URL], cookie)

    def test_cf2_cookie_absent_aucune_navigation(self):
        page = Page("https://www.amazon.fr/", end_after(
            N, lambda p: setattr(p, "url", "https://www.amazon.fr/gp/css/order-history")))
        self.amazon(page, cookies=("autre",))._wait_login()
        self.assertEqual(page.gotos, [])

    def test_cf2_session_expiree_renvoyee_vers_ap_pas_de_boucle(self):
        def script(page, polls):
            if page.gotos:                  # Amazon renvoie vers la connexion
                page.url = "https://www.amazon.fr/ap/signin"
            if polls == N:
                page.url = "https://www.amazon.fr/gp/css/order-history"
        page = Page("https://www.amazon.fr/", script)
        self.amazon(page, cookies=("at-acbfr",))._wait_login()
        self.assertEqual(page.gotos, [amazon.ORDERS_URL])

    def test_cf4_message_une_fois_apres_60_s_et_attente_continue(self):
        notes = []
        seen = {}

        def script(page, polls):
            seen[polls] = len(notes)
            if polls == 100:
                page.url = "https://www.amazon.fr/gp/css/order-history"
        page = Page("https://www.amazon.fr/errors/validateCaptcha", script)
        self.amazon(page, notes=notes)._wait_login()
        self.assertEqual(page.polls, 100)       # l'attente a continué bien après 60 s
        self.assertEqual(seen[29], 0)
        self.assertEqual(seen[31], 1)           # émis au 30e tour (60 s)
        self.assertEqual(notes, ["Amazon : si tu es connecté, ouvre la page des factures dans la fenêtre Chrome, "
                                 "l'application reprendra d'elle-même."])

    def test_cf4_pas_de_message_sur_page_de_connexion(self):
        notes = []
        page = Page("https://www.amazon.fr/ap/signin",
                    end_after(N, lambda p: setattr(p, "url", "https://www.amazon.fr/gp/css/order-history")))
        self.amazon(page, notes=notes)._wait_login()
        self.assertEqual(notes, [])


class FreeCase(unittest.TestCase):
    def test_cf1_page_de_verification_zero_goto(self):
        page = Page("https://subscribe.free.fr/auth/verification",
                    end_after(N, lambda p: setattr(p, "url", "https://adsl.free.fr/home.pl?id=1&idt=abc")))
        make(telecom.FreeBrowser, page)._wait_login()
        self.assertEqual(page.gotos, [])

    def test_cf1_page_inconnue_zero_goto(self):
        page = Page("https://www.free.fr/autre",
                    end_after(N, lambda p: setattr(p, "url", "https://adsl.free.fr/home.pl?id=1&idt=abc")))
        make(telecom.FreeBrowser, page)._wait_login()
        self.assertEqual(page.gotos, [])

    def test_cf2_free_connecte_aucune_navigation_pendant_l_attente(self):
        page = Page("https://adsl.free.fr/home.pl?id=1&idt=abc")
        make(telecom.FreeBrowser, page)._wait_login()
        self.assertEqual((page.gotos, page.polls), ([], 0))

    def test_cf4_message_une_fois_apres_60_s(self):
        notes = []
        page = Page("https://www.free.fr/autre",
                    end_after(80, lambda p: setattr(p, "url", "https://adsl.free.fr/home.pl?id=1&idt=abc")))
        make(telecom.FreeBrowser, page, notes=notes)._wait_login()
        self.assertEqual(len(notes), 1)
        self.assertTrue(notes[0].startswith("Free : si tu es connecté"))


class BouyguesCase(unittest.TestCase):
    MES_FACTURES = "https://www.bouyguestelecom.fr/mon-compte/mes-factures"

    def test_cf1_page_oauth_inconnue_zero_goto(self):
        site = []
        page = Page("https://oauth2.bouyguestelecom.fr/inconnue",
                    end_after(N, lambda p: site[0].__setattr__("_response", object())))
        site.append(make(telecom.BouyguesBrowser, page))
        site[0]._wait_login()
        self.assertEqual(page.gotos, [])

    def test_cf2_tableau_de_bord_une_navigation_vers_mes_factures(self):
        site = []
        page = Page("https://www.bouyguestelecom.fr/mon-compte/dashboard",
                    end_after(10, lambda p: site[0].__setattr__("_response", object())))
        site.append(make(telecom.BouyguesBrowser, page))
        site[0]._wait_login()
        self.assertEqual(page.gotos, [telecom.BOUYGUES_HOME])

    def test_cf2_deja_sur_mes_factures_pas_de_navigation_avant_30_s(self):
        site = []
        page = Page(self.MES_FACTURES, end_after(14, lambda p: site[0].__setattr__("_response", object())))
        site.append(make(telecom.BouyguesBrowser, page))
        site[0]._wait_login()
        self.assertEqual(page.gotos, [])

    def test_cf3_un_seul_rechargement_apres_30_s_jamais_deux(self):
        site = []
        at = {}

        def script(page, polls):
            if page.gotos and "reload" not in at:
                at["reload"] = polls
            if polls == 200:
                site[0]._response = object()
        page = Page(self.MES_FACTURES, script)
        site.append(make(telecom.BouyguesBrowser, page))
        site[0]._wait_login()
        self.assertEqual(page.gotos, [telecom.BOUYGUES_HOME])
        self.assertEqual(at["reload"], 16)      # goto au 15e tour (30 s), vu par le script au suivant

    def test_cf4_message_une_fois_apres_60_s_et_attente_continue(self):
        site = []
        notes = []
        seen = {}

        def script(page, polls):
            seen[polls] = len(notes)
            if polls == 100:
                site[0]._response = object()
        page = Page(self.MES_FACTURES, script)
        site.append(make(telecom.BouyguesBrowser, page, notes=notes))
        site[0]._wait_login()
        self.assertEqual(page.polls, 100)
        self.assertEqual((seen[29], seen[31]), (0, 1))
        self.assertEqual(len(notes), 1)
        self.assertTrue(notes[0].startswith("Bouygues : si tu es connecté"))

    def test_attente_rejouee_autorise_un_nouveau_rechargement(self):
        site = []
        page = Page(self.MES_FACTURES, end_after(16, lambda p: site[0].__setattr__("_response", object())))
        site.append(make(telecom.BouyguesBrowser, page))
        site[0]._wait_login()
        site[0]._response = None
        page.script = end_after(page.polls + 16, lambda p: site[0].__setattr__("_response", object()))
        site[0]._wait_login()
        self.assertEqual(len(page.gotos), 2)    # un par attente, pas plus


if __name__ == "__main__":
    unittest.main()
