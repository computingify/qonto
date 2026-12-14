========================================
  QontoUpdate.app — Application Mac
========================================

USAGE NORMAL : double-cliquer sur QontoUpdate.app.
L'interface s'ouvre dans le navigateur (http://localhost:8000).
Pour arrêter : clic droit sur l'icône du Dock -> Quitter.

Astuce : glisser QontoUpdate.app dans le Dock pour le garder à portée.

--- RÉGLAGE UNIQUE (première utilisation) ---
macOS bloque l'accès aux dossiers Documents / Downloads pour les
applications lancées par double-clic. La première fois, l'app ouvre
automatiquement les Réglages Système au bon endroit :

  Réglages Système -> Confidentialité et sécurité
                   -> Accès complet au disque (Full Disk Access)

Ajouter / cocher « QontoUpdate », puis relancer l'app.
(Étape à faire une seule fois.)

Logs de l'app : ~/Library/Logs/QontoUpdate.log

----------------------------------------
  Liste des sociétés et deux actions (spec 009)
----------------------------------------
Le mois est le titre de la fenêtre : flèches ‹ › ou clic sur le titre pour
choisir. Le mois en cours porte la pastille « en cours » : « Générer le
mois » n'y est pas proposée (le relevé Qonto n'est publié qu'au début du
mois suivant), seule « Joindre les justificatifs » l'est.
- « Générer le mois » : relevés Qonto et Bourse Direct, justificatifs, puis
  zip copié dans le dossier de chaque société (traitement complet).
- « Joindre les justificatifs » : factures Amazon, Bouygues, Free,
  Zoomalia (sites) et Google, CDVI (mails) jointes sur Qonto. Ni relevé, ni
  Bourse Direct, ni zip : elles entrent dans le zip à la prochaine génération.
Chaque société a une case, cochée par défaut : seules les sociétés cochées
sont traitées (« Non sélectionnée » sinon). Aucune cochée : rien ne démarre.

Chaque société est une ligne avec une icône d'état :
Cercle gris  : en attente        Sablier bleu : en cours
Coche verte  : terminé sans problème
Triangle orange : terminé, mais un point à vérifier
          (zip non copié car déjà présent, transaction sans
           justificatif…)
Croix rouge  : échec — le zip est incomplet ou n'a pas été produit
          (relevé Qonto non récupéré, API injoignable, clé
           invalide, relevé Bourse Direct introuvable, illisible ou d'un autre
           mois, mois pas encore publié, copie impossible…)
Une ligne orange ou rouge se déplie au clic et donne la cause exacte, avec
le nom de fichier attendu quand il s'agit d'un relevé. Les compteurs
affichés sous une société sont ceux d'Amazon (jointes, sans justificatif,
en attente de décision) ; les problèmes Free, Bouygues et Zoomalia restent
visibles dans le détail. Les problèmes généraux (mois invalide…) sont dans
un bandeau au-dessus de la liste. Le journal brut est replié sous la liste.
L'apparence suit le réglage clair ou sombre du Mac.

----------------------------------------
  Relevés de compte
----------------------------------------
Les relevés Qonto sont téléchargés automatiquement via l'API
(endpoint /v2/statements) : plus rien à faire à la main, ni mail,
ni navigateur, ni dépôt dans ~/Downloads.

Si l'API est injoignable ou si le relevé du mois n'est pas encore
publié par Qonto, la société passe en ROUGE et le zip n'est pas
produit. Il n'y a volontairement aucun repli sur ~/Downloads : le
relevé vient de l'API ou ne vient pas.

Bourse Direct (ADN Group, spec 007) : les deux relevés du mois sont
téléchargés automatiquement, en TOUT PREMIER pour ADN Group (avant le
relevé Qonto). Si la session Bourse Direct a expiré, la fenêtre Chrome
s'ouvre sur la page de connexion dès le début : connecte-toi à la main,
l'application reprend d'elle-même (aucun identifiant n'est stocké ; la
session reste dans browser-profile/). Le reste du traitement se déroule
ensuite sans intervention.
Fichiers produits dans le zip :
  - Relevé_de_compte_Bourse_Direct.pdf
  - Relevé_de_titres_Bourse_Direct.pdf
Chaque PDF est contrôlé (type de relevé, n° de compte, date du mois).
Un relevé introuvable, illisible ou d'un autre mois met ADN Group en
ROUGE avec le relevé en cause ; l'autre relevé, s'il est bon, est quand
même enregistré. Le relevé du mois n'est publié qu'après la fin du mois :
trop tôt, la cause est « pas encore disponible », il suffit de relancer.
Plusieurs comptes chez Bourse Direct : renseigner "bourse-direct":
{"account": "<n° de compte>"} dans confidential.json.
Il n'y a plus aucun repli sur ~/Downloads : un pdf_*.pdf qui s'y trouve
est ignoré et laissé en place.

