# Spec 008 — Ne signaler que les transactions du mois demandé

Statut : **tranchée le 09/12/2026** (H1 : « rien du tout »). Pas de nouvel
écran, l'interface montre simplement moins de choses, donc le résumé a été
fait dans le dialogue et il n'y a pas de `resume.html`. Cette spec **annule
l'arbitrage A1** de la spec 001, que les specs 002 (Bouygues, Free) et 006
(Zoomalia) avaient repris.

## Constat

- Le traitement principal (`Qonto.receiveTransactionAttachment`) ne regarde
  déjà que les transactions du mois demandé.
- Les étapes Amazon, Bouygues, Free et Zoomalia (`Qonto.addSourceAttachments`)
  chargent 12 mois d'historique. Les transactions de leur source qui n'ont pas
  de justificatif et qui tombent **hors du mois demandé** donnent un
  avertissement « N transaction(s) <source> sans justificatif hors période ».
  Cet avertissement fait passer la société en orange et ajoute
  « · N hors période » à la carte de la source (`sources.Step.finish`).
- Pour Adrien, ce sont des manques qui ne relèvent pas du mois qu'il génère :
  du bruit.

## Proposition

- **H1** — Les transactions sans justificatif hors du mois demandé sont
  **totalement ignorées** : pas d'avertissement, pas d'orange, pas de mention
  dans la carte ni dans le récapitulatif, pas de ligne dans le journal.
- Bouygues, Free et Zoomalia : une source qui n'a **que** des transactions
  hors période n'a plus d'activité et n'affiche plus de carte
  (`has_activity`). Amazon garde sa ligne systématique (spec 001, F5).
- Un contrôle de justificatif impossible compte comme une activité : la carte
  de la source s'affiche avec « N contrôle(s) impossible(s) », pour que la
  société ne passe pas en orange sans carte.
- Chaque mois est traité quand on le génère.

## Ce qu'on ne fait pas

- On **garde le chargement sur 12 mois**. Il sert d'anti-doublon : une facture
  Bouygues déjà jointe ne doit jamais être reproposée (`used_dates`), et les
  pièces Zoomalia déjà jointes, toutes périodes confondues, servent au
  contrôle (`attached`). Réduire ce chargement au mois demandé risquerait de
  joindre deux fois la même facture.
- On ne touche ni au relevé Qonto, ni au traitement principal, ni aux
  contrôles des justificatifs déjà joints dans la période.

## Risque

Un justificatif oublié sur un mois déjà clôturé ne sera plus jamais signalé,
puisqu'on ne régénère pas un mois clos. Adrien a accepté ce risque.

## Tests

- `split_by_period` continue de séparer le mois demandé du reste. C'est un
  outil interne, il n'est pas modifié.
- Pour Amazon, Bouygues, Free et Zoomalia : une transaction sans justificatif
  d'un autre mois ne produit ni avertissement ni mention « hors période ». Les
  assertions « hors période » des tests 001, 002 et 006 sont inversées.
- Bouygues, Free et Zoomalia : une source qui n'a que des transactions hors
  période n'envoie pas de carte de synthèse.
- Un contrôle impossible affiche la carte avec la mention correspondante.
