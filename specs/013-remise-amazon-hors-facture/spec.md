# Spec 013 — Remise Amazon absente d'une facture de vendeur

Statut : **validée le 15/12/2026** (arbitrage G1). Pas de changement d'écran : résumé dans le dialogue.
Complète la spec 012 (F-F1, F-F2) ; corrige son test « 159,72 € → décision ».

## Constat

Relevé du 15/12/2026 sur amazon.fr, commande **406-0856030-9081921**
(livraison différée choisie : « Prévoyez et Économisez », ≈ 3 % de remise
sur chaque article, financée par Amazon).

| | Montant |
| --- | --- |
| 7 factures lisibles de la commande | 633,65 € |
| 6 débits Qonto de la commande | 632,43 € |
| « Montant total TTC » du récapitulatif de commande | **632,43 €** |
| « Bon de réduction » du récapitulatif | 10,47 € |
| Remises imprimées sur les factures (« Financé par Amazon », « Remise ») | 9,25 € |
| **Remise non imprimée** | **1,22 €** |

Les factures émises par Amazon portent la remise (« Financé par Amazon
-0,72 € »). La facture de LEDTECH-SHOP (2 × MEAN WELL, 40,48 €), émise par
le vendeur lui-même, ne la porte pas. Le débit de 159,72 € paie
22,97 + 97,49 + 40,48 = 160,94 € de factures, moins 1,22 €.

Amazon ne dit nulle part quel débit a reçu la remise : ni la page de la
commande, ni le récapitulatif imprimable, ni le menu « Facture ». Le seul
chiffre fiable est le **total payé de la commande**.

## Ce qu'on propose

### F-G1 — Écart expliqué par le récapitulatif de la commande

Quand la répartition de la spec 012 (F-F1) ne trouve **aucune** répartition
complète pour une commande :

1. On lit le récapitulatif de la commande
   (`/gp/css/summary/print.html?orderID=…`) : « Montant total TTC » (P) et
   « Bon de réduction ». Une seule lecture par commande et par exécution.
2. G = somme de **toutes** les factures de la commande − P. On continue
   seulement si :
   - toutes les factures de la commande ont un total lisible ;
   - 0 < G ≤ « Bon de réduction » ;
   - la somme de **tous** les débits Qonto connus de la commande (déjà
     justifiés ou d'une autre période compris) est exactement P — aucun
     débit ne manque.
3. On cherche les répartitions où **un seul** débit reçoit des factures dont
   la somme vaut son montant + G, et chaque autre débit son montant exact
   (toutes les factures sont alors attribuées). Départage par la référence
   de paiement comme en F-F1.
4. **Une seule** répartition → les factures sont jointes sans question,
   **plus le récapitulatif de la commande en PDF** (G1). Récapitulatif joint :
   l'écart est justifié dans Qonto, il n'est noté que dans le log
   (« remise Amazon de 1,22 € absente des factures, récapitulatif joint »),
   sans avertissement (G2). Récapitulatif non joint : avertissement au
   rapport (« …, récapitulatif non joint »). Plusieurs, ou aucune → décision comme aujourd'hui (F-F2),
   la cause citant la remise lue sur le récapitulatif.

Récapitulatif illisible (page changée) → décision comme aujourd'hui, jamais
une jointure au jugé. Amazon redemande la connexion pour cette page quand la
dernière date de plus d'une heure (redirection `/ap/signin?…max_auth_age=3600`) :
traité comme pour les factures (connexion demandée, puis nouvel essai).

### F-G2 — Le récapitulatif joint (G1)

- Lu dans la page **affichée** (texte rendu), vérifiée : URL sur
  `/gp/css/summary/print.html`, n° de commande et « Montant total TTC »
  présents ; sinon illisible.
- PDF produit par Chrome depuis cette page (`page.pdf`, ou
  `Page.printToPDF` quand la session a une fenêtre), nommé
  `Amazon_<commande>_recapitulatif.pdf`, joint au débit qui absorbe l'écart.
- PDF impossible à produire → les factures sont jointes quand même (l'écart
  est déjà prouvé par la page lue) et le rapport le signale.

## Ce qu'on ne fait pas

- Pas de tolérance au montant (« écart de moins de X € ») : l'écart doit
  être exactement celui que montre Amazon pour la commande.
- Pas d'écart réparti sur plusieurs débits : un seul débit l'absorbe.
- Pas de lecture du récapitulatif quand la répartition exacte réussit (cas
  courant : aucune requête de plus).
- Remboursements : inchangés.

## Risques

- Une commande avec une facture manquante **et** une remise : le total des
  factures est faux, G aussi → aucune répartition, décision (sûr).
- Deux débits de même montant dont l'un peut absorber G → plusieurs
  répartitions, décision (jamais au hasard).

## Tests

- 406-0856030-9081921 (textes réels anonymisés + récapitulatif anonymisé,
  `tests/fixtures/amazon_406-0856030-9081921_recapitulatif.txt`) : les 6
  débits joints, 159,72 € ← factures 4 et 5 (22,97 + 97,49 + 40,48) + le
  récapitulatif.
- PDF du récapitulatif impossible → factures jointes, rapport le signale.
- Récapitulatif dont le total ne vaut pas la somme des débits → décision.
- G > Bon de réduction → décision.
- Deux débits capables d'absorber G → décision, rien de joint pour eux.
- Récapitulatif illisible → décision, erreur signalée.
- Répartition exacte → récapitulatif jamais lu.
- Non-régression : spec 012 entière.

## Arbitrages

- **G1** — Trace de l'écart dans Qonto (15/12/2026) : **joindre le
  récapitulatif de commande Amazon en PDF** avec les factures.
- **G2** — Signalement de l'écart (15/12/2026) : **avertissement seulement
  quand le récapitulatif n'a pas pu être joint** ; joint, l'écart est justifié
  et une alerte orange sur la société n'apporterait rien.
