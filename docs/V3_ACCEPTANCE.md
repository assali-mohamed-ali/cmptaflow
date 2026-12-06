# Recette produit V3

La démo Windows tourne sur http://127.0.0.1:8876. La branche de la PR 30 part de `9f1e2eefac098867a73e605c78853dfb7f891310` et cible la branche de la PR 29.

## Intégrité documentaire

La capture V2 montre DEMO-DOC-001 à gauche et DEMO-DOC-002 à droite. La feuille de vente synthétique contient réellement DEMO-DOC-002. Le code V2 révoquait l’URL précédente sans retirer le src de l’image. La requête des champs pouvait terminer après une autre sélection et les commandes étaient activées avant le décodage. Le scénario V2 attendait la visibilité de l’élément. Ces défauts expliquent comment cette composition était possible. La capture seule ne permet pas de reconstituer l’ordre exact des événements du navigateur.

La sélection annule les requêtes, retire l’image et son repère et ferme les commandes. Le serveur vérifie l’accès au dossier, le document, l’empreinte de l’original et l’empreinte de la révision. Le navigateur attend le décodage avant de permettre une décision. La validation conserve son contrôle de version, de révision et d’empreinte.

Chromium compare le SHA-256 des pixels RGBA effectivement dessinés avec celui du rendu attendu du JPEG synthétique. Il vérifie aussi la référence extraite. La recette couvre le changement sur la page 1, le délai réseau, l’aperçu indisponible, les commandes bloquées et les coordonnées du repère aux trois zooms.

## OCR

Le texte du moteur combiné contenait notamment « Vertes » et des mélanges de chiffres latins et arabes. Les libellés des trois totaux avaient été reconnus. Le défaut se situait dans la lecture optique des montants. La reconnaissance arabe seule en modes 6 et 11 et un essai sur une zone agrandie avec alphabet restreint n’ont pas fourni les trois valeurs correctes.

La passe complémentaire examine au plus trois zones monétaires. Elle compare la forme des glyphes et du mot numérique complet à des polices locales. Elle garde les coordonnées, le texte OCR initial et le statut à vérifier. Les polices disponibles influencent le résultat. Aucun calcul de TVA ne sert à reconstruire un montant. PaddleOCR, Paddle et les dépendances de modèle visuel étaient absents du runtime de démo. Leurs performances restent à mesurer.

| Mesure | Résultat |
|---|---|
| Petit jeu historique | 58/58 exacts sur huit pièces, 55/58 en V2 |
| Pièce bilingue historique | 8/8, contre 5/8 en V2 |
| Évaluation élargie | 668/800 exacts sur 100 pièces, aucun rejet |
| HT, TVA, TTC | 68/100, 74/100, 74/100 |
| Sous-ensemble avec totaux arabes | 2 HT, 8 TVA et 8 TTC exacts sur 34 pièces |
| Référence, date, identifiant fiscal, fournisseur | 99, 99, 93 et 96 exacts sur 100 |
| Lignes intégralement exactes | 65/100 |
| Latence OCR élargie | médiane 0,39 s, P95 1,03 s |

Les vingt pièces de développement ont une graine distincte. Les gabarits de génération sont apparentés. Le jeu élargi comprend plusieurs taux, deux lignes, des PDF rasterisés, des rotations et des images réduites. Les prises de vue réelles sur téléphone, les écritures manuscrites et les systèmes de mise en page de nombreux fournisseurs restent à évaluer. Les colonnes manquantes et incorrectes ainsi que les rejets figurent dans [la mesure élargie](OCR_HELDOUT.md) et [le jeu de développement](OCR_DEVELOPMENT.md).

## Comparaison des écrans Chromium

Les captures avant correspondent au commit V2 cité plus haut. Les captures après sont dans [screenshots](screenshots/). Le dossier de livraison contient les paires aux dimensions originales.

