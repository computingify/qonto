# Spec 003 — Justificatifs manquants : continuer, s'arrêter, ou joindre soi-même

Statut : **arbitrages C1→C4 tranchés le 07/12/2026** (propositions retenues : tout arrêter, choix facultatif, sources scrapées seulement, cumul possible). Résumé de décision : `resume.html`, à côté.
Prolonge les specs 001 (Amazon) et 002 (Bouygues, Free) : même carte de
décision, mêmes sources, même mois choisi.

## Constat

Quand une facture Amazon, Bouygues ou Free n'est pas trouvée par le scraping,
la carte « Décision justificatifs » ne propose que trois choix par
transaction : *Joindre la facture trouvée* (montant différent), *Laisser sans
justificatif*, *Réessayer*. Il manque deux choses :

1. **Joindre la facture soi-même.** Une facture que l'application ne trouve pas
   (facture demandée au vendeur Amazon, PDF reçu par mail, facture Bouygues de
   plus de 10 mois) doit aujourd'hui être ajoutée à la main sur Qonto, puis le
   mois relancé pour qu'elle entre dans le zip.
2. **Décider de s'arrêter.** La carte oblige à valider pour continuer : le zip
   part alors chez le comptable avec des trous. Il n'y a aucun moyen de dire
   « il manque la facture Bouygues du 09/11, j'arrête et je relance quand je
   l'aurai ».

Le zip, lui, est déjà prêt à recevoir un ajout : `receiveTransactionAttachment`
relit les transactions **après** l'étape des sources et télécharge tous les
justificatifs présents sur Qonto. Ce qui est joint pendant la décision entre
donc dans le zip, sous le nom habituel (`AAAA_MM_JJ_<id>_<libellé>.pdf`).

## Ce qu'on propose

### F1 — La carte devient « Justificatifs manquants »

Même carte, même place, une par société, toutes sources confondues. Chaque
transaction affiche, comme aujourd'hui : source, montant, date, référence,
cause en clair, lien vers l'espace client. Ses actions :

| Cas | Actions |
| --- | --- |
| Facture trouvée, montant différent | Joindre la facture trouvée · **Joindre un fichier** · Réessayer |
| Aucune facture, forme inconnue | **Joindre un fichier** · Réessayer |

Une transaction sur laquelle on ne fait rien **reste manquante** (C2).
*Laisser sans justificatif* disparaît : c'est l'état par défaut, assumé au
moment de continuer.

### F2 — Joindre un fichier

- Bouton « Joindre un fichier » ou dépôt du fichier sur la ligne de la
  transaction (glisser-déposer).
- Formats acceptés : **PDF, JPG, PNG** ; taille max **15 Mo** (limite de
  l'API Qonto, à confirmer à l'implémentation). Fichier refusé → message en
  rouge sur la ligne, la transaction reste manquante :
  « `releve.docx` refusé : PDF, JPG ou PNG seulement. »,
  « `scan.pdf` refusé : 22 Mo, 15 Mo maximum. », « `vide.pdf` est vide. »
- Plusieurs fichiers par transaction (commande Amazon en deux factures) ; la
  facture trouvée et un fichier peuvent se cumuler (C4).
- Chaque fichier déposé s'affiche avec son nom, sa taille et « Retirer ».
  **Rien n'est envoyé à Qonto avant « Continuer » ou « Arrêter ici »** :
  on peut se raviser.
- À la validation, chaque fichier est joint à la transaction par
  `POST /transactions/{id}/attachments` (nom d'origine du fichier), exactement
  comme les factures trouvées par le scraping.

### F3 — Continuer ou s'arrêter

Le pied de la carte récapitule en permanence ce qui manquera :

- **Il reste des manquantes** : « Il manquera 2 justificatifs :
  Bouygues 17,99 € du 09/11 · Amazon 42,50 € du 12/11 » et deux boutons :
  - **Continuer sans eux** → les fichiers déposés sont joints, les
    transactions restantes sont signalées en orange (comme aujourd'hui avec
    *Laisser*), le zip est produit.
  - **Arrêter ici** → les fichiers déposés sont joints (ce sont de bonnes
    factures), puis le traitement s'arrête (C1 : tout le traitement s'arrête, les sociétés suivantes ne sont pas traitées). La société passe en
    rouge : « Arrêté à ta demande — il manque : Bouygues 17,99 € du 09/11,
    Amazon 42,50 € du 12/11 ». Aucun zip pour cette société.
- **Plus rien ne manque** : « Tout est justifié. » et un seul bouton
  **Joindre et continuer**.
- Une transaction marquée *Réessayer* : « Continuer » relance la recherche,
  la carte revient avec ce qui manque encore (comportement actuel).

### F4 — Le fichier dans le zip

