"""End-to-end leak-free training, Validation-only tuning, stability check, and Test benchmark."""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path
from typing import Any, Dict, List, Tuple

import numpy as np
import pandas as pd
from scipy.stats import ks_2samp
from sklearn.ensemble import IsolationForest
from sklearn.metrics import average_precision_score
from sklearn.neighbors import LocalOutlierFactor

from .benchmark_test import inject_realistic_anomalies, run_test_benchmark
from .features import AccountingFeatureExtractor
from .model import (
    CRITICALITY_THRESHOLDS,
    HybridAnomalyDetector,
    TARGET_SCORE_ANCHORS,
    TRAIN_QUANTILE_PROBS,
)
from .rules import RULE_CATALOG


def compute_psi(expected: np.ndarray, actual: np.ndarray, bins: int = 10) -> float:
    """Compute Population Stability Index between Train (expected) and Val/Test (actual)."""
    quantiles = np.linspace(0.0, 1.0, bins + 1)
    edges = np.quantile(expected, quantiles)
    edges[0] = -np.inf
    edges[-1] = np.inf
    # Deduplicate non-strict bin edges if needed
    edges = np.unique(edges)
    if len(edges) < 3:
        return 0.0
    exp_counts, _ = np.histogram(expected, bins=edges)
    act_counts, _ = np.histogram(actual, bins=edges)
    exp_pct = np.clip(exp_counts / max(len(expected), 1), 1e-5, None)
    act_pct = np.clip(act_counts / max(len(actual), 1), 1e-5, None)
    return float(np.sum((act_pct - exp_pct) * np.log(act_pct / exp_pct)))


def summarize_split_scores(scored_df: pd.DataFrame) -> Dict[str, Any]:
    """Compute quantile & criticality distribution summary for stability inspection."""
    ml = scored_df["score_ml"].to_numpy(dtype=np.float64)
    final = scored_df["score_risque"].to_numpy(dtype=np.float64)
    n = max(len(scored_df), 1)
    tiers = scored_df["criticite"].value_counts().to_dict()
    return {
        "rows": int(len(scored_df)),
        "ml_mean": round(float(ml.mean()), 2),
        "ml_std": round(float(ml.std()), 2),
        "ml_quantiles": {
            q: round(float(np.quantile(ml, p)), 2)
            for q, p in [("p50", 0.50), ("p75", 0.75), ("p90", 0.90), ("p95", 0.95), ("p99", 0.99)]
        },
        "final_mean": round(float(final.mean()), 2),
        "final_std": round(float(final.std()), 2),
        "final_quantiles": {
            q: round(float(np.quantile(final, p)), 2)
            for q, p in [("p50", 0.50), ("p75", 0.75), ("p90", 0.90), ("p95", 0.95), ("p99", 0.99)]
        },
        "alert_rate_ge_30_pct": round(float((final >= 30.0).sum() / n * 100.0), 3),
        "alert_rate_ge_50_pct": round(float((final >= 50.0).sum() / n * 100.0), 3),
        "alert_rate_ge_75_pct": round(float((final >= 75.0).sum() / n * 100.0), 3),
        "tier_counts": {k: int(tiers.get(k, 0)) for k in ["Normal", "Modéré", "Élevé", "Critique"]},
    }


def _calibrate_with_train(
    raw_train: np.ndarray, raw_eval: np.ndarray
) -> np.ndarray:
    q = np.quantile(raw_train, TRAIN_QUANTILE_PROBS)
    for idx in range(1, len(q)):
        if q[idx] <= q[idx - 1]:
            q[idx] = q[idx - 1] + 1e-6
    return np.clip(
        np.interp(raw_eval, q, TARGET_SCORE_ANCHORS, left=0.0, right=100.0),
        0.0,
        100.0,
    )


