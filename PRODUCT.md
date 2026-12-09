# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

Adrien, seul utilisateur. Il gère trois sociétés (ADN-Dev, ADN-Group, Solio)
qui ont chacune un compte Qonto. Au début de chaque mois, il prépare depuis son
Mac le dossier comptable du mois écoulé pour le cabinet. En cours de mois, il
lui arrive de vouloir joindre seulement les factures qui manquent.

## Product Purpose

QontoUpdate rassemble, pour un mois et pour chaque société, le relevé Qonto,
les relevés Bourse Direct (ADN-Group) et tous les justificatifs des
transactions, puis copie un zip dans le dossier de la société. Il retrouve
lui-même les factures manquantes (Amazon, Bouygues Telecom, Free, Zoomalia,
Google et CDVI dans les mails), les joint sur Qonto et ne demande une
décision à Adrien que pour ce qu'il ne sait pas justifier.

C'est un succès quand le mois est généré en une seule passe, sans rien
ajouter à la main sur Qonto, et qu'Adrien voit d'un coup d'œil ce qui reste à
vérifier.

## Operating Context

- Application Mac (`QontoUpdate.app`) qui lance un serveur Flask local et
  ouvre l'interface dans le navigateur, sur `http://localhost:8000`. L'app
  s'arrête quand l'onglet se ferme.
- Le traitement tourne dans un sous-processus (`getTransactionAttachments.py`).
  Il communique par des lignes structurées (`@@STATUS`, `@@DECISION`,
  `@@AMAZON`, `@@LEFT`) et attend les réponses sur son entrée standard.
- Le scraping se fait dans un Chrome au profil dédié (`browser-profile/`).
  Quand une session expire, Adrien se reconnecte à la main dans la fenêtre qui
  s'ouvre.
- Deux actions : **Générer le mois** (traitement complet) et **Joindre les
  justificatifs** (factures jointes sur Qonto, sans relevé ni zip).

## Capabilities and Constraints

- Le mois traité est choisi parmi les 13 derniers. Le mois en cours ne peut
  pas être généré, puisque son relevé Qonto n'est publié qu'au début du mois
  suivant. On peut seulement y joindre des justificatifs.
- Fichiers acceptés en dépôt : PDF, JPG ou PNG, 15 Mo au maximum. Rien n'est
  envoyé à Qonto avant validation.
- L'interface doit fonctionner hors réseau : aucune police, aucun script ni
  aucune image distante.
- Stack : Python 3.9 (`qontoenv`), Flask, HTML/CSS/JS natifs sans framework,
  tests pytest sans réseau (CI GitHub).

## Brand Commitments

- Direction visuelle Apple : sobriété, hiérarchie typographique, couleurs
  système, mouvement court et interruptible, `prefers-reduced-motion`
  respecté. C'est la règle globale d'Adrien.
- Interface en français, en tutoyant, avec des libellés qui nomment l'action
  et des erreurs qui donnent la cause exacte.
- Le nom de Qonto désigne la banque dont l'API est utilisée. L'app ne reprend
  ni son logo ni son identité visuelle.

## Product Principles

1. Ne jamais joindre ni signaler deux fois la même facture : l'anti-doublon
   passe avant l'automatisme.
2. Une cause exacte plutôt qu'un état vague : chaque orange ou rouge dit
   pourquoi et quel fichier est en cause.
3. Ne demander à Adrien que ce que l'app ne peut pas trancher, et lui laisser
   le choix d'arrêter.
4. Pas de repli silencieux : un relevé vient de l'API ou ne vient pas.