| Écran | Problème V2 | Changement V3 et vérification |
|---|---|---|
| Tableau de bord | Les décisions indiquaient principalement un statut et le journal se présentait comme une liste. | Action attendue par dossier et événements horodatés. Capture 02 sur des dossiers issus du parcours. |
| Dossiers | Une société et une période pouvaient apparaître plusieurs fois. | L’instruction distingue les missions et participe à la recherche. Capture 03, recherche, tri et ouverture. |
| Assistant | Les questions de suivi et leur historique manquaient. | Saisie visible, historique chiffré, routage Ollama en lecture seule, pièces du dossier et action de vérification. Capture 05 et question soumise au clavier. |
| Vérification | L’expert pouvait voir deux factures différentes sur le même écran. | Contrôle des pixels, du dossier et de la révision, largeur réglable, navigation des champs, comparaison des valeurs et confirmation. Capture 08 et scénario avec deux factures. |
| Fraude | Les explications réutilisaient les valeurs techniques du moteur. | Écart déclaré/calculé, motifs de doublon, comparaison des références et décision ciblée. Captures 09 et 10, exclusion du doublon et de l’écart de TVA. |
| Confidentialité | La présentation précisait peu le devenir des correspondances et la destination. | Champs conservés localement, restauration autorisée et choix de destination distingués. Capture 11 et autorisation dans le parcours. |
| Rapport | Les montants pouvaient se couper et les commandes étaient éloignées des chiffres. | Montants sur une ligne et décision liée à l’empreinte du classeur. Capture 14 et contrôle des montants du fichier téléchargé. |
| Classeur | La lecture s’arrêtait à vingt lignes. | Pages de 20, 50 ou 100 lignes sur le fichier authentifié, recherche dans toute la feuille et contrôle de l’accès. Capture 15, navigation clavier et test de la 49e ligne. |
| Mobile | Les filtres occupaient la hauteur de l’écran. | Recherche visible et filtres secondaires dépliables. Capture 18 au format 390 × 844. |

## Contrôle comptable

Le classeur comprend sept feuilles. Achats HT/TVA/TTC de 100,000 / 19,000 / 119,000 TND, ventes de 200,000 / 38,000 / 238,000 TND. Les deux écritures exclues restent hors des totaux. Le débit et le crédit valent chacun 357,000 TND, le résultat sur factures 100,000 TND et la TVA nette 19,000 TND. Le bilan complet exige les soldes d’ouverture et les livres auxiliaires.

## Évaluation par domaine

| Domaine | Preuve | Limite de la mesure |
|---|---|---|
| Identité visuelle | Captures Chromium, palette forêt et or, hiérarchie des titres et des montants | Appréciation visuelle, sans étude comparative utilisateur |
| Navigation | Navigation réelle dans les vingt vues et six dimensions | Recette complète sur ordinateur |
| Tableau de bord | Valeurs et décisions de dossiers synthétiques réels | Échantillon réduit |
| Interaction agent | Ollama local, question de suivi, vérification seule, fraude seule et rapport complet | Familles de questions bornées ; une nouvelle mission après approbation utilise un nouveau dossier |
| Intégrité documentaire | Comparaison des pixels, révisions et changements de pièce | Scénarios synthétiques |
| Expérience OCR | Mesures brutes sur 100 pièces, correction et approbation séparées | Objectifs monétaires non atteints |
| Explications fraude | Sept règles conservées, comparaison pour les doublons, montants et RIB | Les captures de démonstration couvrent un sous-ensemble des règles |
| Confidentialité | Projection protégée, correspondances locales chiffrées et approbation de l’envoi | Le service Groq renvoie HTTP 403, code de diagnostic 1010 |
| Rapports | Sept feuilles et oracle de contrôle vérifié | États sur factures, bilan provisoire |
| Responsive | Six dimensions sur les écrans de la recette | Les interactions n’ont pas toutes été répétées sur un téléphone physique |
| Accessibilité | Axe A/AA, contrôles par clavier et sélection d’onglets | Parcours lecteur d’écran et audit humain complets restant à faire |
| Intégration | Tests Python, navigateur, téléchargement et Ollama réel | Pas de succès d’inférence distante |
| Sécurité | Isolement du second expert, conversation chiffrée, contrôle des empreintes, essais de reprise | Couverture fonctionnelle, sans audit de sécurité indépendant |
| Performance | Temps du scénario navigateur et distribution des latences OCR | Matériel de démo ; le scénario V3 effectue davantage de vérifications |
| Démonstration | Serveur local, application réelle, classeur et captures reproductibles | Fiabilité OCR bilingue insuffisante pour une exploitation comptable sans vérification |