def tune_on_validation_only(
    train_df: pd.DataFrame,
    val_df: pd.DataFrame,
    X_train: np.ndarray,
    X_val: np.ndarray,
    fitted_extractor: AccountingFeatureExtractor,
) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    """Select IsolationForest hyperparameters and compare LOF strictly on Validation.

    Never inspects Test data. Uses:
      1. Train vs Validation KS/PSI score distribution stability (prevents overfitting).
      2. Validation-only auxiliary perturbation PR-AUC (prevents underfitting).
    """
    # Build auxiliary Validation-only perturbation probe (never touches Train or Test)
    probe_dummy = HybridAnomalyDetector()
    probe_dummy.feature_extractor = fitted_extractor
    val_probe_df, y_val_probe, _ = inject_realistic_anomalies(
        val_df, detector=probe_dummy, n_per_scenario=150, seed=101
    )
    X_val_probe = fitted_extractor.transform(val_probe_df)

    candidates = [
        {"model_type": "IsolationForest", "n_estimators": 100, "max_samples": 256, "contamination": 0.03},
        {"model_type": "IsolationForest", "n_estimators": 150, "max_samples": 512, "contamination": 0.05},
        {"model_type": "IsolationForest", "n_estimators": 200, "max_samples": 1024, "contamination": 0.05},
        {"model_type": "IsolationForest", "n_estimators": 200, "max_samples": 512, "contamination": 0.03},
    ]

    results: List[Dict[str, Any]] = []
    best_score = -1e9
    best_cfg: Dict[str, Any] = candidates[1]

    for cfg in candidates:
        t0 = time.time()
        iso = IsolationForest(
            n_estimators=cfg["n_estimators"],
            max_samples=cfg["max_samples"],
            contamination=cfg["contamination"],
            random_state=42,
            n_jobs=-1,
        )
        iso.fit(X_train)
        raw_tr = -iso.score_samples(X_train)
        raw_va = -iso.score_samples(X_val)
        raw_pr = -iso.score_samples(X_val_probe)

        sc_tr = _calibrate_with_train(raw_tr, raw_tr)
        sc_va = _calibrate_with_train(raw_tr, raw_va)
        sc_pr = _calibrate_with_train(raw_tr, raw_pr)

        ks_stat = float(ks_2samp(sc_tr, sc_va).statistic)
        psi_val = compute_psi(sc_tr, sc_va)
        val_pr_auc = float(average_precision_score(y_val_probe, sc_pr))
        val_rate_ge48 = float((sc_va >= 48.0).mean() * 100.0)

        # Composite selection score: maximize anomaly detection sensitivity while penalizing Train->Val drift
        selection_metric = val_pr_auc - 0.5 * ks_stat
        entry = {
            **cfg,
            "val_ks_vs_train": round(ks_stat, 4),
            "val_psi_vs_train": round(psi_val, 4),
            "val_ml_tail_pct": round(val_rate_ge48, 2),
            "val_probe_pr_auc": round(val_pr_auc, 4),
            "fit_eval_sec": round(time.time() - t0, 2),
        }
        results.append(entry)
        if selection_metric > best_score:
            best_score = selection_metric
            best_cfg = cfg

    # Comparison model: LocalOutlierFactor(novelty=True) trained on deterministic Train subsample
    t_lof = time.time()
    rng = np.random.default_rng(42)
    lof_idx = rng.choice(len(X_train), size=min(40000, len(X_train)), replace=False)
    lof = LocalOutlierFactor(
        n_neighbors=35,
        novelty=True,
        contamination=best_cfg["contamination"],
        n_jobs=-1,
    )
    lof.fit(X_train[lof_idx])
    raw_tr_lof = -lof.score_samples(X_train[lof_idx])
    raw_va_lof = -lof.score_samples(X_val)
    raw_pr_lof = -lof.score_samples(X_val_probe)
    sc_tr_lof = _calibrate_with_train(raw_tr_lof, raw_tr_lof)
    sc_va_lof = _calibrate_with_train(raw_tr_lof, raw_va_lof)
    sc_pr_lof = _calibrate_with_train(raw_tr_lof, raw_pr_lof)
    results.append(
        {
            "model_type": "LocalOutlierFactor(novelty=True, 40k fit)",
            "n_estimators": None,
            "max_samples": 40000,
            "contamination": best_cfg["contamination"],
            "val_ks_vs_train": round(float(ks_2samp(sc_tr_lof, sc_va_lof).statistic), 4),
            "val_psi_vs_train": round(compute_psi(sc_tr_lof, sc_va_lof), 4),
            "val_ml_tail_pct": round(float((sc_va_lof >= 48.0).mean() * 100.0), 2),
            "val_probe_pr_auc": round(float(average_precision_score(y_val_probe, sc_pr_lof)), 4),
            "fit_eval_sec": round(time.time() - t_lof, 2),
        }
    )

    return best_cfg, results


