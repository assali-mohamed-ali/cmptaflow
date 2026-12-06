# Benchmark d’extraction ComptaFlow

Factures synthétiques. Les champs sont comparés aux valeurs attendues. Les valeurs d’une pièce rejetée comptent comme manquantes.

| Type | Pièces | Exact | Manquant | Incorrect | Rejet | Latence médiane |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| PDF natif | 1 | 7/7 (100.0%) | 0.0% | 0.0% | 0/1 | 0.00 s |
| PDF scanné | 1 | 7/7 (100.0%) | 0.0% | 0.0% | 0/1 | 0.36 s |
| PNG anglais | 1 | 7/7 (100.0%) | 0.0% | 0.0% | 0/1 | 0.35 s |
| JPEG français | 1 | 7/7 (100.0%) | 0.0% | 0.0% | 0/1 | 0.41 s |
| PNG dégradé | 2 | 14/14 (100.0%) | 0.0% | 0.0% | 0/2 | 0.35 s |
| PNG bilingue | 1 | 5/8 (62.5%) | 12.5% | 25.0% | 0/1 | 0.39 s |
| JSON | 1 | 8/8 (100.0%) | 0.0% | 0.0% | 0/1 | 0.00 s |
| Ensemble | 8 | 55/58 (94.8%) | 1.7% | 3.4% | 0/8 | 0.35 s |

## Écarts observés

- arabe et français · net, vat, gross

Ce petit jeu synthétique sert à détecter des régressions. Les taux ne démontrent pas les objectifs sur des factures réelles.
