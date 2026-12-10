"""Hybrid ML + business rules anomaly detection model with Train-quantile calibration."""

from __future__ import annotations

from typing import Dict, List, Optional, Tuple

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest

from .features import AccountingFeatureExtractor, FEATURE_LABELS_FR
from .rules import AccountingRuleEngine, MATERIALITY_FLOOR_EUR, format_eur_fr

CRITICALITY_THRESHOLDS = {
    "Critique": 75.0,
    "Élevé": 50.0,
    "Modéré": 30.0,
    "Normal": 0.0,
}

# Piecewise monotonic quantile calibration anchors learned strictly on X_train:
# Train quantile probabilities -> calibrated [0, 100] ML risk score.
TRAIN_QUANTILE_PROBS = np.array([0.01, 0.50, 0.85, 0.95, 0.99, 0.999, 1.0], dtype=np.float64)
TARGET_SCORE_ANCHORS = np.array([0.0, 12.0, 25.0, 48.0, 78.0, 96.0, 100.0], dtype=np.float64)


def classify_risk_level(score: float) -> str:
    """Map final risk score [0, 100] to French audit criticality tier."""
    if score >= CRITICALITY_THRESHOLDS["Critique"]:
        return "Critique"
    if score >= CRITICALITY_THRESHOLDS["Élevé"]:
        return "Élevé"
    if score >= CRITICALITY_THRESHOLDS["Modéré"]:
        return "Modéré"
    return "Normal"