def train_and_evaluate(
    clean_csv: Path,
    artifacts_dir: Path,
    train_ratio: float = 0.70,
    val_ratio: float = 0.15,
) -> Dict[str, Any]:
    t0 = time.time()
    print(f"[train] Loading clean chronological dataset: {clean_csv}")
    df = pd.read_csv(clean_csv)
    df = df.sort_values(
        by=["date_saisie", "id_ecriture", "operation"], kind="mergesort"
    ).reset_index(drop=True)

    # Strict chronological split (70% / 15% / 15%)
    n = len(df)
    train_end = int(round(n * train_ratio))
    val_end = int(round(n * (train_ratio + val_ratio)))
    train_df = df.iloc[:train_end].reset_index(drop=True)
    val_df = df.iloc[train_end:val_end].reset_index(drop=True)
    test_df = df.iloc[val_end:].reset_index(drop=True)

    assert train_df["date_saisie"].max() <= val_df["date_saisie"].min(), "Temporal leakage Train->Val!"
    assert val_df["date_saisie"].max() <= test_df["date_saisie"].min(), "Temporal leakage Val->Test!"

    print(
        f"[train] Temporal Split -> Train: {len(train_df):,} | Val: {len(val_df):,} | Test: {len(test_df):,}"
    )

    # Fit feature extractor strictly on Train ONLY
    extractor = AccountingFeatureExtractor().fit(train_df)
    X_train = extractor.transform(train_df)
    X_val = extractor.transform(val_df)

    # Tune hyperparameters strictly on Validation
    print("[train] Tuning hyperparameters & comparing LOF on Validation ONLY...")
    best_cfg, val_search = tune_on_validation_only(
        train_df=train_df,
        val_df=val_df,
        X_train=X_train,
        X_val=X_val,
        fitted_extractor=extractor,
    )
    print(f"[train] Selected config from Validation: {best_cfg}")

    # Train final frozen HybridAnomalyDetector strictly on X_train
    detector = HybridAnomalyDetector(
        ml_weight=0.55,
        rule_weight=0.45,
        n_estimators=best_cfg["n_estimators"],
        max_samples=best_cfg["max_samples"],
        contamination=best_cfg["contamination"],
        random_state=42,
    )
    detector.fit(train_df)

    # Stability check across raw unlabelled Train / Val / Test (no retraining!)
    print("[train] Evaluating Train / Val / Test score distribution stability...")
    scored_train = detector.score_dataframe(train_df, build_explanations=False)
    scored_val = detector.score_dataframe(val_df, build_explanations=False)
    scored_test = detector.score_dataframe(test_df, build_explanations=False)

    tr_final = scored_train["score_risque"].to_numpy()
    va_final = scored_val["score_risque"].to_numpy()
    te_final = scored_test["score_risque"].to_numpy()
    tr_ml = scored_train["score_ml"].to_numpy()
    va_ml = scored_val["score_ml"].to_numpy()
    te_ml = scored_test["score_ml"].to_numpy()

    stability = {
        "train": {
            **summarize_split_scores(scored_train),
            "date_min": str(train_df["date_saisie"].iloc[0]),
            "date_max": str(train_df["date_saisie"].iloc[-1]),
        },
        "validation": {
            **summarize_split_scores(scored_val),
            "date_min": str(val_df["date_saisie"].iloc[0]),
            "date_max": str(val_df["date_saisie"].iloc[-1]),
            "ks_ml_vs_train": round(float(ks_2samp(tr_ml, va_ml).statistic), 4),
            "ks_final_vs_train": round(float(ks_2samp(tr_final, va_final).statistic), 4),
            "psi_ml_vs_train": round(compute_psi(tr_ml, va_ml), 4),
            "psi_final_vs_train": round(compute_psi(tr_final, va_final), 4),
        },
        "test": {
            **summarize_split_scores(scored_test),
            "date_min": str(test_df["date_saisie"].iloc[0]),
            "date_max": str(test_df["date_saisie"].iloc[-1]),
            "ks_ml_vs_train": round(float(ks_2samp(tr_ml, te_ml).statistic), 4),
            "ks_final_vs_train": round(float(ks_2samp(tr_final, te_final).statistic), 4),
            "psi_ml_vs_train": round(compute_psi(tr_ml, te_ml), 4),
            "psi_final_vs_train": round(compute_psi(tr_final, te_final), 4),
        },
    }

    # Save frozen pipeline BEFORE running separate unseen-Test benchmark
    artifacts_dir.mkdir(parents=True, exist_ok=True)
    model_path = artifacts_dir / "hybrid_pipeline.joblib"
    detector.save(str(model_path))
    print(f"[train] Saved frozen pipeline -> {model_path}")

    # Reload frozen model and execute separate Test-only anomaly injection benchmark
    frozen_detector = HybridAnomalyDetector.load(str(model_path))
    print("[train] Running separate unseen-Test benchmark (anomalies injected ONLY on Test copy)...")
    test_benchmark = run_test_benchmark(
        detector=frozen_detector,
        raw_test_df=test_df,
        n_per_scenario=300,
        seed=2019,
    )

    quality_report_path = clean_csv.parent / "data_quality_report.json"
    data_quality_report: Dict[str, Any] = {}
    if quality_report_path.exists():
        data_quality_report = json.loads(quality_report_path.read_text(encoding="utf-8"))

    report: Dict[str, Any] = {
        "data_quality_report": data_quality_report,
        "model_metadata": {
            "algorithm": "IsolationForest + Règles Métier Comptables",
            "hyperparameters": best_cfg,
            "fusion_weights": {
                "ml_weight": detector.ml_weight,
                "rule_weight": detector.rule_weight,
                "synergy_coef": detector.synergy_coef,
            },
            "criticality_thresholds": CRITICALITY_THRESHOLDS,
            "train_reference_stats": {
                "n_train": int(len(train_df)),
                "known_vendors_count": int(len(detector.feature_extractor.known_vendors_)),
                "known_users_count": int(len(detector.feature_extractor.known_users_)),
                "user_tz_profiles_count": int(len(detector.feature_extractor.user_hour_bounds_)),
                "global_amount_median_eur": round(detector.feature_extractor.global_amount_median_, 2),
                "global_amount_p95_eur": round(detector.feature_extractor.global_amount_p95_, 2),
                "global_amount_p99_eur": round(detector.feature_extractor.global_amount_p99_, 2),
            },
            "active_rules": [
                {
                    "rule_id": r.rule_id,
                    "short_name": r.short_name,
                    "weight": r.weight,
                    "description": r.description,
                }
                for r in RULE_CATALOG.values()
            ],
            "features_count": len(detector.feature_extractor.feature_names_),
            "features": list(detector.feature_extractor.feature_names_),
            "zero_leakage_guarantees": [
                "Split chronologique strict 70% Train / 15% Validation / 15% Test sur date_saisie (timestamps SAP corrompus < 2017 filtrés)",
                "RobustScaler, moyennes/écarts-types fournisseurs, plages horaires [P05, P95] par utilisateur et quantiles fittés UNIQUEMENT sur X_train",
                "Cold-start fournisseurs/utilisateurs géré via médiane globale du Train + indicateur is_new_vendor et fallback 07h–20h",
                "Sélection d'hyperparamètres et comparaison LOF exécutées exclusivement sur Validation",
                "Benchmark Precision/Recall/PR-AUC mesuré sur une copie isolée du Test avec anomalies injectées",
            ],
        },
        "validation_model_selection": val_search,
        "stability_train_val_test": stability,
        "test_benchmark": test_benchmark,
        "training_elapsed_sec": round(time.time() - t0, 2),
    }

    report_path = artifacts_dir / "evaluation_report.json"
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"[train] Saved evaluation report -> {report_path}")
    print(f"[train] Completed full pipeline in {time.time() - t0:.2f}s")
    return report


