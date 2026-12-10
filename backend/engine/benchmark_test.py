"""Separate unseen-Test benchmark & qualitative false-positive analysis.

STRICT ZERO-LEAKAGE GUARANTEE:
- Loads the already-frozen HybridAnomalyDetector (`hybrid_pipeline.joblib`).
- Never retrains, fits, or tunes on Test data.
- Injects realistic accounting anomalies ONLY into an isolated copy of the
  chronological Test split to measure genuine Precision@K, Recall, PR-AUC,
  ROC-AUC, and conservative False Positive Rate.
- Runs qualitative false-positive inspection on RAW unlabelled Test rows.
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path
from typing import Any, Dict, List, Tuple

import numpy as np
import pandas as pd
from sklearn.metrics import (
    average_precision_score,
    precision_recall_fscore_support,
    roc_auc_score,
)

from .model import HybridAnomalyDetector


def load_test_split(
    clean_csv: Path, train_ratio: float = 0.70, val_ratio: float = 0.15
) -> Tuple[pd.DataFrame, pd.DataFrame]:
    """Load clean CSV and return (train_ref_only_for_stats, raw_test_split)."""
    df = pd.read_csv(clean_csv)
    df = df.sort_values(
        by=["date_saisie", "id_ecriture", "operation"], kind="mergesort"
    ).reset_index(drop=True)
    n = len(df)
    train_end = int(round(n * train_ratio))
    val_end = int(round(n * (train_ratio + val_ratio)))
    return df.iloc[:train_end].copy(), df.iloc[val_end:].reset_index(drop=True)


def inject_realistic_anomalies(
    test_df: pd.DataFrame,
    detector: HybridAnomalyDetector,
    n_per_scenario: int = 300,
    seed: int = 2019,
) -> Tuple[pd.DataFrame, np.ndarray, pd.Series]:
    """Inject 5 realistic accounting anomaly scenarios into a COPY of Test only.

    Returns:
      - benchmark_df: combined copy of raw Test + injected anomaly rows (chronologically sorted)
      - y_true: binary array (1 = injected anomaly, 0 = original unlabelled Test row)
      - scenario_series: scenario label per row ('normal_unlabelled' or scenario key)
    """
    rng = np.random.default_rng(seed)
    base = test_df.copy()
    base["_is_injected"] = 0
    base["_scenario"] = "raw_unlabelled"

    fe = detector.feature_extractor
    train_p95 = float(fe.global_amount_p95_)
    known_vendors = sorted(list(fe.known_vendors_))
    human_users = sorted(
        u for u in fe.known_users_ if not u.startswith("batch_") and u not in {"NONE", "UNKNOWN"}
    )
    if not human_users:
        human_users = ["user_001", "user_002", "user_013"]

    injected_rows: List[Dict[str, Any]] = []
    dt_base = pd.to_datetime(base["date_saisie"], utc=True)

    # 1. Doublons de facture sous 48h (1h..36h after an existing Test receipt >= 500 EUR)
    cand_dup = base[
        (base["operation"].isin(["Record Invoice Receipt", "Clear Invoice"]))
        & (base["montant"] >= 500.0)
    ]
    dup_samples = cand_dup.sample(n=min(n_per_scenario, len(cand_dup)), random_state=seed)
    for k, (idx, row) in enumerate(dup_samples.iterrows()):
        t_new = dt_base.loc[idx] + pd.Timedelta(hours=float(rng.uniform(1.0, 36.0)))
        injected_rows.append(
            {
                "id_ecriture": f"9901{k:06d}_00010",
                "fournisseur": row["fournisseur"],
                "categorie": row["categorie"],
                "type_doc": row["type_doc"],
                "operation": row["operation"],
                "date_saisie": t_new.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "utilisateur": str(rng.choice(human_users)),
                "montant": float(row["montant"]),
                "_is_injected": 1,
                "_scenario": "duplicate_48h",
            }
        )

    # 2. Saisies humaines hors horaires / week-end avec montant élevé vs historique
    cand_oh = base.sample(n=min(n_per_scenario, len(base)), random_state=seed + 1)
    for k, (idx, row) in enumerate(cand_oh.iterrows()):
        base_dt = dt_base.loc[idx].normalize()
        if k % 3 == 0:
            # Move to Saturday 22:xx UTC
            days_to_sat = (5 - base_dt.weekday()) % 7
            t_new = base_dt + pd.Timedelta(days=int(days_to_sat), hours=22, minutes=int(rng.integers(5, 55)))
        else:
            hour_night = int(rng.choice([0, 1, 22, 23]))
            t_new = base_dt + pd.Timedelta(hours=hour_night, minutes=int(rng.integers(5, 55)))
        v_mean = fe.vendor_mean_map_.get(str(row["fournisseur"]), fe.global_amount_median_)
        amt = round(float(max(v_mean * rng.uniform(4.0, 10.0), 3500.0)), 2)
        injected_rows.append(
            {
                "id_ecriture": f"9902{k:06d}_00010",
                "fournisseur": row["fournisseur"],
                "categorie": row["categorie"],
                "type_doc": row["type_doc"],
                "operation": "Record Invoice Receipt",
                "date_saisie": t_new.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "utilisateur": str(rng.choice(human_users)),
                "montant": amt,
                "_is_injected": 1,
                "_scenario": "off_hours_human",
            }
        )

    # 3. Fractionnement juste sous seuil d'approbation (9 600–9 995 € / 48 500–49 950 €)
    cand_split = base.sample(n=min(n_per_scenario, len(base)), random_state=seed + 2)
    for k, (idx, row) in enumerate(cand_split.iterrows()):
        if k % 3 == 0:
            amt = round(float(rng.uniform(48500.0, 49950.0)), 2)
        else:
            amt = round(float(rng.uniform(9650.0, 9995.0)), 2)
        t_new = dt_base.loc[idx].normalize() + pd.Timedelta(
            hours=int(rng.integers(9, 17)), minutes=int(rng.integers(0, 59))
        )
        injected_rows.append(
            {
                "id_ecriture": f"9903{k:06d}_00010",
                "fournisseur": row["fournisseur"],
                "categorie": row["categorie"],
                "type_doc": row["type_doc"],
                "operation": "Record Invoice Receipt",
                "date_saisie": t_new.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "utilisateur": str(rng.choice(human_users)),
                "montant": amt,
                "_is_injected": 1,
                "_scenario": "split_threshold",
            }
        )

    # 4. Nouveau fournisseur inconnu avec montant élevé (> P95 Train)
    cand_nv = base.sample(n=min(n_per_scenario, len(base)), random_state=seed + 3)
    for k, (idx, row) in enumerate(cand_nv.iterrows()):
        t_new = dt_base.loc[idx].normalize() + pd.Timedelta(
            hours=int(rng.integers(9, 17)), minutes=int(rng.integers(0, 59))
        )
        amt = round(float(train_p95 * rng.uniform(1.3, 4.5)), 2)
        injected_rows.append(
            {
                "id_ecriture": f"9904{k:06d}_00010",
                "fournisseur": f"vendorID_SYNTH_{k:04d}",
                "categorie": row["categorie"],
                "type_doc": row["type_doc"],
                "operation": "Record Invoice Receipt",
                "date_saisie": t_new.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "utilisateur": str(rng.choice(human_users)),
                "montant": amt,
                "_is_injected": 1,
                "_scenario": "new_vendor_high",
            }
        )

    # 5. Pic extrême purement ML (fournisseur connu, horaire ouvré, sans règle métier)
    cand_ml = base[base["fournisseur"].isin(known_vendors)].sample(
        n=min(n_per_scenario, len(base)), random_state=seed + 4
    )
    for k, (idx, row) in enumerate(cand_ml.iterrows()):
        v_mean = fe.vendor_mean_map_.get(str(row["fournisseur"]), fe.global_amount_median_)
        v_std = fe.vendor_std_map_.get(str(row["fournisseur"]), fe.global_amount_std_)
        # Choose a huge spike well outside 10k/50k split bands so ONLY ML detects it
        amt = round(float(max(v_mean + 18.0 * v_std, v_mean * 25.0, 125000.0)), 2)
        t_new = dt_base.loc[idx].normalize() + pd.Timedelta(
            hours=int(rng.integers(9, 17)), minutes=int(rng.integers(0, 59))
        )
        injected_rows.append(
            {
                "id_ecriture": f"9905{k:06d}_00010",
                "fournisseur": row["fournisseur"],
                "categorie": row["categorie"],
                "type_doc": row["type_doc"],
                "operation": "Record Subsequent Invoice",
                "date_saisie": t_new.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "utilisateur": str(rng.choice(human_users)),
                "montant": amt,
                "_is_injected": 1,
                "_scenario": "vendor_amount_spike_ml_only",
            }
        )

    inj_df = pd.DataFrame(injected_rows)
    combined = pd.concat([base, inj_df], ignore_index=True)
    combined = combined.sort_values(
        by=["date_saisie", "id_ecriture", "operation"], kind="mergesort"
    ).reset_index(drop=True)

    y_true = combined.pop("_is_injected").to_numpy(dtype=int)
    scenarios = combined.pop("_scenario")
    return combined, y_true, scenarios


def precision_at_k(y_true: np.ndarray, scores: np.ndarray, k: int) -> float:
    k_eff = min(k, len(scores))
    if k_eff <= 0:
        return 0.0
    order = np.argsort(-scores, kind="mergesort")[:k_eff]
    return float(y_true[order].mean())


def analyze_raw_test_false_positives(
    scored_raw_test: pd.DataFrame,
) -> Dict[str, Any]:
    """Qualitative & quantitative analysis of real unlabelled Test alerts (likely FPs)."""
    alerts = scored_raw_test[scored_raw_test["score_risque"] >= 30.0].copy()
    total_test = len(scored_raw_test)
    total_alerts = len(alerts)

    dt = pd.to_datetime(alerts["date_saisie"], utc=True)
    hours = dt.dt.hour
    dows = dt.dt.dayofweek
    months = dt.dt.month

    # Characterize realistic operational patterns behind unlabelled real alerts
    early_morning_shift = (
        alerts["rule_off_hours_human"] & (hours.isin([2, 3, 4, 5, 6])) & (dows < 5)
    )
    recurring_dup_catalog = (
        alerts["rule_duplicate_48h"] & (alerts["montant"] < 2000.0)
    )
    year_end_closing = (months == 12) & (dt.dt.day >= 20)
    new_vendor_valid_capex = (
        alerts["rule_new_vendor_high"] & (alerts["categorie"].str.contains("CAPEX|Logistics|Production", na=False))
    )
    near_threshold_round = (
        alerts["rule_split_threshold"] & ((alerts["montant"] % 100.0) == 0.0)
    )

    categories = [
        {
            "categorie_fp": "Décalage horaire hors profil utilisateur (02h–06h UTC résiduel)",
            "count": int(early_morning_shift.sum()),
            "pct_of_alerts": round(float(early_morning_shift.sum() / max(total_alerts, 1) * 100), 2),
            "explication": (
                "Saisies matinales (02h–06h UTC) hors plage [P05, P95] apprise sur le Train "
                "ou pour des utilisateurs avec < 20 écritures d'historique."
            ),
        },
        {
            "categorie_fp": "Commandes catalogue récurrentes (< 2 000 € à 48h, ML atypique)",
            "count": int(recurring_dup_catalog.sum()),
            "pct_of_alerts": round(float(recurring_dup_catalog.sum() / max(total_alerts, 1) * 100), 2),
            "explication": (
                "Commandes récurrentes < 2 000 € conservées uniquement lorsque le profil ML "
                "présente une déviation significative (poids règle atténué + plafond Modéré < 500 €)."
            ),
        },
        {
            "categorie_fp": "Période de clôture comptable (20–31 déc., badge informatif)",
            "count": int(year_end_closing.sum()),
            "pct_of_alerts": round(float(year_end_closing.sum() / max(total_alerts, 1) * 100), 2),
            "explication": (
                "Alertes survenues durant la clôture annuelle (signalées par badge informatif "
                "sans mise en liste blanche afin de préserver les cas critiques réels)."
            ),
        },
        {
            "categorie_fp": "Montants ronds contractuels sous seuil (ex. 9 500 € / 9 800 €)",
            "count": int(near_threshold_round.sum()),
            "pct_of_alerts": round(float(near_threshold_round.sum() / max(total_alerts, 1) * 100), 2),
            "explication": (
                "Prestations forfaitaires à montant rond tombant naturellement dans la bande 9 500–9 999 €."
            ),
        },
        {
            "categorie_fp": "Nouveaux fournisseurs CAPEX / Production légitimes",
            "count": int(new_vendor_valid_capex.sum()),
            "pct_of_alerts": round(float(new_vendor_valid_capex.sum() / max(total_alerts, 1) * 100), 2),
            "explication": (
                "Fournisseurs récemment référencés après le split Train sur des projets industriels élevés."
            ),
        },
    ]

    top_examples = []
    top_df = alerts.sort_values("score_risque", ascending=False).head(8)
    for _, r in top_df.iterrows():
        top_examples.append(
            {
                "id_ecriture": str(r["id_ecriture"]),
                "fournisseur": str(r["fournisseur"]),
                "operation": str(r["operation"]),
                "date_saisie": str(r["date_saisie"]),
                "utilisateur": str(r["utilisateur"]),
                "montant": float(r["montant"]),
                "score_risque": float(r["score_risque"]),
                "criticite": str(r["criticite"]),
                "regles": list(r["regles_declenchees"]),
            }
        )

    return {
        "raw_test_rows": int(total_test),
        "raw_test_alerts_ge_30": int(total_alerts),
        "raw_test_alert_rate_pct": round(float(total_alerts / max(total_test, 1) * 100), 2),
        "fp_patterns": categories,
        "top_raw_alerts": top_examples,
    }


def run_test_benchmark(
    detector: HybridAnomalyDetector,
    raw_test_df: pd.DataFrame,
    n_per_scenario: int = 300,
    seed: int = 2019,
) -> Dict[str, Any]:
    """Run synthetic anomaly injection benchmark on a copy of Test + raw Test FP audit."""
    t0 = time.time()

    # 1. Raw unlabelled Test scoring & qualitative false positive analysis
    scored_raw = detector.score_dataframe(raw_test_df, build_explanations=False)
    fp_analysis = analyze_raw_test_false_positives(scored_raw)

    # 2. Isolated copy of Test with injected realistic anomalies
    bench_df, y_true, scenarios = inject_realistic_anomalies(
        raw_test_df, detector=detector, n_per_scenario=n_per_scenario, seed=seed
    )
    scored_bench = detector.score_dataframe(bench_df, build_explanations=False)

    hybrid_scores = scored_bench["score_risque"].to_numpy(dtype=np.float64)
    ml_scores = scored_bench["score_ml"].to_numpy(dtype=np.float64)

    pr_auc_hybrid = float(average_precision_score(y_true, hybrid_scores))
    roc_auc_hybrid = float(roc_auc_score(y_true, hybrid_scores))
    pr_auc_ml = float(average_precision_score(y_true, ml_scores))
    roc_auc_ml = float(roc_auc_score(y_true, ml_scores))

    p_at_k = {
        f"P@{k}": round(precision_at_k(y_true, hybrid_scores, k), 4)
        for k in (100, 500, 1000, 1500, 2000)
    }

    threshold_metrics: Dict[str, Dict[str, float]] = {}
    for thr_name, thr_val in [("Modere_ge_30", 30.0), ("Eleve_ge_50", 50.0), ("Critique_ge_75", 75.0)]:
        y_pred = (hybrid_scores >= thr_val).astype(int)
        prec, rec, f1, _ = precision_recall_fscore_support(
            y_true, y_pred, average="binary", zero_division=0
        )
        neg_mask = y_true == 0
        fpr = float((y_pred[neg_mask] == 1).mean()) if neg_mask.any() else 0.0
        threshold_metrics[thr_name] = {
            "threshold": thr_val,
            "precision": round(float(prec), 4),
            "recall": round(float(rec), 4),
            "f1": round(float(f1), 4),
            "fpr_conservative": round(fpr, 4),
            "predicted_positives": int(y_pred.sum()),
        }

    # Per-scenario recall breakdown
    scenario_breakdown: Dict[str, Dict[str, Any]] = {}
    for sc in sorted(scenarios.unique()):
        if sc == "raw_unlabelled":
            continue
        mask = (scenarios == sc).to_numpy()
        sc_scores = hybrid_scores[mask]
        sc_ml = ml_scores[mask]
        scenario_breakdown[sc] = {
            "count": int(mask.sum()),
            "mean_hybrid_score": round(float(sc_scores.mean()), 2),
            "mean_ml_score": round(float(sc_ml.mean()), 2),
            "recall_ge_30": round(float((sc_scores >= 30.0).mean()), 4),
            "recall_ge_50": round(float((sc_scores >= 50.0).mean()), 4),
            "recall_ge_75": round(float((sc_scores >= 75.0).mean()), 4),
        }

    return {
        "benchmark_total_rows": int(len(bench_df)),
        "injected_anomalies_count": int(y_true.sum()),
        "injected_prevalence_pct": round(float(y_true.mean() * 100), 3),
        "metrics_hybrid": {
            "pr_auc": round(pr_auc_hybrid, 4),
            "roc_auc": round(roc_auc_hybrid, 4),
            "precision_at_k": p_at_k,
            "thresholds": threshold_metrics,
        },
        "metrics_ml_only": {
            "pr_auc": round(pr_auc_ml, 4),
            "roc_auc": round(roc_auc_ml, 4),
        },
        "scenario_recall": scenario_breakdown,
        "raw_test_false_positive_analysis": fp_analysis,
        "elapsed_sec": round(time.time() - t0, 2),
    }


def main() -> None:
    backend_dir = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(
        description="Run unseen-Test anomaly benchmark using frozen pipeline."
    )
    parser.add_argument(
        "--clean-csv", type=Path, default=backend_dir / "data" / "bpi_clean.csv"
    )
    parser.add_argument(
        "--model-path",
        type=Path,
        default=backend_dir / "artifacts" / "hybrid_pipeline.joblib",
    )
    parser.add_argument("--n-per-scenario", type=int, default=300)
    args = parser.parse_args()

    detector = HybridAnomalyDetector.load(str(args.model_path))
    _, raw_test_df = load_test_split(args.clean_csv)
    report = run_test_benchmark(
        detector=detector,
        raw_test_df=raw_test_df,
        n_per_scenario=args.n_per_scenario,
    )
    print(json.dumps(report, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
