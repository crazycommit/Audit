# Documentation Complète A à Z — AuditLedger / IMSI-07

Documentation technique et fonctionnelle exhaustive du projet de détection d'anomalies comptables et de fraudes ERP (**IMSI-07** côté moteur ML/API, présenté aux contrôleurs financiers sous l'interface **AuditLedger**).

---

## Table des matières

1. [Vue d'ensemble & Architecture globale](#1-vue-densemble--architecture-globale)
2. [Arborescence complète des fichiers](#2-arborescence-complète-des-fichiers)
3. [Pipeline de préparation des données (`.xes` → `.csv`)](#3-pipeline-de-préparation-des-données-xes--csv)
4. [Ingénierie ML & Garanties Zéro Data Leakage](#4-ingénierie-ml--garanties-zéro-data-leakage)
5. [Moteur de détection hybride (`backend/engine/`)](#5-moteur-de-détection-hybride-backendengine)
   - [5.1 Extraction de variables (`features.py`)](#51-extraction-de-variables-featurespy)
   - [5.2 Règles métier déterministes (`rules.py`)](#52-règles-métier-déterministes-rulespy)
   - [5.3 Modèle non supervisé, calibration & fusion (`model.py`)](#53-modèle-non-supervisé-calibration--fusion-modelpy)
   - [5.4 Entraînement, sélection Validation & stabilité (`train_and_evaluate.py`)](#54-entraînement-sélection-validation--stabilité-train_and_evaluatepy)
   - [5.5 Benchmark isolé sur Test & analyse des faux positifs (`benchmark_test.py`)](#55-benchmark-isolé-sur-test--analyse-des-faux-positifs-benchmark_testpy)
6. [Résultats d'évaluation complets](#6-résultats-dévaluation-complets)
7. [API Backend FastAPI (`backend/main.py`)](#7-api-backend-fastapi-backendmainpy)
8. [Frontend AuditLedger (`frontend/`)](#8-frontend-auditledger-frontend)
9. [Gestion des fichiers CSV externes (« Unseen ») & Cold-Start](#9-gestion-des-fichiers-csv-externes--unseen---cold-start)
10. [Tests automatisés (`pytest`) & Vérifications](#10-tests-automatisés-pytest--vérifications)
11. [Guide de lancement et commandes utiles](#11-guide-de-lancement-et-commandes-utiles)

---

## 1. Vue d'ensemble & Architecture globale

Le projet résout un problème d'audit comptable ERP sur des journaux réels non labellisés (**BPI Challenge 2019**, fichier XML `.xes` de 728,6 Mo) ainsi que sur n'importe quel grand livre CSV externe :

1. **Ingestion streaming** : conversion du journal XML `.xes` en jeu CSV propre trié chronologiquement (`bpi_clean.csv`), avec filtrage des opérations comptables cibles et écartement des dates corrompues antérieures à 2017.
2. **Détection hybride (ML + Règles métier)** :
   - **Apprentissage non supervisé** : `IsolationForest` (200 arbres, `max_samples=1024`, `contamination=0.05`) sur 20 variables comptables sans fuite de données.
   - **Règles métier déterministes** : 4 contrôles auditables (doublons sous 48h pondérés par matérialité, horaires inhabituels par profil utilisateur, fractionnement sous seuils d'approbation, nouveau fournisseur à montant élevé).
   - **Fusion calibrée [0–100]** : combinaison `0,55 × Score_ML + 0,45 × Score_Règles`, avec plafonnement de matérialité sous `500 €` et balisage informatif de période de clôture (`20–31 déc.`) sans liste blanche.
3. **API FastAPI** : inférence en lecture seule (zéro ré-entraînement à la volée), support multi-séparateurs et mapping dynamique de colonnes, protection cold-start sur périmètre externe (`< 5 %` de fournisseurs connus), workflow de qualification d'audit et export CSV.
4. **Interface Web React (`AuditLedger`)** : design minimaliste style suisse / Linear à 100 % en vocabulaire comptable (aucun jargon ML exposé à l'auditeur), comprenant le contrôle des écritures (KPI, filtres, tableau paginé, drawer latéral de justification/qualification), la synthèse session + circuit de contrôle à 4 étapes, la modale d'import avec mapping de colonnes et la modale des paramètres de contrôle.

```text
BPI_Challenge_2019.xes (728,6 Mo)
        │
        ▼ [prepare_bpi.py — streaming iterparse + filtre ≥ 2017 + montant > 0]
bpi_clean.csv (642 892 lignes)
        ├── 70% Train (450 024) ──► fit() Extractor + Rules + IsolationForest + Quantiles
        ├── 15% Val   ( 96 434) ──► Tuning hyperparamètres + comparaison LOF + stabilité KS/PSI
        └── 15% Test  ( 96 434) ──► bpi_demo_upload.csv (3 000) / bpi_unseen_5k.csv (5 000)
                                    + benchmark_test.py (copie isolée avec 1 500 anomalies injectées)
                                            │
                                            ▼
                        hybrid_pipeline.joblib + evaluation_report.json
                                            │
                                            ▼
                   FastAPI (main.py :8000) ◄──► React Vite UI (AuditLedger :5173)
```

---

## 2. Arborescence complète des fichiers

```text
imsi07-audit/
├── README.md
├── DOCUMENTATION_PROJET.md
├── backend/
│   ├── main.py                              # Serveur FastAPI, endpoints REST, session d'audit & export CSV
│   ├── db.py                                # Persistance SQLite (sessions, écritures scorées & qualifications)
│   ├── audit_sessions.db                    # Base SQLite locale créée automatiquement au démarrage
│   ├── requirements.txt                     # Dépendances Python
│   ├── artifacts/
│   │   ├── hybrid_pipeline.joblib           # Pipeline complet gelé (Extracteur + Règles + IF + Quantiles Train)
│   │   └── evaluation_report.json           # Métriques Validation, Stabilité Train/Val/Test, Benchmark Test & FP bruts
│   ├── data/
│   │   ├── prepare_bpi.py                   # Parser XML XES streaming -> bpi_clean.csv, bpi_demo_upload.csv & qualité
│   │   ├── make_unseen_test.py              # Génère bpi_unseen_5k.csv (5 000 lignes Test disjointes de la démo)
│   │   ├── data_quality_report.json         # Bilan exact des lignes filtrées lors de l'extraction XES
│   │   ├── bpi_clean.csv                    # 642 892 écritures comptables propres triées par date_saisie (70,6 Mo)
│   │   ├── bpi_demo_upload.csv              # 3 000 écritures du split Test (24–31 déc. 2018)
│   │   └── bpi_unseen_5k.csv                # 5 000 écritures Test inédites (22–28 nov. 2018, 0 recouvrement démo)
│   ├── engine/
│   │   ├── __init__.py
│   │   ├── features.py                      # Classe AccountingFeatureExtractor (fit Train uniquement / transform)
│   │   ├── rules.py                         # Classe AccountingRuleEngine (4 règles métier + explications françaises)
│   │   ├── model.py                         # Classe HybridAnomalyDetector (normalisation quantiles Train + fusion)
│   │   ├── train_and_evaluate.py            # Split 70/15/15, tuning Validation, comparaison LOF & rapport final
│   │   └── benchmark_test.py                # Script séparé d'injection d'anomalies sur copie du Test & analyse FP
│   └── tests/
│       └── test_api_and_leakage.py          # Suite pytest (6 tests : zéro leakage, règles, TZ, API, CSV externe, 5k)
└── frontend/
    ├── index.html                           # Page HTML (Inter + JetBrains Mono, titre "AuditLedger — Contrôle Comptable")
    ├── package.json                         # React 18, TypeScript, Vite 6, Tailwind CSS 3, Recharts 2, Lucide
    ├── postcss.config.js
    ├── tailwind.config.js
    ├── tsconfig.json
    ├── vite.config.ts                       # Proxy /api -> http://127.0.0.1:8000
    └── src/
        ├── main.tsx                         # Montage React StrictMode
        ├── index.css                        # Styles Tailwind + #FAFAFA + tabular-nums
        ├── types.ts                         # Interfaces TypeScript (AlertRecord, KPIs, ChartData, AnalysisResponse)
        ├── App.tsx                          # Barre 56px AuditLedger, 2 onglets, actions & gestion d'état session
        ├── services/
        │   └── api.ts                       # Client HTTP typé vers FastAPI
        ├── utils/
        │   ├── format.ts                    # Formatage monétaire EUR fr-FR, entiers et dates UTC
        │   ├── auditLabels.ts               # Dictionnaire 100% comptable, nettoyage de signaux & pluralisation
        │   └── csvMapping.ts                # Sniffer CSV (, ; \t |), inspection 32 Ko & auto-mapping d'alias
        ├── components/
        │   ├── AlertDrawer.tsx              # Drawer latéral 440px (indices, signaux nettoyés, qualification sticky)
        │   ├── ImportModal.tsx              # Modale Drag & Drop + écran compact de correspondance des colonnes
        │   └── SettingsModal.tsx            # Modale lecture seule "Paramètres de contrôle"
        └── pages/
            ├── EntriesControlPage.tsx       # Onglet 1 : Dropzone vide / KPI strip / filtres / tableau 6 colonnes
            └── SynthesisCircuitPage.tsx     # Onglet 2 : Synthèse live du lot importé + Circuit en 4 étapes
```

---

## 3. Pipeline de préparation des données (`.xes` → `.csv`)

### 3.1 `backend/data/prepare_bpi.py`
Parse le fichier `BPI_Challenge_2019.xes` (~728,6 Mo) sans saturer la RAM grâce à `xml.etree.ElementTree.iterparse(..., events=("start", "end"))` et libération mémoire systématique (`elem.clear()` sur chaque attribut/événement et `root.clear()` après chaque `<trace>`).

- **Opérations retenues dès le streaming (`TARGET_OPERATIONS`)** :
  1. `Record Invoice Receipt`
  2. `Clear Invoice`
  3. `Vendor creates invoice`
  4. `Record Subsequent Invoice`
- **Mapping des attributs XES → colonnes CSV** :
  - Trace `concept:name` → `id_ecriture` (format `<Purchasing Document>_<Item>`, ex. `2000000000_00001`)
  - Trace `Vendor` → `fournisseur`
  - Trace `Spend area text` → `categorie`
  - Trace `Document Type` → `type_doc`
  - Événement `concept:name` → `operation`
  - Événement `time:timestamp` → `date_saisie` (normalisé UTC ISO-8601 `%Y-%m-%dT%H:%M:%SZ`)
  - Événement `org:resource` → `utilisateur`
  - Événement `Cumulative net worth (EUR)` → `montant` (float arrondi à 2 décimales)
- **Nettoyage & Qualité des données (`data_quality_report.json`)** :
  - Traces lues : **`251 734`** | Événements totaux : **`1 595 923`**
  - Événements comptables conservés au filtrage : **`643 239`**
  - Écartés — montants `≤ 0` : **`270`**
  - Écartés — timestamps SAP corrompus (`< 2017-01-01T00:00:00Z`) : **`77`** (`1948`: 5, `1993`: 9, `2001`: 9, `2008`: 45, `2015`: 3, `2016`: 6)
  - Lignes propres retenues dans `bpi_clean.csv` : **`642 892`** (`2017-01-05T22:59:00Z` → `2020-04-09T21:59:00Z`), triées de façon déterministe par `["date_saisie", "id_ecriture", "operation"]` (`mergesort`).
- **Génération de `bpi_demo_upload.csv`** (`build_demo_slice_from_test`) :
  - Extrait **`3 000`** lignes contiguës exclusivement depuis les 15 % finaux (split Test), en sélectionnant la fenêtre maximisant la diversité jours × heures (`2018-12-24T16:31:00Z` → `2018-12-31T22:59:00Z`, période de clôture annuelle).
  - Option `--from-clean` disponible pour régénérer rapidement la démo sans relire le `.xes`.

### 3.2 `backend/data/make_unseen_test.py`
Génère un second lot de test réel totalement disjoint (`bpi_unseen_5k.csv`) :
- Charge `bpi_clean.csv`, isole le split Test (15 % finaux), exclut toute ligne présente dans `bpi_demo_upload.csv` par clé composite `(id_ecriture, operation, date_saisie, montant)`.
- Sélectionne une fenêtre contiguë de **`5 000`** lignes sans discontinuité majeure (`max_gap_hours <= 96h`) maximisant la couverture temporelle :
  - Plage générée : `2018-11-22T22:59:00Z` → `2018-11-28T01:39:00Z`
  - Recouvrement exact avec `bpi_demo_upload.csv` : **`0` ligne**.

---

## 4. Ingénierie ML & Garanties Zéro Data Leakage

Toutes les règles anti-fuite de données sont appliquées structurellement dans le code :

1. **Split chronologique strict (70 % / 15 % / 15 %)** après tri sur `date_saisie` :
   - **Train** : `450 024` écritures (`2017-01-05T22:59:00Z` → `2018-09-28T08:26:00Z`)
   - **Validation** : `96 434` écritures (`2018-09-28T08:26:00Z` → `2018-11-16T22:59:00Z`)
   - **Test** : `96 434` écritures (`2018-11-16T22:59:00Z` → `2020-04-09T21:59:00Z`)
   - Assertions bloquantes : `train_df["date_saisie"].max() <= val_df["date_saisie"].min()` et `val_df["date_saisie"].max() <= test_df["date_saisie"].min()`.
2. **Apprentissage strict sur `X_train` uniquement** :
   - `RobustScaler`, moyennes/médianes/écarts-types par fournisseur, fréquences (`vendor_freq`, `user_freq`, `categorie_freq`, `type_doc_freq`), 95e percentile global (`25 708,70 €`), médiane globale (`617,00 €`), profils horaires `[P05, P95]` des utilisateurs humains et quantiles de calibration ML ne sont calculés **que** dans `.fit(train_df)`.
   - Pendant `.transform()` / `.score_dataframe()`, aucune statistique n'est calculée ni modifiée à partir de Validation, Test ou des CSV importés (à l'exception explicite de la protection cold-start externe lorsqu'un grand livre étranger contient `< 5 %` de fournisseurs connus et `≥ 100` lignes pour recalibrer le seuil de référence d'affichage P95).
3. **Cold-start propre** :
   - Fournisseurs inconnus : `is_new_vendor = 1`, repli sur `global_amount_median_` (`617,00 €`) et `global_amount_std_` du Train.
   - Utilisateurs inconnus : `is_new_user = 1`, repli sur la fenêtre horaire globale `07h–20h` UTC + week-end.
4. **Sélection sur Validation uniquement** :
   - Les hyperparamètres d'`IsolationForest` et la comparaison avec `LocalOutlierFactor(novelty=True)` sont évalués exclusivement sur `Validation` (stabilité KS/PSI vs Train + sonde synthétique temporaire sur copie de Validation). Le Test n'est jamais consulté pendant la conception ni le tuning.
5. **Évaluation objective sans faux labels** :
   - Les données brutes n'ont pas de labels fraude. Les métriques supervisées (`PR-AUC`, `ROC-AUC`, `Precision@K`, `Recall`, `FPR`) sont mesurées par `benchmark_test.py` après gel du modèle en injectant des anomalies réalistes dans une **copie isolée du Test**, tandis que les écritures brutes réelles font l'objet d'une analyse qualitative des faux positifs.

---

## 5. Moteur de détection hybride (`backend/engine/`)

### 5.1 Extraction de variables (`features.py`)
Classe `AccountingFeatureExtractor(BaseEstimator, TransformerMixin)` générant **20 features** mises à l'échelle par `RobustScaler` :

| # | Variable | Description |
|---|---|---|
| 1 | `log_montant` | `log1p(montant)` |
| 2 | `hour` | Heure UTC (`0..23`) |
| 3 | `day_of_week` | Jour de la semaine (`0..6`) |
| 4 | `is_weekend` | `1` si samedi/dimanche |
| 5 | `is_off_hours` | `1` si utilisateur humain hors de sa plage apprise sur Train (voir ci-dessous) |
| 6 | `is_batch_user` | `1` si `utilisateur` commence par `batch_` |
| 7 | `is_system_none` | `1` si `utilisateur` vaut `NONE`, `UNKNOWN`, `Non renseigné` ou vide |
| 8 | `vendor_rel_diff` | `(montant - ref_mean) / max(ref_mean, 1.0)` borné dans `[-1, 50]` |
| 9 | `vendor_amount_zscore` | `(montant - ref_mean) / ref_std` borné dans `[-10, 50]` (plancher `std` sur Train : `max(std, 0.15*mean, 50.0)`) |
| 10 | `vendor_log_zscore` | `(log_montant - ref_log_mean) / ref_log_std` borné dans `[-10, 20]` |
| 11 | `vendor_freq` | Fréquence du fournisseur dans `X_train` (`0.0` si inconnu) |
| 12 | `is_new_vendor` | `1` si fournisseur absent de `X_train` |
| 13 | `user_freq` | Fréquence de l'utilisateur dans `X_train` (`0.0` si inconnu) |
| 14 | `is_new_user` | `1` si utilisateur absent de `X_train` |
| 15 | `categorie_freq` | Fréquence de la catégorie dans `X_train` |
| 16 | `type_doc_freq` | Fréquence du type de document dans `X_train` |
| 17–20 | `op_record_invoice`, `op_clear_invoice`, `op_vendor_creates`, `op_subsequent_invoice` | Indicateurs binaires des 4 opérations comptables |

- **Apprentissage des plages horaires par utilisateur (`user_hour_bounds_`)** :
  Pour chacun des **`31`** utilisateurs humains ayant `≥ 20` écritures dans `X_train`, calcul de l'union entre la fenêtre ouvrée globale `[07h, 19h]` et l'intervalle `[floor(P05) - 1h, ceil(P95) + 1h]` appris sur `X_train` (gestion native des décalages horaires Asie/EMEA matinaux à `03h–06h` UTC et des passages heure d'été/hiver CEST↔CET), plus l'habitude week-end (`allow_weekend = wknd_rate >= 0.05 et wknd_cnt >= 10`). En dessous de 20 écritures en historique, repli strict sur `07h–20h` UTC.

### 5.2 Règles métier déterministes (`rules.py`)
Classe `AccountingRuleEngine` évaluant 4 règles explicables en français (poids cumulables plafonnés à `100.0`) :

1. **`DOUBLON_48H` — Doublon potentiel (48h)** :
   - Même `fournisseur` + même `operation` + même `montant` (arrondi à 2 décimales) avec écart temporel `0 <= Δh <= 48h`.
   - Exclut les lignes distinctes d'un même bon de commande (`PO_00010` vs `PO_00020`, même préfixe avant `_`) et les lots automatisés de paiement/EDI (`Δh = 0` avec `≥ 3` bons simultanés sur `Clear Invoice` ou `Vendor creates invoice`), tout en conservant les doubles saisies littérales (`id_ecriture` identique).
   - **Pondération par matérialité** :
     - `montant >= 2 000 €` : **`50,0 pts`**
     - `500 € <= montant < 2 000 €` : **`25,0 pts`**
     - `montant < 500 €` : **`15,0 pts`**
2. **`HORS_HORAIRES_HUMAIN` — Saisie hors habitudes / horaires** (`45,0 pts`) :
   - Cible uniquement les utilisateurs humains (exclut `batch_*`, `NONE`, `UNKNOWN`, `Non renseigné`).
   - Déclenche si l'heure sort de la plage apprise sur le Train pour cet utilisateur (ou `07h–20h` en repli) ou si la saisie a lieu le week-end alors que l'utilisateur n'a pas d'activité week-end habituelle.
3. **`FRACTIONNEMENT_SEUIL` — Fractionnement sous seuil** (`48,0 pts`) :
   - Montants juste sous un seuil critique d'approbation : `4 750–4 999,99 €` (seuil `5 000 €`), `9 500–9 999,99 €` (seuil `10 000 €`) et `47 500–49 999,99 €` (seuil `50 000 €`).
4. **`NOUVEAU_FOURNISSEUR_ELEVE` — Nouveau fournisseur & montant élevé** (`58,0 pts`) :
   - Fournisseur absent de `X_train` avec `montant > P95 Train` (`25 708,70 €`).
   - Désactivée automatiquement sur périmètre externe (`disable_new_vendor_rule=True`) lorsque `< 5 %` des fournisseurs du lot importé existent dans le référentiel Train.

### 5.3 Modèle non supervisé, calibration & fusion (`model.py`)
Classe `HybridAnomalyDetector` :
- **Modèle ML** : `IsolationForest(n_estimators=200, max_samples=1024, contamination=0.05, random_state=42)`.
- **Calibration ML sans min-max sur le batch** : interpolation linéaire monotone par morceaux (`np.interp`) de `-score_samples(X)` sur les ancres quantiles apprises exclusivement sur `X_train` :
  - Quantiles Train `[P01, P50, P85, P95, P99, P99.9, P100]` → scores `[0, 12, 25, 48, 78, 96, 100]`.
- **Fusion, synergie & seuils de criticité** :
  - `score_base = 0,55 × score_ml + 0,45 × score_regles`
  - **Boost de synergie non linéaire** (`synergy_coef = 25,0`) : lorsque l'écart comportemental (`score_ml >= 60`) et une règle de contrôle majeure (`score_regles >= 45`) se confirment simultanément, un bonus borné `25,0 × √(clip((score_ml - 55)/45) × clip((score_regles - 40)/30))` est ajouté afin de hisser les anomalies critiques convergentes au-dessus de `75` tout en laissant les déclenchements isolés inchangés. Lorsque le boost est `≥ 3,0`, l'explication ajoute : *« Convergence critique : écart comportemental marqué et règle de contrôle majeure déclenchés simultanément. »*
  - **Plancher de matérialité** : si `montant < 500 €`, le score final est plafonné à `49,9` (criticité maximale `Modéré`), empêchant les micro-achats récurrents d'encombrer la file `Élevé`/`Critique`.
  - **Niveaux de criticité** : `Critique ≥ 75`, `Élevé ≥ 50`, `Modéré ≥ 30`, `Normal < 30`.
  - **Référence de dérive Train** : à l'issue de `.fit(train_df)`, les bornes et proportions de l'histogramme du score final sur `X_train` (`train_final_psi_edges_`, `train_final_psi_probs_`) sont figées pour calculer le PSI des lots importés en lecture seule.
  - **Indicateur de clôture** (`is_closing_period`) : `True` entre le 20 et le 31 décembre inclus, purement informatif (n'abaisse jamais les scores).
  - **Explicabilité (`_explain_rows`)** : combine les libellés des règles déclenchées et jusqu'à 3 facteurs ML principaux, avec garde logique (pas de comparaison à une moyenne fournisseur inexistante si `is_new_vendor = True`, pas de doublon de seuil si `NOUVEAU_FOURNISSEUR_ELEVE` a déjà tiré, montants formatés en français).

### 5.4 Entraînement, sélection Validation & stabilité (`train_and_evaluate.py`)
- Exécute le split 70 / 15 / 15 sur `bpi_clean.csv`.
- Compare 4 configurations `IsolationForest` + 1 modèle `LocalOutlierFactor(n_neighbors=35, novelty=True)` entraîné sur 40 000 lignes Train, évalués uniquement sur `Validation` via `ks_2samp`, `compute_psi` (Population Stability Index) et `average_precision_score` sur une sonde de perturbation Validation isolée.
- Sauvegarde `backend/artifacts/hybrid_pipeline.joblib` et `backend/artifacts/evaluation_report.json`.

### 5.5 Benchmark isolé sur Test & analyse des faux positifs (`benchmark_test.py`)
Charge le pipeline figé (`hybrid_pipeline.joblib`) et évalue une **copie du Test brut** enrichie de **`1 500` anomalies injectées** (`300` par scénario, prévalence `1,532 %` sur `97 934` lignes) :
1. `duplicate_48h` : doublon d'une facture Test `≥ 500 €` saisie `1h–36h` plus tard sous un nouveau numéro de pièce.
2. `off_hours_human` : saisie humaine nocturne (`00h`, `01h`, `22h`, `23h` UTC) ou samedi soir avec montant `4x–10x` moyenne fournisseur.
3. `split_threshold` : montants positionnés juste sous seuil (`9 650–9 995 €` et `48 500–49 950 €`).
4. `new_vendor_high` : fournisseur inconnu (`vendorID_SYNTH_*`) avec montant `1,3x–4,5x` P95 Train.
5. `vendor_amount_spike_ml_only` : pic extrême (`max(mean + 18·std, 25·mean, 125 000 €)`) sur fournisseur connu en horaire ouvré (teste le ML seul sans règle métier).

Exécute en parallèle l'audit qualitatif des alertes sur le **Test brut réel** (`96 434` lignes sans injection).

---

## 6. Résultats d'évaluation complets

Données exactes extraites de `backend/artifacts/evaluation_report.json` :

### 6.1 Comparaison de modèles sur Validation uniquement
| Modèle | Hyperparamètres | KS Val vs Train | PSI Val vs Train | Queue ML (≥ 48) | PR-AUC sonde Val | Temps (s) |
|---|---|---:|---:|---:|---:|---:|
| `IsolationForest` | `n=100, max_samples=256, contam=0.03` | `0.1301` | `0.0895` | `5.12 %` | `0.2659` | `3.75` |
| `IsolationForest` | `n=150, max_samples=512, contam=0.05` | `0.1371` | `0.1155` | `5.21 %` | `0.3355` | `6.50` |
| **`IsolationForest` (Retenu)** | **`n=200, max_samples=1024, contam=0.05`** | **`0.1421`** | **`0.1165`** | **`5.84 %`** | **`0.4516`** | **`9.25`** |
| `IsolationForest` | `n=200, max_samples=512, contam=0.03` | `0.1399` | `0.1141` | `5.23 %` | `0.3404` | `8.00` |
| `LocalOutlierFactor` | `novelty=True, 40k fit, contam=0.05` | `0.2030` | `0.2907` | `21.34 %` | `0.2390` | `8.47` |

### 6.2 Stabilité temporelle sur données brutes (Train / Validation / Test)
| Partition | Lignes | Alertes ≥ 30 | Élevé ≥ 50 | Critique ≥ 75 | P50 / P95 / P99 (final) | KS / PSI final vs Train |
|---|---:|---:|---:|---:|---:|---:|
| **Train** (`2017-01-05` → `2018-09-28`) | `450 024` | `6.206 %` | `0.825 %` | `0.138 %` | `7.16 / 32.28 / 49.90` | Référence |
| **Validation** (`2018-09-28` → `2018-11-16`) | `96 434` | `6.738 %` | `0.763 %` | `0.150 %` | `9.19 / 33.26 / 48.66` | `0.1316 / 0.1040` |
| **Test** (`2018-11-16` → `2020-04-09`) | `96 434` | `8.083 %` | `1.171 %` | `0.263 %` | `10.15 / 35.83 / 51.20` | `0.1808 / 0.1614` |

### 6.3 Benchmark sur copie isolée du Test (`97 934` lignes, `1 500` anomalies injectées)
- **Hybride (ML + Règles)** : **`PR-AUC = 0.6527`** | **`ROC-AUC = 0.9856`**
- **ML seul (`IsolationForest`)** : `PR-AUC = 0.5108` | `ROC-AUC = 0.9428`
- **Precision@K** : `P@100 = 92.0 %` | `P@500 = 75.8 %` | `P@1000 = 77.1 %` | `P@1500 = 65.8 %` | `P@2000 = 62.2 %`
- **Métriques par seuil** (FPR conservatif considérant toutes les écritures brutes non labellisées comme négatives) :
  - `Modéré (≥ 30)` : Precision `15.52 %` | **Recall `95.47 %`** | F1 `0.2670` | FPR `8.08 %` (`9 227` positifs)
  - `Élevé (≥ 50)` : Precision **`52.66 %`** | **Recall `83.80 %`** | **F1 `0.6468`** | FPR **`1.17 %`** (`2 387` positifs)
  - `Critique (≥ 75)` : Precision **`76.48 %`** | **Recall `55.07 %`** | **F1 `0.6403`** | FPR **`0.26 %`** (`1 080` positifs)
- **Rappel par scénario (`300` cas chacun)** :
  - `duplicate_48h` : score moy. `59.36` | Recall ≥ 30 `80.33 %` | Recall ≥ 50 `55.00 %` | Recall ≥ 75 `34.67 %`
  - `new_vendor_high` : score moy. `78.95` | Recall ≥ 30 `100.0 %` | Recall ≥ 50 `100.0 %` | Recall ≥ 75 `77.33 %`
  - `off_hours_human` : score moy. `82.93` | Recall ≥ 30 `100.0 %` | Recall ≥ 50 `100.0 %` | Recall ≥ 75 `89.67 %`
  - `split_threshold` : score moy. `65.21` | Recall ≥ 30 `97.00 %` | Recall ≥ 50 `64.00 %` | Recall ≥ 75 `51.00 %`
  - `vendor_amount_spike_ml_only` : score moy. `61.80` | Recall ≥ 30 `100.0 %` | Recall ≥ 50 `100.0 %` | Recall ≥ 75 `22.67 %`

### 6.4 Analyse qualitative sur Test brut réel (`7 795` alertes ≥ 30 sur `96 434` lignes = `8,08 %`)
- **Motifs de faux positifs résiduels** :
  - `Commandes catalogue récurrentes (< 2 000 € à 48h, ML atypique)` : `334` (`4.28 %` des alertes)
  - `Décalage horaire hors profil utilisateur (02h–06h UTC résiduel)` : `233` (`2.99 %` des alertes)
  - `Période de clôture comptable (20–31 déc., badge informatif)` : `622` (`7.98 %` des alertes)
  - `Nouveaux fournisseurs CAPEX / Production légitimes` : `9` (`0.12 %`)
  - `Montants ronds contractuels sous seuil` : `2` (`0.03 %`)
- **Top cas réel identifié** : écriture `2000052973_00001` (`vendorID_1611`, `173 205,00 €`, `Record Invoice Receipt`), saisie le `2018-12-24` à `07h27` (`score 100.0 Critique`) et `08h27 UTC` (`score 100.0 Critique`) par deux utilisateurs différents, ainsi que `4508076276_00010` (`user_359`, `04h56 UTC`, `9 547,00 €`, `score 100.0 Critique`).

---

## 7. API Backend FastAPI (`backend/main.py`) & Persistance SQLite (`backend/db.py`)

Le serveur charge au démarrage (`lifespan`) `hybrid_pipeline.joblib` et `evaluation_report.json`, initialise `backend/audit_sessions.db` et restaure automatiquement la dernière session active (`_restore_persisted_session`) ainsi que toutes les qualifications d'audit enregistrées.

| Méthode & Route | Paramètres | Rôle |
|---|---|---|
| `GET /api/health` | — | Statut API, modèle chargé, disponibilité du CSV d'exemple, session active |
| `GET /api/model-info` | — | Retourne `evaluation_report.json` complet (utilisé côté documentation/API, non affiché dans l'UI comptable) |
| `POST /api/analyze-csv` | `file` (CSV), `column_mapping` (JSON optionnel), `page`, `page_size` | Parse flexible, applique le mapping, active la protection cold-start si `< 5 %` fournisseurs connus, calcule le PSI de cohérence (`distribution_status`), persiste la session en SQLite et retourne KPIs, graphiques et alertes paginées |
| `POST /api/analyze-demo` | `page`, `page_size` | Lance la même analyse et persistance SQLite sur `backend/data/bpi_demo_upload.csv` |
| `GET /api/alerts` | `page`, `page_size`, `criticite`, `statut`, `fournisseur`, `search`, `include_normal`, `sort_by`, `sort_dir` | Filtrage, tri et pagination de la session active + KPIs, `distribution_status` et graphiques |
| `PATCH /api/alerts/{id_ecriture}/status` | Body `{ statut, motif_fp, commentaire }` | Met à jour le statut (`À vérifier`, `Faux positif`, `Anomalie confirmée`), journalise dans `audit_events`, persiste dans `qualifications` SQLite et recalcule KPIs/graphiques |
| `POST /api/alerts/bulk-status` | Body `{ alert_ids, statut, motif_fp, commentaire }` | Qualification groupée en masse d'une sélection d'écritures + journalisation `audit_events` + persistance SQLite |
| `GET /api/audit-trail` | `alert_id` (optionnel), `limit` | Retourne la piste d'audit chronologique des décisions (`old_statut → new_statut`, motif, note, date UTC) |
| `GET /api/sessions` | — | Liste les grands livres historisés dans SQLite (`filename`, `row_count`, `alerts_30_plus`, `qualified_count`, `is_active`) |
| `GET /api/sessions/compare` | `base_id`, `target_id` (optionnel) | Compare deux sessions historisées (deltas écritures, alertes `≥ 50`, montant à risque, écart Benford max, nouveaux tiers à risque) |
| `POST /api/sessions/{session_id}/activate` | `page`, `page_size` | Réactive instantanément une session historisée depuis SQLite avec ses qualifications préservées |
| `DELETE /api/sessions/{session_id}` | — | Supprime une session historisée SQLite et réactive automatiquement la plus récente restante si besoin |
| `GET /api/export-report` | `only_qualified`, `include_normal` | Exporte le rapport CSV UTF-8 BOM (`imsi07_rapport_audit.csv`) incluant scores, criticité, badge clôture, statut d'audit, motif, commentaire et explications |
| `GET /api/export-xlsx` | `only_qualified`, `include_normal` | Génère un classeur Excel multi-onglets formaté (`Synthèse` + `Écritures en alerte`, en-têtes figés, filtres auto, formats `€`) sans jargon technique |

**Persistance SQLite (`backend/db.py` → `backend/audit_sessions.db`)** :
- Table `sessions` : métadonnées du lot (`filename`, `analyzed_at`, `row_count`, `schema_info_json`, `external_scope_json`, `drift_info_json`, `kpis_json`, `charts_json`, `is_active`).
- Table `session_records` : écritures scorées indexées par `(session_id, alert_id)` et `(session_id, id_ecriture)`.
- Table `qualifications` : historique des décisions d'audit (`statut`, `motif_fp`, `commentaire`, `etape_controle`, `updated_at`), réappliqué automatiquement à la restauration.

**Contrôle léger de dérive de lot (`distribution_status`)** :
- Lorsque le lot importé contient `≥ 100` écritures et n'est pas en mode périmètre externe (`is_external_scope == False`), calcule le PSI du score final contre l'histogramme Train figé (`compute_batch_psi`) :
  - `PSI < 0,10` → `"stable"`
  - `0,10 ≤ PSI < 0,25` → `"variation_moderee"`
  - `PSI ≥ 0,25` → `"variation_elevee"`
  - Sinon (`< 100` lignes ou périmètre externe) → `"non_applicable"`

**Calcul exact des montants KPI (`_compute_kpis_and_charts`)** :
- `montant_a_risque` = somme des montants des écritures en alerte (`score_risque >= 30`).
- `montant_en_attente` = somme des montants des alertes (`>= 30`) au statut `À vérifier`.
- `montant_justifie` = somme des montants des alertes au statut `Faux positif` (affiché *Écart justifié*).
- `montant_avere` = somme des montants des alertes au statut `Anomalie confirmée` (affiché *Anomalie avérée*).
- Invariant exact : `montant_en_attente == montant_a_risque - montant_justifie - montant_avere`.

---

## 8. Frontend AuditLedger (`frontend/`)

Interface React + TypeScript + Tailwind CSS + Recharts, sans jargon technique/ML :

### 8.1 Navigation & Modales (`App.tsx`, `ImportModal.tsx`, `SettingsModal.tsx`)
- **En-tête fixe `56px`** : marque `AuditLedger` + 2 onglets uniquement :
  1. `Contrôle des écritures`
  2. `Synthèse & Circuit`
- **Actions à droite** :
  - **Sélecteur de session active (`bpi_demo_upload.csv ▾`)** : liste déroulante des grands livres historisés dans SQLite permettant de basculer d'un lot à un autre avec reprise instantanée des qualifications ou de supprimer d'anciennes sessions.
  - `Importer un grand livre (CSV)` : modale Drag & Drop + bouton discret `Utiliser un fichier d'exemple` + écran de correspondance des colonnes.
  - **Menu `Exporter ▾`** : export **Classeur Excel (`.xlsx`)** formaté, export **CSV complet** ou **CSV qualifiées uniquement**, et **Imprimer synthèse (PDF)** avec mise en page `@media print`.
  - Bouton engrenage (`⚙`) : modale **Paramètres de contrôle** affichant : *Seuil de matérialité : 500 €*, *Seuil doublon renforcé : 2 000 €*, *Fenêtre doublon : 48 h*, *Suivi période de clôture : 20–31 déc.*, et lorsque disponible sur le lot actif : *Cohérence du lot par rapport à l'historique : Stable / Variation modérée / Variation élevée*.

### 8.2 Onglet 1 : `Contrôle des écritures` (`EntriesControlPage.tsx`, `AlertDrawer.tsx`)
- **État vide** : dropzone centrée (`480px`) avec dépôt CSV ou chargement du fichier d'exemple.
- **Une fois chargé** :
  1. Bandeau KPI horizontal 4 compartiments (`Écritures`, `Alertes ≥ 50` cliquable, `Montant à risque (≥ 30)`, `Qualifiées` cliquable avec barre de progression et décompte `av. / just.`).
  2. Barre de filtres alignée (`h-9`, sélecteur customisé `appearance-none`) : recherche (`ID, fournisseur...`), filtre segmenté Criticité (`Tous | Critique | Élevé | Modéré`), sélecteur Statut (`Tous les statuts | À examiner | Anomalie avérée | Écart justifié`), badge fournisseur effaçable (`×`) et bouton `Réinitialiser`.
  3. **Sélection multiple & triage rapide** : cases à cocher + barre d'action groupée, et boutons discrets au survol de chaque ligne (`✓` Écart justifié, drapeau `Anomalie avérée`).
  4. Tableau pleine largeur avec indicateur de tri actif (`↑` / `↓`) et sélecteur de pagination `25 / 50 / 100` lignes par page.
  5. **Drawer latéral droit (`440px`)** au clic sur une ligne :
     - Navigation clavier (`↑` / `↓`, touches `1` / `2` / `3`, `Échap`) + bouton `Enregistrer` (`Enregistré ✓`) et **`Suiv. →`** (enregistre et passe directement à l'écriture suivante).
     - En-tête, décomposition `Indice de risque`, `Signaux relevés` nettoyés, lien **`Filtrer →`** sur le fournisseur, et chronologie **`Piste d'audit`** chargée depuis SQLite (`audit_events`).

### 8.3 Onglet 2 : `Synthèse & Circuit` (`SynthesisCircuitPage.tsx`)
100 % calculé en direct sur le CSV importé :
- **Bloc haut** : *Motifs d'écarts justifiés* / *Répartition des contrôles* + `DISTRIBUTION DES ALERTES (INDICE ≥ 30)`.
- **Bloc central** : **Top fournisseurs à surveiller** (clic vers tableau filtré) + **Loi de Benford (1er chiffre)** (mise en évidence des écarts `≥ 5 pts`).
- **Contrôles complémentaires du grand livre** : montants ronds (`≥ 5 k€`), références répétées, saisies week-end hors automate et opérations en période de clôture (`20–31 déc.`).
- **Comparatif inter-sessions** (lorsque `≥ 2` sessions existent) : deltas volume, alertes `≥ 50`, montant à risque, écart Benford max et nouveaux tiers `≥ 50`.
- **Circuit de contrôle** en 4 étapes + **Journal des décisions d'audit** des dernières qualifications enregistrées.

---

## 9. Gestion des fichiers CSV externes (« Unseen ») & Cold-Start

1. **Inspection client (`csvMapping.ts`)** : lecture des premiers 32 Ko, suppression du BOM UTF-8, détection du délimiteur (`,`, `;`, `\t`, `|`), matching normalisé d'alias (`Ref_Piece` → `id_ecriture`, `Date_Compta` → `date_saisie`, `Tiers` → `fournisseur`, `Montant_TTC` → `montant`, etc.).
2. **Parsing flexible backend (`main.py`)** : encodages UTF-8/CP1252/Latin-1, nettoyage des montants européens (`"1 250,50 €"` → `1250.5`), dates ISO-8601 ou `DD/MM/YYYY`, remplissage automatique des colonnes optionnelles absentes (`utilisateur="Non renseigné"`, `operation="Écriture comptable"`, `categorie="Non classée"`, `type_doc="Pièce comptable"`).
3. **Protection cold-start** : si `< 5 %` des fournisseurs du lot importé existent dans `known_vendors_`, la règle `Nouveau tiers élevé` est désactivée pour la session, les facteurs ML liés aux fréquences historiques Train sont masqués, et le seuil de montant élevé affiché se recalibre sur le 95e centile du lot importé (si `≥ 100` lignes).

---

## 10. Tests automatisés (`pytest`) & Vérifications

Fichier `backend/tests/test_api_and_leakage.py` (`11 tests`, avec isolation automatique de `DB_PATH` dans `tmp_path`) :
1. `test_feature_extractor_zero_leakage_and_cold_start` : vérifie qu'un `.transform()` sur des entités inconnues ne modifie aucune statistique Train et applique le fallback cold-start.
2. `test_rule_engine_all_four_rules_and_batch_exclusion` : valide les 4 règles métier et l'exclusion des comptes `batch_`.
3. `test_user_timezone_habits_materiality_cap_and_closing_badge` : vérifie l'apprentissage de la plage horaire par utilisateur (`user_asia` vs `user_eu`), le plafonnement `< 500 €` (`≤ 49,9`) et `is_closing_period`.
4. `test_fastapi_end_to_end_demo_patch_export` : teste `/api/health`, `/api/model-info`, le rejet HTTP 400 sur CSV invalide, `/api/analyze-demo`, `PATCH /api/alerts/{id}/status`, l'exactitude de `montant_en_attente` et `/api/export-report`.
5. `test_external_csv_mapping_and_cold_start_protection` : valide l'import d'un CSV externe `;` avec colonnes renommées, dates `DD/MM/YYYY`, montants européens, valeurs par défaut `Non renseigné` / `Écriture comptable`, désactivation de `rule_new_vendor_high`, recalibrage P95 et `distribution_status == "non_applicable"`.
6. `test_unseen_5k_csv_disjoint_from_demo_and_scores_cleanly` : vérifie que `bpi_unseen_5k.csv` contient exactement `5 000` lignes, `0` recouvrement avec `bpi_demo_upload.csv`, score sans passer en mode externe (`is_external_scope == False`) et calcule `distribution_status`.
7. `test_sqlite_persistence_across_restarts` : vérifie la sauvegarde d'une session et d'une qualification en SQLite, la remise à zéro de l'état mémoire, puis la restauration complète au redémarrage via `lifespan`.
8. `test_batch_drift_non_applicable_on_small_or_external` : vérifie que `distribution_status` vaut `"non_applicable"` sur un lot `< 100` lignes.
9. `test_critique_synergy_boost_respects_materiality` : vérifie que le boost de synergie (`ml=85, rule=58`) dépasse `75` pour `25 000 €` tout en respectant le plafond `≤ 49,9` sous `500 €`.
10. `test_session_history_switch_bulk_triage_and_benford` : vérifie `charts.benford_digits`, `POST /api/alerts/bulk-status`, `GET /api/sessions`, la bascule entre sessions via `POST /api/sessions/{id}/activate` avec conservation des qualifications, et le rejet 404 d'une session inexistante.
11. `test_audit_trail_accounting_checks_compare_delete_and_xlsx` : vérifie les métriques déterministes `accounting_checks`, la piste chronologique `GET /api/audit-trail`, le comparatif `GET /api/sessions/compare`, le classeur multi-onglets `GET /api/export-xlsx` sans jargon ML et la suppression `DELETE /api/sessions/{id}`.

---

## 11. Guide de lancement et commandes utiles

### Préparation des données (optionnel si CSV déjà générés)
```bash
cd imsi07-audit/backend
python data/prepare_bpi.py
python data/make_unseen_test.py
```

### Entraînement, validation & benchmark séparé
```bash
cd imsi07-audit/backend
python -m engine.train_and_evaluate
python -m engine.benchmark_test --n-per-scenario 300
```

### Tests unitaires & d'intégration backend
```bash
cd imsi07-audit/backend
python -m pytest -v tests/test_api_and_leakage.py
```

### Compilation & vérification TypeScript frontend
```bash
cd imsi07-audit/frontend
npm install
npm run build
```

### Démarrage de l'application (2 terminaux)
```bash
# Terminal 1 — API FastAPI (port 8000)
cd imsi07-audit/backend
python -m uvicorn main:app --host 127.0.0.1 --port 8000

# Terminal 2 — Interface React Vite (port 5173)
cd imsi07-audit/frontend
npm run dev -- --host 127.0.0.1 --port 5173
```
Accéder ensuite à **`http://127.0.0.1:5173/`**.