Après la validation, `receiveTransactionAttachment` relit Qonto : le fichier
joint y est et entre dans le zip sans rien de plus. **Garde-fou** : si Qonto
ne renvoie pas encore le justificatif (traitement différé côté Qonto), le
fichier déposé est copié tel quel dans le dossier du zip, sous le nom
habituel, et la société passe en orange (« justificatif joint, pas encore
visible sur Qonto »).

**Correctif nécessaire** : dans `receiveTransactionAttachment`,
`attachmentNbr =+ 1` remet le compteur à 1 au lieu de l'incrémenter. Dès le
3ᵉ justificatif d'une même transaction, le fichier écrase le 2ᵉ dans le zip.
Avec plusieurs fichiers par transaction (F2), le cas devient courant : on
corrige en `+= 1`.

### F5 — Échanges interface ↔ script

- Le fichier est envoyé par l'interface au serveur local
  (`POST /api/decision/file`, multipart) dès le dépôt, contrôlé (type réel lu
  dans les premiers octets, taille), et rangé dans un dossier temporaire de la
  session (`tmp/uploads/<id de décision>/`). Le serveur répond par un
  identifiant ; « Retirer » le supprime.
- La réponse `@@ANSWER|` passe de `{"<id>": "<choix>"}` à
  `{"action": "continue" | "stop", "items": {"<id>": {"choice": …, "files": [<identifiants>]}}}`.
  Le script n'accepte que des fichiers de ce dossier.
- Le dossier temporaire est supprimé en fin de traitement, arrêt compris.
- Mode Terminal (sans interface) : inchangé, une entrée fermée vaut
  « Continuer sans eux ».

## Ce qu'on ne fait pas

- **Pas les sources par mail** (Google Workspace, CDVI) ni les autres
  transactions sans justificatif du mois : elles restent signalées en orange
  dans « Problèmes détectés » (voir C3).
- Pas les transactions **hors période** : signalées seulement, comme en 001.
- Aucune suppression ni remplacement d'un justificatif déjà sur Qonto.
- Pas de renommage du fichier déposé : il garde son nom d'origine sur Qonto ;
  le zip le renomme comme les autres.
- Pas de lecture du fichier déposé (montant, date) : c'est le choix de
  l'utilisateur, on le joint tel quel.

## Risques

- **Mauvais fichier joint** (erreur de ligne). Mitigation : nom, taille et
  « Retirer » visibles avant validation ; rien n'est envoyé avant. Une fois
  sur Qonto, la correction se fait à la main (pas de suppression, voir
  ci-dessus).
- **Fichiers joints puis arrêt** : ils restent sur Qonto. C'est voulu ; au
  relancement, ces transactions sont déjà justifiées et ne repassent pas en
  décision.
- **Relancer après un arrêt** (C1 = tout arrêter) : les sociétés suivantes
  n'ont pas été traitées, rien à nettoyer. Si C1 = cette société seulement,
  relancer le mois signale en orange les zips déjà copiés des autres sociétés.
- **Protocole de réponse modifié** : les tests 001 et 002 qui fabriquent des
  réponses doivent être adaptés ; le comportement qu'ils vérifient, non.

## Arbitrages

- **C1** — Portée de « Arrêter ici » : **tout le traitement** (proposé : les
  sociétés suivantes ne sont pas traitées, on relance le mois entier) ou
  **cette société seulement** (les suivantes continuent).
- **C2** — Choix par transaction : **facultatif** (proposé : sans action =
  manquante, le pied de carte la liste) ou **obligatoire** comme aujourd'hui
  (« Laisser sans justificatif » reste un bouton).
- **C3** — Périmètre : **sources scrapées seulement** (proposé : Amazon,
  Bouygues, Free), ou **toutes les transactions du mois sans justificatif**
  (la carte s'ouvre aussi pour Google Workspace, CDVI et le reste).
- **C4** — Facture partielle : **cumul possible** (proposé : facture trouvée +
  fichier complémentaire) ou **l'un ou l'autre**.

## Tests (chaque élément de spec testé)

- F1 : items sans *Laisser* ; partielle → trois actions ; aucune facture →
  deux actions.
- F2 : PDF/JPG/PNG acceptés ; `.docx`, > 15 Mo, fichier vide, extension
  `.pdf` sur un contenu non PDF → refusés avec le message ; plusieurs fichiers
  joints ; « Retirer » supprime le fichier du dossier temporaire.
- F3 : « Continuer sans eux » → zip produit, manquantes en orange ; « Arrêter
  ici » → fichiers joints, société rouge avec la liste, pas de zip, sociétés
  suivantes selon C1 ; tout justifié → un seul bouton ; *Réessayer* → carte
  reproposée.
- F4 : fichier joint présent dans le zip ; Qonto en retard → copie locale et
  orange ; 3 justificatifs sur une transaction → 3 fichiers distincts dans le
  zip.
- F5 : fichier hors du dossier temporaire refusé par le script ; dossier
  supprimé en fin de traitement et à l'arrêt ; entrée fermée = continuer.
- Non-régression : tests 001 et 002 verts (réponses adaptées au nouveau
  format).
