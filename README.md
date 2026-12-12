# IMSI-07 — Détection d'anomalies comptables et de fraudes (Prototype ERP)

Prototype complet d'audit comptable hyhhhbride (**Machine Learning non supervisé + Règles métier déterministes**) appliqué aux écritures ERP réelles du jeu **BPI Challenge 2019**.

## Architecture du projet

```text
imsi07-audit/
├── backend/
│   ├── artifacts/
│   │   ├── hybrid_pipeline.joblib      # Pipeline gelé (Extracteur + Règles + IsolationForest + Quantiles Train)
│   │   └── evaluation_report.json      # Métriques Validation, Stabilité Train/Val/Test & Benchmark Test
│   ├── data/
│   │   ├── prepare_bpi.py              # Parsing streaming .xes -> bpi_clean.csv & bpi_demo_upload.csv
│   │   ├── bpi_clean.csv               # 642 892 écritures comptables triées chronologiquement (≥ 2017)
│   │   ├── data_quality_report.json    # Rapport qualité (77 dates SAP < 2017 & 270 montants ≤ 0 écartés)
│   │   ├── bpi_demo_upload.csv         # 3 000 écritures issues strictement du split Test final
│   │   ├── make_unseen_test.py         # Génération d'un second lot Test inédit (5 000 lignes)
│   │   └── bpi_unseen_5k.csv           # 5 000 écritures Test sans recouvrement avec bpi_demo_upload.csv
│   ├── engine/
│   │   ├── features.py                 # AccountingFeatureExtractor (fit Train uniquement, cold-start médiane)
│   │   ├── rules.py                    # 4 règles comptables explicables en français
│   │   ├── model.py                    # HybridAnomalyDetector (normalisation par quantiles Train + fusion 0–100)
│   │   ├── benchmark_test.py           # Script séparé d'injection d'anomalies sur copie isolée du Test
│   │   └── train_and_evaluate.py       # Split 70/15/15, tuning Validation, comparaison LOF & stabilité
│   ├── tests/
│   │   └── test_api_and_leakage.py     # Tests pytest (zéro leakage, règles, API FastAPI)
│   ├── main.py                         # Serveur FastAPI
│   └── requirements.txt
├── frontend/
│   ├── src/
│   │   ├── components/                 # AlertsTable, AlertDrawer, Badges, ControlCircuit
│   │   ├── pages/                      # UploadPage, DashboardPage, ControlLoopPage
│   │   ├── services/api.ts             # Client HTTP typé vers FastAPI
│   │   ├── utils/format.ts
│   │   ├── types.ts
│   │   └── App.tsx
│   └── package.json
└── README.md
```

## Principes d'ingénierie ML (Zéro Data Leakage)

1. **Split chronologique strict (70 % / 15 % / 15 %)** après filtrage des 77 timestamps SAP corrompus `< 2017` et tri sur `date_saisie` :
   - **Train** : 450 024 écritures (`2017-01-05` → `2018-09-28`)
   - **Validation** : 96 434 écritures (`2018-09-28` → `2018-11-16`)
   - **Test** : 96 434 écritures (`2018-11-16` → `2020-04-09`)
2. **Fit strict sur `X_train` uniquement** : `RobustScaler`, statistiques par fournisseur (`mean`, `std`, `median`, fréquences), plages horaires `[P05, P95]` par utilisateur (`≥ 20` écritures, étendues à la fenêtre `07h–19h`), 95e percentile montant (`25 693,30 €`) et quantiles de calibration `[0, 100]` sont appris exclusivement sur `X_train` puis appliqués en lecture seule (`.transform()`).
3. **Cold-start & matérialité** : les fournisseurs/utilisateurs inconnus utilisent la médiane globale du Train (`617,00 €`) et la plage `07h–20h` ; les doublons `< 2 000 €` ont un poids atténué et les écritures `< 500 €` sont plafonnées à `Modéré` (`≤ 49,9`).
4. **Tuning sur Validation uniquement** : sélection des hyperparamètres `IsolationForest` (`n_estimators=200`, `max_samples=1024`, `contamination=0.05`) et comparaison avec `LocalOutlierFactor(novelty=True)` sur Validation sans jamais consulter le Test.
5. **Évaluation sans triche** : benchmark quantitatif exécuté par `engine/benchmark_test.py` sur une **copie isolée du Test** avec 1 500 anomalies réalistes injectées (`PR-AUC = 0,6537`, `ROC-AUC = 0,9856`, `Precision@100 = 91,0 %`, `Recall seuil ≥ 50 = 83,8 %`), complété par une analyse qualitative des faux positifs sur les données Test brutes (et badge informatif `Période de clôture` sans liste blanche).

## Démarrage rapide

### 1. Préparation des données (si régénération depuis `.xes`)
```bash
cd imsi07-audit/backend
python data/prepare_bpi.py
```

### 2. Entraînement, validation & benchmark
```bash
cd imsi07-audit/backend
python -m engine.train_and_evaluate
# Optionnel — exécuter le benchmark Test séparément :
python -m engine.benchmark_test
```

### 3. Lancer l'API FastAPI
```bash
cd imsi07-audit/backend
uvicorn main:app --host 127.0.0.1 --port 8000 --reload
```

### 4. Lancer l'interface React (Vite)
```bash
cd imsi07-audit/frontend
npm install
npm run dev
```

Ouvrir ensuite `http://localhost:5173`.