class HybridAnomalyDetector:
    """Combines Train-fitted IsolationForest + Train-quantile calibration + deterministic rules."""

    def __init__(
        self,
        ml_weight: float = 0.55,
        rule_weight: float = 0.45,
        synergy_coef: float = 25.0,
        n_estimators: int = 150,
        max_samples: int | str = 512,
        contamination: float = 0.05,
        random_state: int = 42,
    ) -> None:
        self.ml_weight = ml_weight
        self.rule_weight = rule_weight
        self.synergy_coef = synergy_coef
        self.n_estimators = n_estimators
        self.max_samples = max_samples
        self.contamination = contamination
        self.random_state = random_state

        self.feature_extractor = AccountingFeatureExtractor()
        self.rule_engine = AccountingRuleEngine()
        self.ml_model = IsolationForest(
            n_estimators=n_estimators,
            max_samples=max_samples,
            contamination=contamination,
            random_state=random_state,
            n_jobs=-1,
        )
        self.train_raw_quantiles_: Optional[np.ndarray] = None
        self.train_final_psi_edges_: Optional[np.ndarray] = None
        self.train_final_psi_probs_: Optional[np.ndarray] = None
        self.is_fitted_: bool = False

    def _compute_final_scores(
        self,
        ml_scores: np.ndarray,
        rule_scores: np.ndarray,
        montants: np.ndarray,
    ) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Fuse ML and rule scores with consensus synergy boost and materiality floor."""
        base_scores = self.ml_weight * ml_scores + self.rule_weight * rule_scores
        ml_strength = np.clip((ml_scores - 55.0) / 45.0, 0.0, 1.0)
        rule_strength = np.clip((rule_scores - 40.0) / 30.0, 0.0, 1.0)
        synergy_coef = getattr(self, "synergy_coef", 25.0)
        synergy_boost = np.where(
            (ml_scores >= 60.0) & (rule_scores >= 45.0),
            synergy_coef * np.sqrt(ml_strength * rule_strength),
            0.0,
        )
        uncapped_scores = np.clip(base_scores + synergy_boost, 0.0, 100.0)
        capped_mask = (montants < MATERIALITY_FLOOR_EUR) & (
            uncapped_scores >= CRITICALITY_THRESHOLDS["Élevé"]
        )
        final_scores = np.where(
            montants < MATERIALITY_FLOOR_EUR,
            np.minimum(uncapped_scores, 49.9),
            uncapped_scores,
        )
        return final_scores, synergy_boost, capped_mask

    def fit(self, train_df: pd.DataFrame) -> "HybridAnomalyDetector":
        """Fit feature extractor, business rules, IsolationForest, and quantile anchors on X_train ONLY."""
        X_train, _ = self.feature_extractor.fit(train_df).transform_with_details(train_df)
        self.rule_engine.fit(train_df)
        self.ml_model.fit(X_train)

        # Higher raw_anom = more anomalous (-score_samples in IsolationForest)
        raw_train_scores = -self.ml_model.score_samples(X_train)
        quantiles = np.quantile(raw_train_scores, TRAIN_QUANTILE_PROBS)
        # Ensure strictly increasing interpolation knots
        for idx in range(1, len(quantiles)):
            if quantiles[idx] <= quantiles[idx - 1]:
                quantiles[idx] = quantiles[idx - 1] + 1e-6

        self.train_raw_quantiles_ = quantiles
        self.is_fitted_ = True

        # Store Train final-score PSI reference histogram strictly from X_train
        train_ml_scores = self.score_ml_only(X_train)
        train_rule_df = self.rule_engine.evaluate(train_df)
        train_rule_scores = train_rule_df["rule_score"].to_numpy(dtype=np.float64)
        train_montants = (
            pd.to_numeric(train_df["montant"], errors="coerce")
            .fillna(0.0)
            .to_numpy(dtype=np.float64)
        )
        train_final_scores, _, _ = self._compute_final_scores(
            train_ml_scores, train_rule_scores, train_montants
        )
        edges = np.quantile(train_final_scores, np.linspace(0.0, 1.0, 11))
        edges[0] = -np.inf
        edges[-1] = np.inf
        edges = np.unique(edges)
        if len(edges) >= 3:
            counts, _ = np.histogram(train_final_scores, bins=edges)
            probs = np.clip(counts / max(len(train_final_scores), 1), 1e-5, None)
            self.train_final_psi_edges_ = edges
            self.train_final_psi_probs_ = probs

        return self

    def compute_batch_psi(self, final_scores: np.ndarray) -> float:
        """Compute Population Stability Index of batch final scores vs frozen Train reference."""
        edges = getattr(self, "train_final_psi_edges_", None)
        exp_probs = getattr(self, "train_final_psi_probs_", None)
        if edges is None or exp_probs is None or len(final_scores) == 0:
            return 0.0
        act_counts, _ = np.histogram(final_scores, bins=edges)
        act_probs = np.clip(act_counts / max(len(final_scores), 1), 1e-5, None)
        return float(np.sum((act_probs - exp_probs) * np.log(act_probs / exp_probs)))

    def score_ml_only(self, X_scaled: np.ndarray) -> np.ndarray:
        """Return calibrated ML risk score in [0, 100] using frozen Train quantiles."""
        if not self.is_fitted_ or self.train_raw_quantiles_ is None:
            raise RuntimeError("HybridAnomalyDetector must be fitted before scoring.")
        raw_scores = -self.ml_model.score_samples(X_scaled)
        calibrated = np.interp(
            raw_scores,
            self.train_raw_quantiles_,
            TARGET_SCORE_ANCHORS,
            left=0.0,
            right=100.0,
        )
        return np.clip(calibrated, 0.0, 100.0)

    def score_dataframe(
        self,
        df: pd.DataFrame,
        build_explanations: bool = True,
        disable_new_vendor_rule: bool = False,
        external_amount_p95: Optional[float] = None,
    ) -> pd.DataFrame:
        """Run full read-only inference on any dataframe without retraining or batch leakage."""
        if not self.is_fitted_:
            raise RuntimeError("HybridAnomalyDetector must be fitted before scoring.")

        X_scaled, raw_features = self.feature_extractor.transform_with_details(df)
        ml_scores = self.score_ml_only(X_scaled)
        rule_df = self.rule_engine.evaluate(
            df, disable_new_vendor_rule=disable_new_vendor_rule
        )

        rule_scores = rule_df["rule_score"].to_numpy(dtype=np.float64)
        montants = pd.to_numeric(df["montant"], errors="coerce").fillna(0.0).to_numpy(dtype=np.float64)

        final_scores, synergy_boost, capped_mask = self._compute_final_scores(
            ml_scores, rule_scores, montants
        )
        levels = [classify_risk_level(float(s)) for s in final_scores]

        dt = (
            pd.to_datetime(df["date_saisie"], utc=True, format="ISO8601", errors="coerce")
            if not pd.api.types.is_datetime64_any_dtype(df["date_saisie"])
            else df["date_saisie"]
        )
        # Informative closing period tag (Dec 20-31): NEVER suppresses or reduces risk scores
        is_closing_period = ((dt.dt.month == 12) & (dt.dt.day >= 20)).fillna(False).to_numpy()

        out = df.copy()
        out["score_ml"] = np.round(ml_scores, 2)
        out["score_regles"] = np.round(rule_scores, 2)
        out["score_risque"] = np.round(final_scores, 2)
        out["criticite"] = levels
        out["is_closing_period"] = is_closing_period
        out["rule_duplicate_48h"] = rule_df["rule_duplicate_48h"].to_numpy()
        out["rule_off_hours_human"] = rule_df["rule_off_hours_human"].to_numpy()
        out["rule_split_threshold"] = rule_df["rule_split_threshold"].to_numpy()
        out["rule_new_vendor_high"] = rule_df["rule_new_vendor_high"].to_numpy()
        out["regles_declenchees"] = rule_df["triggered_rule_labels"].tolist()
        out["regles_ids"] = rule_df["triggered_rule_ids"].tolist()

        if build_explanations:
            ml_drivers, combined_explanations = self._explain_rows(
                df_orig=out,
                raw_features=raw_features,
                rule_explanations=rule_df["rule_explanations"].tolist(),
                rule_new_vendor_high=rule_df["rule_new_vendor_high"].to_numpy(),
                ml_scores=ml_scores,
                synergy_boost=synergy_boost,
                capped_mask=capped_mask,
                external_scope=disable_new_vendor_rule,
                external_amount_p95=external_amount_p95,
            )
            out["facteurs_ml"] = ml_drivers
            out["explications"] = combined_explanations
        else:
            out["facteurs_ml"] = [[] for _ in range(len(out))]
            out["explications"] = rule_df["rule_explanations"].tolist()

        return out

    def _explain_rows(
        self,
        df_orig: pd.DataFrame,
        raw_features: pd.DataFrame,
        rule_explanations: List[List[str]],
        rule_new_vendor_high: np.ndarray,
        ml_scores: np.ndarray,
        synergy_boost: np.ndarray,
        capped_mask: np.ndarray,
        external_scope: bool = False,
        external_amount_p95: Optional[float] = None,
    ) -> Tuple[List[List[str]], List[List[str]]]:
        """Generate readable French explanations from triggered rules + top ML deviations."""
        fe = self.feature_extractor
        feature_names = fe.feature_names_
        med = fe.train_feature_median_
        scale = fe.train_feature_scale_
        ref_p95 = external_amount_p95 if external_amount_p95 is not None else fe.global_amount_p95_

        raw_mat = raw_features[feature_names].to_numpy(dtype=np.float64)
        med_vec = np.array([med[c] for c in feature_names], dtype=np.float64)
        scale_vec = np.array([scale[c] for c in feature_names], dtype=np.float64)
        z_devs = np.abs((raw_mat - med_vec) / scale_vec)

        montants = pd.to_numeric(df_orig["montant"], errors="coerce").fillna(0.0).to_numpy()
        hours = raw_features["hour"].to_numpy()
        is_new_v = raw_features["is_new_vendor"].to_numpy()
        is_new_u = raw_features["is_new_user"].to_numpy()
        v_rel = raw_features["vendor_rel_diff"].to_numpy()
        v_z = raw_features["vendor_amount_zscore"].to_numpy()
        is_off = raw_features["is_off_hours"].to_numpy()
        is_wknd = raw_features["is_weekend"].to_numpy()
        is_batch = raw_features["is_batch_user"].to_numpy()
        is_none = raw_features["is_system_none"].to_numpy()
        op_sub = raw_features["op_subsequent_invoice"].to_numpy()
        cat_freq = raw_features["categorie_freq"].to_numpy()
        doc_freq = raw_features["type_doc_freq"].to_numpy()

        ml_drivers_all: List[List[str]] = []
        combined_all: List[List[str]] = []

        for i in range(len(df_orig)):
            candidates: List[Tuple[float, str]] = []

            is_new_vendor = is_new_v[i] > 0.5
            if is_new_vendor and not rule_new_vendor_high[i] and not external_scope:
                candidates.append(
                    (8.0, "Fournisseur inédit (absent du référentiel historique)")
                )

            # Only compare against vendor historical average when the vendor exists in history
            if not is_new_vendor and not external_scope:
                if v_z[i] >= 2.0 or v_rel[i] >= 1.5:
                    pct = v_rel[i] * 100.0
                    candidates.append(
                        (
                            max(float(v_z[i]), 3.0),
                            f"Montant atypique pour ce fournisseur : {pct:+.0f} % vs moyenne habituelle",
                        )
                    )
                elif v_z[i] <= -1.5:
                    candidates.append(
                        (
                            abs(float(v_z[i])),
                            f"Montant nettement inférieur à l'historique du fournisseur ({format_eur_fr(montants[i], 2)})",
                        )
                    )

            # Avoid duplicating the P95 threshold explanation when Rule 4 already triggered
            if montants[i] > ref_p95 and not rule_new_vendor_high[i]:
                candidates.append(
                    (
                        4.5,
                        f"Montant élevé ({format_eur_fr(montants[i], 2)} > seuil de référence : {format_eur_fr(ref_p95, 0)})",
                    )
                )

            if op_sub[i] > 0.5:
                candidates.append(
                    (6.0, "Opération comptable rare : Record Subsequent Invoice (< 0,03 % des flux)")
                )

            if is_new_u[i] > 0.5 and not external_scope:
                candidates.append(
                    (4.0, "Compte utilisateur inédit par rapport au référentiel")
                )

            if is_batch[i] < 0.5 and is_none[i] < 0.5 and (is_off[i] > 0.5 or is_wknd[i] > 0.5):
                candidates.append(
                    (
                        3.8,
                        f"Horodatage atypique par rapport aux habitudes de l'utilisateur ({int(hours[i]):02d}h UTC"
                        + (", week-end)" if is_wknd[i] > 0.5 else ")"),
                    )
                )

            if cat_freq[i] < 0.005 and not external_scope:
                candidates.append(
                    (2.8, "Catégorie de dépense très rare dans le grand livre")
                )
            if doc_freq[i] < 0.01 and not external_scope:
                candidates.append(
                    (2.5, "Type de document comptable rarement observé")
                )

            if len(candidates) < 2 and ml_scores[i] >= 30.0:
                row_devs = z_devs[i]
                top_idx = np.argsort(-row_devs)[:3]
                for idx in top_idx:
                    fname = feature_names[idx]
                    if (is_new_vendor or external_scope) and fname in (
                        "vendor_rel_diff",
                        "vendor_amount_zscore",
                        "vendor_log_zscore",
                        "is_new_vendor",
                        "is_new_user",
                        "vendor_freq",
                        "user_freq",
                        "categorie_freq",
                        "type_doc_freq",
                    ):
                        continue
                    if row_devs[idx] >= 1.2:
                        candidates.append(
                            (
                                float(row_devs[idx]),
                                f"Écart comportemental sur « {FEATURE_LABELS_FR.get(fname, fname)} »",
                            )
                        )

            candidates.sort(key=lambda item: item[0], reverse=True)
            seen_msgs = set()
            top_ml_msgs: List[str] = []
            for _, msg in candidates:
                if msg not in seen_msgs:
                    seen_msgs.add(msg)
                    top_ml_msgs.append(msg)
                if len(top_ml_msgs) >= 3:
                    break

            ml_drivers_all.append(top_ml_msgs)
            combined = list(rule_explanations[i])
            if synergy_boost[i] >= 3.0 and not capped_mask[i]:
                combined.append(
                    "Convergence critique : écart comportemental marqué et règle de contrôle majeure déclenchés simultanément."
                )
            if capped_mask[i]:
                combined.append(
                    f"Criticité plafonnée à Modéré (montant {format_eur_fr(montants[i], 2)} < seuil de matérialité de {format_eur_fr(MATERIALITY_FLOOR_EUR, 0)})."
                )
            for m in top_ml_msgs:
                if m not in combined:
                    combined.append(m)
            if not combined:
                combined.append(
                    "Profil conforme aux écritures habituelles (aucun point de contrôle déclenché)."
                )
            combined_all.append(combined)

        return ml_drivers_all, combined_all

    def save(self, path: str) -> None:
        joblib.dump(self, path, compress=3)

    @staticmethod
    def load(path: str) -> "HybridAnomalyDetector":
        obj = joblib.load(path)
        if not isinstance(obj, HybridAnomalyDetector):
            raise TypeError(f"Expected HybridAnomalyDetector in {path}, got {type(obj)}")
        return obj
