# Espace comptable ComptaFlow

## Parcours de démonstration

1. Démarrer Ollama et ComptaFlow, puis se connecter avec le jeton expert local.
2. Depuis le tableau de bord, ouvrir un dossier récent ou sélectionner **Nouveau dossier**. Choisir la société et le mois des factures, ajouter éventuellement des pièces, puis choisir ou modifier l’instruction.
3. Importer un lot d’achats ou de ventes. Ouvrir une facture à vérifier et sélectionner un champ pour afficher sa preuve. Enregistrer une correction avant de confirmer la nouvelle révision.
4. Consulter les signalements et leurs comparaisons. L’expert motive chaque décision. Si un écart bloque la comptabilisation, corriger la facture ou l’exclure.
5. Examiner les données protégées, la requête exacte et la destination, choisir les identifiants à réafficher dans Excel, puis approuver la requête. Groq demande un envoi explicite.
6. Vérifier le résultat et les sept feuilles du classeur, approuver le classeur et valider sa mise à disposition. Télécharger Excel depuis le rapport.

Le scénario de démonstration utilise exclusivement des pièces synthétiques et des clics d’expert automatisés. Il vérifie le doublon, l’écart de TVA, le changement de RIB, un champ OCR incertain et l’isolation entre experts.

## Écrans et API

| Espace | Données et actions |
| --- | --- |
| Connexion, tableau de bord et dossiers | Session expert, sociétés et dossiers avec compteurs d’activité. Recherche, filtres, tri, création et ouverture. |
| Assistant et documents | Instruction, plan LangGraph, journal des outils, import par lot et état de vérification. Une instruction peut être précisée pendant la collecte ou la vérification. |
| Vérification | Source PDF ou image au besoin, page et zoom, liens entre valeurs et preuve, correction motivée et approbation de la révision. |
| Anomalies | Historique de la société, filtre par règle et décision, comparaisons authentifiées et RIB partiellement masqués. |
| Confidentialité et analyse | Projection pseudonymisée, destination, empreinte de la requête exacte, restauration autorisée, validation indépendante et état de reprise. |
| Rapport et classeur | Indicateurs calculés à partir du classeur généré, sept onglets, aperçu des 20 premières lignes par feuille, approbation, mise à disposition et téléchargement. |
| Audit et paramètres | Événements du dossier, acteur et chronologie. Profil expert, état local des services et préférence d’affichage. |

Les ajouts d’API sont `GET /api/profile`, `POST /api/cases/{id}/instruction`, et
`GET /api/cases/{id}/fraud/comparison?finding=…`. Les dossiers retournent des
compteurs et horodatages autorisés. Le nom, le format et la taille des pièces sont
liés à leur dossier et chiffrés. Les anciennes pièces peuvent ne pas avoir ces métadonnées.
Le serveur conserve la validation des versions, la confidentialité et les autorisations de toutes les approbations.

## Système visuel et architecture frontend

L’application utilise des modules JavaScript natifs, une feuille de style locale et le serveur Python. Node.js sert au test de navigateur.
`workspace.js` gère la navigation, le dossier actif et les actions. `workspace-ui.js` contient les composants de présentation communs.
La couleur vert forêt structure la navigation, l’or indique la prochaine décision, les états ont aussi des libellés textuels.
Les tables comptables utilisent des chiffres tabulaires. Au clavier, les onglets du classeur répondent aux flèches, à Début et à Fin.
Les listes de dossiers, de pièces et d’audit affichent 25 lignes à la fois. Les tableaux larges défilent horizontalement et la vérification passe d’une comparaison côte à côte à des panneaux empilés sur petit écran.

## Reproduire les vérifications

Depuis la racine, lancer `python -m unittest discover -s tests -v`.
Activer `COMPTAFLOW_REQUIRE_LIVE_OCR=1` pour exiger Tesseract et Poppler.

Avec Node.js 20 ou plus récent et Chromium, installer `playwright-core@1.65.2`
et `axe-core@4.10.3` pour les tests, puis placer ces modules dans `NODE_PATH`.
Exécuter la répétition avec Ollama local démarré.

```text
python -m scripts.run_browser_acceptance --browser CHEMIN_CHROMIUM --output data/browser-acceptance --screenshots docs/screenshots --accessibility
python -m scripts.benchmark_invoice_ocr --font CHEMIN_POLICE_ARABE --output docs/OCR_BENCHMARK.md
```

## Résultats de la recette

- Windows et Ubuntu 24.04 ont exécuté 81 tests avec Poppler et Tesseract réels.
- La répétition Chromium Windows avec Ollama a terminé les missions rapport, vérification et fraude. Elle a aussi testé les huit variantes à l’import, l’isolement du second expert et l’export après approbation. Le classeur a réparti 357 TND en débits et crédits, avec 100 TND de résultat sur factures et 19 TND de TVA nette.
- Les six dimensions demandées ont été contrôlées dans Chromium pour le débordement de la page. Les captures de la démo couvrent les écrans principaux en 1440 × 900 et la liste mobile en 390 × 844.
- Axe a contrôlé les règles WCAG A/AA disponibles pour la connexion, le tableau de bord, la création, la vérification OCR, l’autorisation, le classeur et la liste mobile. Le scénario utilise également le clavier pour changer de feuille.
- Sur la machine de démonstration, le parcours instrumenté de connexion a pris 0,4 s et la première génération de rapport 32,4 s, y compris les imports, l’inférence, les actions automatisées et les captures.
- Sur huit documents synthétiques, 55 champs sur 58 ont été extraits exactement. Les trois écarts concernent les montants du PNG bilingue. Aucun document n’a été rejeté et la latence médiane était de 0,35 s.

## Démarrer la démo

Sur Windows, exécuter `.\scripts\local.ps1 start -Port 8876` depuis le dépôt après la configuration décrite dans le README.
Sur Ubuntu, exécuter `bash scripts/start-local.sh`. Le port Linux par défaut est 8765.

## Critères et limites

| Critère | Preuve | Limite |
| --- | --- | --- |
| Présentation, navigation et ergonomie | Captures des vues principales et navigation contextualisée dans Chromium | Les captures utilisent un espace de démonstration. |
| Assistant et pièces | Requête réelle, extraction locale, plan et reprise jusqu’au rapport | Les échanges montrent les événements du dossier, sans flux de jetons. |
| OCR et preuve | Rectangle relié au champ, correction motivée et benchmark | Les trois montants du PNG bilingue restent en échec. |
| Anomalies et confidentialité | Doublon, RIB, écart de TVA, projection et requête exactes approuvées | Groq a répondu HTTP 403 lors de la vérification précédente. |
| Rapport, accessibilité et sécurité | Feuilles exactes, navigation clavier, axe sur les écrans principaux, contrôle inter-expert | Les vérifications automatisées ne constituent pas un audit WCAG exhaustif ni une revue comptable. |
| Performances et fiabilité | Mesures du test de navigateur et de l’OCR, tests Windows et Ubuntu | Les mesures dépendent des fixtures et de la machine. |
