# Spec 004 — Connexion aux espaces client sans rechargement

Statut : **arbitrages D1 et D2 tranchés le 07/12/2026**. Pas de changement d'écran : résumé de décision dans le dialogue, pas de `resume.html`.
Corrige l'attente de connexion des specs 001 (Amazon) et 002 (Bouygues, Free).

## Constat

Quand un espace client demande une connexion, l'application affiche la fenêtre
Chrome et attend (`SiteBrowser._wait_login`, `browser.py`). Toutes les 2 s,
si la page n'est **ni** reconnue comme une page de connexion **ni** comme la
page des factures, l'onglet est renvoyé vers l'accueil du site.

Les contrôles de sécurité (captcha, code SMS, validation sur un autre
appareil) passent par des adresses que le code ne connaît pas. La page est
donc rechargée pendant que l'utilisateur les remplit, et il doit recommencer.
Constaté sur **les trois sites** :

| Site | Page reconnue comme « connexion » | Rechargement |
| --- | --- | --- |
| Amazon | `/ap/…` seulement | toute autre page, toutes les 2 s (captcha `/errors/validateCaptcha`…) |
| Free | `subscribe.free.fr` seulement | toute autre page, toutes les 2 s |
| Bouygues | hors `www.bouyguestelecom.fr/mon-compte` | page de l'espace client autre que « Mes factures » toutes les 2 s ; « Mes factures » sans liste toutes les 16 s |

Le principe actuel est négatif : *ce qu'on ne reconnaît pas comme une page de
connexion est rechargé*. Toute nouvelle page de sécurité d'un site le casse.

## Ce qu'on propose

**Principe : tant que la connexion n'est pas confirmée, l'onglet appartient à
l'utilisateur.** L'application observe, elle ne navigue pas. Elle ne navigue
qu'après un **signe positif** de connexion, et une seule fois.

### D-F1 — Attente sans navigation

Pendant `_wait_login`, aucune navigation (`goto`, `reload`) sur l'onglet tant
que le signe de connexion du site (D-F2) est absent, quelle que soit la page
affichée, connue ou non. Une page inconnue → on attend.

### D-F2 — Signe positif de connexion, par site

| Site | Connecté si… | Puis |
| --- | --- | --- |
| Amazon | cookie `at-acbfr` ou `sess-at-acbfr` **apparu ou renouvelé depuis le début de l'attente** (lu dans la session, sans requête réseau ; le profil garde un ancien cookie même quand Amazon redemande la connexion), **et** l'onglet est sur `www.amazon.fr` hors `/ap/`, `/ax/` et `/errors/` | une navigation vers l'historique des commandes |
| Free | onglet sur `adsl.free.fr` avec `idt=` dans l'adresse (inchangé) | `invoice_links` ouvre `home.pl` (inchangé) |
| Bouygues | onglet sur `www.bouyguestelecom.fr/mon-compte/…` (l'espace client n'est servi qu'une fois connecté) | une navigation vers « Mes factures » si on n'y est pas déjà |

Bouygues : tant que l'onglet est déjà sur « Mes factures » (avant un éventuel
renvoi vers oauth), la navigation n'est pas consommée.

« Une seule fois » : si, après cette navigation, la liste n'est toujours pas
là, on n'enchaîne pas les rechargements (D-F3).

### D-F3 — « Mes factures » Bouygues sans liste

Cas connu de la spec 002 : la liste n'arrive parfois qu'après un rechargement.
L'utilisateur est alors déjà connecté (la page est dans l'espace client), donc
recharger n'interrompt aucun contrôle. On garde **un seul** rechargement,
après 30 s sans liste (au lieu de toutes les 16 s), puis on passe à D-F4.

### D-F4 — Message quand la connexion n'aboutit pas d'elle-même (arbitrage D2)

Si, au bout de 60 s sur une page qui n'est pas une page de connexion, aucune
liste n'a été lue, l'application l'écrit une fois dans le journal :
« <Site> : si tu es connecté, ouvre la page des factures dans la fenêtre
Chrome, l'application reprendra d'elle-même. » L'attente continue, sans limite.

## Ce qu'on ne fait pas

- Pas de bouton « Je suis connecté » dans l'application (option écartée en D2).
- Pas de changement du téléchargement, du rapprochement ni de la décision.
- Pas de détection des contrôles de sécurité eux-mêmes : on n'en a pas besoin,
  puisqu'on ne touche plus à l'onglet avant la connexion.

## Risques

- **Signe de connexion manqué** (Amazon change ses cookies, Bouygues redirige
  hors de `/mon-compte`) : l'application attend au lieu de naviguer.
  Atténuation : le message D-F4, et la reprise automatique dès que
  l'utilisateur affiche la page des factures.
- **Cookie Amazon encore présent alors que la session est expirée** : on
  naviguerait une fois vers l'historique et Amazon redirigerait vers `/ap/`,
  ce qui ramène à D-F1 (attente). Pas de boucle, puisqu'on ne navigue qu'une fois.

## Arbitrages

- **D1** — Sites concernés : Amazon, Bouygues et Free (constaté sur les trois).
- **D2** — Après la connexion, si la page des factures ne s'affiche pas :
  détection positive + message, sans bouton (proposition retenue).

## Tests (chaque élément de spec testé)

- D-F1 : pour chaque site, une page inconnue (captcha Amazon, page de
  vérification Free, page oauth Bouygues inconnue) pendant N tours d'attente
  → zéro `goto`.
- D-F2 : Amazon, cookie présent sur une page d'accueil → une seule navigation
  vers l'historique ; cookie absent → aucune. Bouygues sur `/mon-compte/dashboard`
  → une navigation vers « Mes factures ». Free connecté → aucune navigation pendant l'attente.
- D-F3 : « Mes factures » sans liste → un seul rechargement après 30 s,
  jamais un deuxième (`test_004_connexion.py` ; le test 002
  `test_bouygues_ecoute_toute_la_session_et_recharge_si_bloque` reste valable tel quel).
- D-F4 : message émis une fois après 60 s, l'attente continue.
