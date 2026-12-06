# Benchmark d’extraction ComptaFlow

Factures synthétiques. Les champs sont comparés aux valeurs attendues. Les valeurs d’une pièce rejetée comptent comme manquantes.

| Type | Pièces | Exact | Manquant | Incorrect | Rejet | Latence médiane |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| PDF natif | 1 | 7/7 (100.0%) | 0.0% | 0.0% | 0/1 | 0.00 s |
| PDF scanné | 1 | 7/7 (100.0%) | 0.0% | 0.0% | 0/1 | 0.41 s |
| PNG anglais | 1 | 7/7 (100.0%) | 0.0% | 0.0% | 0/1 | 0.39 s |
| JPEG français | 1 | 7/7 (100.0%) | 0.0% | 0.0% | 0/1 | 0.45 s |
| PNG dégradé | 2 | 14/14 (100.0%) | 0.0% | 0.0% | 0/2 | 0.40 s |
| PNG bilingue | 1 | 8/8 (100.0%) | 0.0% | 0.0% | 0/1 | 0.48 s |
| JSON | 1 | 8/8 (100.0%) | 0.0% | 0.0% | 0/1 | 0.00 s |
| Ensemble | 8 | 58/58 (100.0%) | 0.0% | 0.0% | 0/8 | 0.40 s |

Ce petit jeu synthétique sert à détecter des régressions. Les taux ne démontrent pas les objectifs sur des factures réelles.
