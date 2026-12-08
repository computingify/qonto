"""
Session Chrome commune aux sites de justificatifs (spec 002, B2).

Google Chrome installé (channel « chrome »), piloté par Playwright, avec un
seul profil réservé à QontoUpdate : `browser-profile/`. Amazon, Free et
Bouygues y gardent chacun leur session d'une fois sur l'autre. L'ancien
`amazon-profile/` (spec 001) est renommé au premier lancement : la session
Amazon est conservée.

La session démarre sans fenêtre. Dès qu'un site demande une connexion, elle est
relancée avec une fenêtre visible et le reste jusqu'à la fin du traitement.
"""

import os

HERE = os.path.dirname(os.path.abspath(__file__))
PROFILE_DIR = os.path.join(HERE, "browser-profile")
LEGACY_PROFILE_DIR = os.path.join(HERE, "amazon-profile")


def migrate_profile(profile=PROFILE_DIR, legacy=LEGACY_PROFILE_DIR):
    """amazon-profile/ devient browser-profile/, une seule fois."""
    if os.path.isdir(legacy) and not os.path.exists(profile):
        os.rename(legacy, profile)


class ChromeSession:
    def __init__(self, profile=PROFILE_DIR):
        self.profile = profile
        self.headless = True
        self._playwright = None
        self._context = None
        self._pages = {}

    def playwright(self):
        """Le moteur Playwright de la session (un seul par processus : l'API synchrone n'en admet pas deux)."""
        from playwright.sync_api import sync_playwright
        if self._playwright is None:
            migrate_profile(self.profile)
            self._playwright = sync_playwright().start()
        return self._playwright

    def _launch(self, headless):
        self.playwright()
        if self._context is not None:
            self._context.close()
        self._context = self._playwright.chromium.launch_persistent_context(
            self.profile, channel="chrome", headless=headless, accept_downloads=True,
            # Choix d'Adrien (08/12/2026) : sans ces marqueurs, Chrome ne s'annonce plus comme
            # piloté ; le contrôle Cloudflare de Zoomalia (spec 006) refusait sinon l'accès.
            ignore_default_args=["--enable-automation"],
            args=["--disable-blink-features=AutomationControlled"])
        self._pages = {}
        self.headless = headless

    @property
    def context(self):
        if self._context is None:
            self._launch(self.headless)
        return self._context

    def page(self, key):
        """Un onglet par site, recréé si la session a été relancée."""
        page = self._pages.get(key)
        if page is None or page.is_closed():
            context = self.context
            free = [p for p in context.pages if p not in self._pages.values()]
            page = free[0] if free else context.new_page()
            self._pages[key] = page
        return page

    def show(self):
        """Relance avec une fenêtre visible (connexion demandée)."""
        if self.headless or self._context is None:
            self._launch(headless=False)

    def close(self):
        try:
            if self._context is not None:
                self._context.close()
            if self._playwright is not None:
                self._playwright.stop()
        finally:
            self._context = self._playwright = None
            self._pages = {}
            self.headless = True


SESSION = ChromeSession()


class SiteBrowser:
    """
    Un site dans la session commune. Une sous-classe donne `name` (affiché à
    l'utilisateur), `home_url`, `_logged_in()` et `_on_login_page()`.
    Si le site demande une connexion, la fenêtre s'affiche et on attend sans
    limite (A4 de la spec 001).
    """

    name = ""
    home_url = ""
    hold_message = None     # message D-F4 propre au site ; par défaut celui de la spec 004

    def __init__(self, notify=print, session=None):
        self.notify = notify
        self.session = session or SESSION
        self._page = None

    def _logged_in(self):
        raise NotImplementedError

    def _on_login_page(self):
        raise NotImplementedError

    def _goto_home(self):
        self._page = self.session.page(self.name)
        self._page.goto(self.home_url, wait_until="domcontentloaded")
        self._settle()

    def _settle(self):
        """Laisse le site rediriger vers sa page de connexion s'il le doit."""

    def _connected(self):
        """Signe positif de connexion propre au site (cookie, adresse…). Par défaut : aucun."""
        return False

    def _begin_wait(self):
        """Appelé au début de l'attente (ex. : noter les cookies déjà présents). Par défaut : rien."""

    def _after_login(self):
        """
        L'unique navigation vers la page des factures, après un signe positif.
        Rend vrai si elle a navigué (la navigation est alors consommée). Par défaut : aucune.
        """
        return False

    def _on_hold_page(self):
        """Page où l'utilisateur est peut-être déjà connecté (hors pages de connexion connues)."""
        return not self._on_login_page()

    def _each_poll(self):
        """Appelé à chaque tour d'attente (2 s), sans navigation par défaut."""

    def _wait_login(self):
        """
        Spec 004 : tant que la connexion n'est pas confirmée, l'onglet appartient à
        l'utilisateur (captcha, code SMS… passent par des adresses inconnues). On
        n'y navigue qu'une fois, après un signe positif (`_connected`).
        """
        self._begin_wait()
        navigated = False
        warned = False
        idle = 0                            # tours consécutifs hors page de connexion
        while not self._logged_in():
            self._page.wait_for_timeout(2000)
            if self._logged_in():
                break
            if not navigated and self._connected():
                try:
                    navigated = bool(self._after_login())
                except Exception:
                    navigated = True        # une tentative seulement, même en échec
            try:
                self._each_poll()
            except Exception:
                pass
            idle = idle + 1 if self._on_hold_page() else 0
            if idle >= 30 and not warned:   # 60 s
                warned = True
                self.notify(self.hold_message or
                            f"{self.name} : si tu es connecté, ouvre la page des factures dans la fenêtre Chrome, "
                            "l'application reprendra d'elle-même.")

    def open(self):
        self._goto_home()
        if self._logged_in():
            return
        self.session.show()
        self._goto_home()
        if self._logged_in():
            return
        self.notify(f"{self.name} : connecte-toi à {self.name} dans la fenêtre Chrome ouverte, l'application attend.")
        self._wait_login()
        self.notify(f"{self.name} : connexion détectée, reprise.")

    @property
    def context(self):
        return self.session.context

    def close(self):
        self.session.close()
        self._page = None