def main() -> None:
    backend_dir = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description="Train & evaluate IMSI-07 hybrid detector.")
    parser.add_argument(
        "--clean-csv", type=Path, default=backend_dir / "data" / "bpi_clean.csv"
    )
    parser.add_argument(
        "--artifacts-dir", type=Path, default=backend_dir / "artifacts"
    )
    args = parser.parse_args()

    report = train_and_evaluate(args.clean_csv, args.artifacts_dir)
    print("\n=== STABILITY SUMMARY ===")
    for split_name in ("train", "validation", "test"):
        s = report["stability_train_val_test"][split_name]
        print(
            f"  {split_name.upper():10s}: rows={s['rows']:6d} | alert>=30: {s['alert_rate_ge_30_pct']:5.2f}% | "
            f"alert>=50: {s['alert_rate_ge_50_pct']:4.2f}% | alert>=75: {s['alert_rate_ge_75_pct']:4.2f}% | "
            f"final P50/P95/P99: {s['final_quantiles']['p50']}/{s['final_quantiles']['p95']}/{s['final_quantiles']['p99']}"
        )
    tb = report["test_benchmark"]
    print("\n=== UNSEEN TEST BENCHMARK (Injected Anomalies on Test Copy) ===")
    print(
        f"  Hybrid PR-AUC={tb['metrics_hybrid']['pr_auc']} | ROC-AUC={tb['metrics_hybrid']['roc_auc']} | "
        f"ML-only PR-AUC={tb['metrics_ml_only']['pr_auc']}"
    )
    print("  Precision@K:", tb["metrics_hybrid"]["precision_at_k"])
    print("  Threshold Metrics:", tb["metrics_hybrid"]["thresholds"])


if __name__ == "__main__":
    main()