----------------------------------------
  Encaissements SOLIO (GuestFlow)
----------------------------------------
Pendant « Générer le mois » (jamais « Joindre les justificatifs »), SOLIO
ajoute au zip le relevé de ses encaissements, tiré de GuestFlow qui
rapproche chaque crédit Qonto d'une réservation ou d'une vente :
  - Encaissements_SOLIO_AAAA-MM.pdf : crédits du mois (qui, quoi, pièce,
    ventilation hébergement / taxe de séjour / prestations / commission,
    détail des paiements d'un lot CB), ventes du mois encaissées plus
    tard, et « À vérifier » s'il y a lieu ;
  - Encaissements_SOLIO_AAAA-MM.csv : une ligne par affectation
    (UTF-8 avec BOM, séparateur « ; », virgule décimale).
Configuration dans confidential.json (fichier ignoré par git) :
  "guestflow": {"solio": {"url": "<adresse de GuestFlow>",
                          "key": "<clé API>", "secret": "<secret de signature>"}}
Sans cette entrée, aucun appel n'est fait. Appel en lecture seule, délai
de 30 s, requête signée ; rien n'est écrit dans GuestFlow ni dans Qonto.
SOLIO passe en ORANGE (le zip est quand même produit) avec la cause exacte
quand : GuestFlow est injoignable ou trop lent, refuse la clé ou la
signature (401/403, ou heure de l'ordinateur décalée), n'a pas encore
l'export (404 : « GuestFlow pas encore à jour »), répond autre chose que
la version 1 du contrat, ou quand un crédit est non rapproché / rapproché
en partie / absent de GuestFlow (il ne l'a pas encore lu). Dans ce cas :
rapprocher dans GuestFlow, puis régénérer le mois (question « remplacer ? »).

----------------------------------------
  Relevé HTML du mois (comptable)
----------------------------------------
Pendant « Générer le mois » (jamais « Joindre les justificatifs »), les trois
sociétés ajoutent au zip Releve_<SOCIETE>_AAAA-MM.html : un seul fichier, sans
réseau, avec une ligne par opération (n° de pièce BQ-AAMM-NNN, compte proposé
du plan comptable, TVA, montant), les soldes contrôlés par rapport à Qonto, le
détail GuestFlow des crédits SOLIO et un récapitulatif TVA / comptes.
LES JUSTIFICATIFS NE SONT PLUS DANS LE ZIP : ils sont intégrés au HTML (PDF,
images, texte ; HEIC et TIFF convertis en PNG sans perte, original
téléchargeable) et « Tout télécharger » les en extrait dans un zip nommé par
n° de pièce. Optimisation sans perte seulement (jpegtran s'il est installé,
PNG), contrôlée pixel par pixel ; les PDF ne sont jamais modifiés.
Avant le zip, l'outil vérifie que chaque justificatif téléchargé depuis Qonto
est dans le HTML (nombre et SHA-256). Si le HTML ne peut pas être produit ou
si la vérification échoue, la société passe en ROUGE avec la cause et le zip
n'est ni produit ni copié (jamais de zip sans justificatifs).
Pillow est nécessaire ; pillow_heif (facultatif) ajoute l'aperçu des HEIC.
Sous la ligne SOLIO : « Encaissements : N rapprochés · M à vérifier »
(les crédits « hors activité » comptent comme rapprochés).
Le PDF est fait avec WeasyPrint ; sans lui, le CSV est produit et
l'avertissement le dit.

----------------------------------------
  Mois à générer
----------------------------------------
Menu « Mois à générer » dans Contrôles : par défaut le mois précédent.
Le mois en cours est refusé (le relevé Qonto n'est publié qu'au début
du mois suivant). En Terminal : --month AAAA_MM.

----------------------------------------
  Justificatifs Amazon (spec 001)
----------------------------------------
Avant la récupération des justificatifs, l'app cherche les transactions
Amazon sans justificatif du mois choisi, télécharge les factures sur
amazon.fr (Google Chrome, profil dédié dans browser-profile/) et joint
celle dont la « Référence de paiement » et le montant correspondent.
Un PDF peut contenir plusieurs factures (même référence de paiement) :
elles sont additionnées et le PDF n'est joint qu'une fois (spec 005).
Avoir ou facture d'un vendeur tiers sans référence de paiement : joint
seul si le n° de commande est cité, le montant exact et le document pas
déjà utilisé ; sinon décision avec « Joindre quand même ».
Facture partielle, absente ou illisible : une carte « Décision Amazon »
s'affiche et l'app attend la réponse. Les transactions d'autres mois
sont seulement signalées.
Première fois (ou session expirée) : une fenêtre Chrome s'ouvre sur la
connexion Amazon, se connecter dedans, l'app reprend seule.

----------------------------------------
  Justificatifs Bouygues Telecom et Free (spec 002)
----------------------------------------
Juste après Amazon, même principe pour les prélèvements Bouygues Telecom
et Free (Freebox) :
- Free : le n° de la référence Qonto (« Free HautDebit 1510870586 ») est
  celui de la facture ; elle est prise dans l'espace abonné et jointe si
  le montant est identique.
- Bouygues : la facture du 27 du mois précédent, de même montant, est
  prise dans « Mes factures » et jointe ; le PDF confirme la date du
  prélèvement.
Sinon, la transaction rejoint la carte de décision : une seule carte par
société pour Amazon, Bouygues et Free (« Décision justificatifs »).
Les justificatifs DÉJÀ joints du mois sont contrôlés d'après leur nom
d'origine (mauvaise facture, doublon) : signalé en orange, rien n'est
modifié sur Qonto. Un fichier renommé n'est pas vérifiable.
Le navigateur ne s'ouvre que s'il y a une facture à chercher. Session
expirée : une fenêtre Chrome s'ouvre sur la connexion Free ou Bouygues,
se connecter dedans (code SMS compris), l'app reprend seule.
Profil Chrome commun aux trois sites : browser-profile/ (l'ancien
amazon-profile/ est renommé au premier lancement, la session Amazon est
conservée).

----------------------------------------
  Justificatifs Zoomalia (spec 006)
----------------------------------------
Après Free, même carte de décision (source « Zoomalia »). Zoomalia ne
fournit pas de PDF : la facture est lue dans « Mes commandes » (même
session Chrome, connexion à la main si besoin), rapprochée du débit par le
Net à payer et la date d'échéance (45 jours au plus), puis rendue en PDF
par Chrome sans fenêtre. Fichier joint : Zoomalia_<n° de facture>.pdf.
- Une seule candidate : jointe sans rien demander, même éloignée du débit.
- Plusieurs candidates : celle à 3 jours au plus si elle est seule, sinon
  décision « Plusieurs factures possibles ».
- Un seul compte Zoomalia sert adn dev et Solio : une commande déjà jointe
  d'un côté (nom Zoomalia_FA… ou ancien Facture_n_<commande>…) n'est
  jamais proposée de l'autre. Le contrôle des pièces déjà jointes signale
  en orange une même facture jointe deux fois.

----------------------------------------
  Justificatifs manquants : joindre un fichier ou s'arrêter (spec 003)
----------------------------------------
La carte, renommée « Justificatifs manquants », reste la même pour Amazon,
Bouygues et Free. Sur chaque transaction : « Joindre la facture trouvée »
(montant différent), « Joindre un fichier » (bouton ou glisser-déposer,
PDF/JPG/PNG, 15 Mo max, plusieurs fichiers possibles, cumulables avec la
facture trouvée) et « Réessayer ». Aucun choix n'est obligatoire : sans
action, la transaction reste manquante et le pied de carte la liste.
Un fichier refusé s'affiche en rouge sur la ligne, avec la raison. Rien
n'est envoyé à Qonto avant la validation : « Retirer » défait un dépôt.
- « Continuer sans eux » : les fichiers sont joints, les transactions
  restantes sont signalées en orange, le zip est produit.
- « Arrêter ici » : les fichiers déposés sont joints, puis TOUT le
  traitement s'arrête. La société passe en rouge (« Arrêté à ta demande —
  il manque : … »), sans zip ; les sociétés suivantes sont en rouge
  « Non traitée : arrêt demandé sur … ». Relancer le mois entier ensuite :
  ce qui est déjà joint sur Qonto ne repasse pas en décision.
Si Qonto n'affiche pas encore un fichier joint au moment du zip, il est
copié tel quel dans le zip (orange : « Justificatif joint, pas encore
visible sur Qonto »). Les fichiers déposés vivent dans un dossier
temporaire supprimé en fin de traitement. Correctif : un 3e justificatif
d'une même transaction n'écrase plus le 2e dans le zip.

Spec 009 : la carte est une feuille au premier plan. La croix ou Échap la
ferme SANS répondre : le script attend toujours ; « Ouvrir la décision »
(barre de progression) ou un clic sur la société la rouvre, choix et fichiers
conservés.
Joindre après coup : une fois le traitement terminé (même après « Arrêter
ici »), une société qui a des transactions sans justificatif affiche
« clique pour joindre N justificatifs ». Un clic ouvre la feuille : sur
chaque transaction, « Joindre un fichier » seulement, puis « Joindre sur
Qonto ». Ce qui est joint quitte la liste ; en cas d'échec Qonto, la raison
s'affiche et rien n'est retiré. Après une génération complète, le zip n'est
pas refait : régénérer le mois pour y faire entrer ces fichiers. La liste
des manquants est gardée jusqu'au lancement suivant.

----------------------------------------
  Lancement manuel (équivalent, Terminal)
----------------------------------------
python3 gui_launcher.py

Installer les dépendances :
pip3 install -r ./install.txt

Ancienne version :
python3 run.py
