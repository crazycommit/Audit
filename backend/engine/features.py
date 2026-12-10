"""Leak-free accounting feature engineering for BPI Challenge 2019 ERP entries.

All statistics (vendor means/stds/counts, user timezone [P05, P95] habits,
category/user frequencies, global cold-start medians, and feature scalers) are
fitted EXCLUSIVELY on X_train and applied read-only during transform() on
Validation, Test, and uploaded CSVs.
"""

from __future__ import annotations

from typing import Dict, List, Set, Tuple

import numpy as np
import pandas as pd
from sklearn.base import BaseEstimator, TransformerMixin
from sklearn.preprocessing import RobustScaler

KNOWN_OPERATIONS: Tuple[str, ...] = (
    "Record Invoice Receipt",
    "Clear Invoice",
    "Vendor creates invoice",
    "Record Subsequent Invoice",
)

FEATURE_COLUMNS: List[str] = [
    "log_montant",
    "hour",
    "day_of_week",
    "is_weekend",
    "is_off_hours",
    "is_batch_user",
    "is_system_none",
    "vendor_rel_diff",
    "vendor_amount_zscore",
    "vendor_log_zscore",
    "vendor_freq",
    "is_new_vendor",
    "user_freq",
    "is_new_user",
    "categorie_freq",
    "type_doc_freq",
    "op_record_invoice",
    "op_clear_invoice",
    "op_vendor_creates",
    "op_subsequent_invoice",
]

FEATURE_LABELS_FR: Dict[str, str] = {
    "log_montant": "Montant (échelle logarithmique)",
    "hour": "Heure de saisie UTC",
    "day_of_week": "Jour de la semaine",
    "is_weekend": "Saisie en week-end",
    "is_off_hours": "Écart à la plage horaire habituelle de l'utilisateur",
    "is_batch_user": "Compte automatisé batch_",
    "is_system_none": "Compte système / fournisseur externe (NONE)",
    "vendor_rel_diff": "Écart relatif au montant habituel du fournisseur",
    "vendor_amount_zscore": "Z-score du montant vs historique fournisseur",
    "vendor_log_zscore": "Z-score logarithmique vs historique fournisseur",
    "vendor_freq": "Fréquence historique du fournisseur",
    "is_new_vendor": "Nouveau fournisseur inconnu du Train",
    "user_freq": "Fréquence historique de l'utilisateur",
    "is_new_user": "Nouvel utilisateur inconnu du Train",
    "categorie_freq": "Fréquence de la catégorie de dépense",
    "type_doc_freq": "Fréquence du type de document",
    "op_record_invoice": "Opération Record Invoice Receipt",
    "op_clear_invoice": "Opération Clear Invoice",
    "op_vendor_creates": "Opération Vendor creates invoice",
    "op_subsequent_invoice": "Opération Record Subsequent Invoice",
}


class AccountingFeatureExtractor(BaseEstimator, TransformerMixin):
    """Scikit-learn compatible transformer with strict Train-only fitting."""

    def __init__(
        self,
        off_hours_start: int = 7,
        off_hours_end: int = 20,
        min_user_history_for_tz: int = 20,
    ) -> None:
        self.off_hours_start = off_hours_start
        self.off_hours_end = off_hours_end
        self.min_user_history_for_tz = min_user_history_for_tz

    def fit(self, X: pd.DataFrame, y=None) -> "AccountingFeatureExtractor":
        df = self._normalize_input(X)
        n_train = max(len(df), 1)
        self.n_train_ = len(df)

        montant = df["montant"].astype(float)
        log_montant = np.log1p(montant)

        # Global Train fallbacks (used strictly for cold-start / unseen entities)
        self.global_amount_median_ = float(montant.median())
        self.global_amount_mean_ = float(montant.mean())
        self.global_amount_std_ = float(max(montant.std(ddof=0), 1.0))
        self.global_amount_p95_ = float(montant.quantile(0.95))
        self.global_amount_p99_ = float(montant.quantile(0.99))

        self.global_log_median_ = float(log_montant.median())
        self.global_log_mean_ = float(log_montant.mean())
        self.global_log_std_ = float(max(log_montant.std(ddof=0), 0.25))

        # Per-vendor statistics learned exclusively on X_train
        tmp = pd.DataFrame(
            {
                "fournisseur": df["fournisseur"],
                "montant": montant,
                "log_montant": log_montant,
            }
        )
        v_agg = tmp.groupby("fournisseur", sort=False).agg(
            count=("montant", "count"),
            mean=("montant", "mean"),
            median=("montant", "median"),
            std=("montant", "std"),
            log_mean=("log_montant", "mean"),
            log_std=("log_montant", "std"),
        )
        v_agg["std"] = v_agg["std"].fillna(self.global_amount_std_)
        v_agg["log_std"] = v_agg["log_std"].fillna(self.global_log_std_)

        # Floor vendor std to avoid division spikes on fixed-price recurring items
        v_agg["std_safe"] = np.where(
            v_agg["count"] >= 2,
            np.maximum(v_agg["std"], np.maximum(0.15 * v_agg["mean"], 50.0)),
            self.global_amount_std_,
        )
        v_agg["log_std_safe"] = np.where(
            v_agg["count"] >= 2,
            np.maximum(v_agg["log_std"], 0.20),
            self.global_log_std_,
        )

        self.known_vendors_: Set[str] = set(v_agg.index.astype(str))
        self.vendor_mean_map_: Dict[str, float] = v_agg["mean"].to_dict()
        self.vendor_median_map_: Dict[str, float] = v_agg["median"].to_dict()
        self.vendor_std_map_: Dict[str, float] = v_agg["std_safe"].to_dict()
        self.vendor_log_mean_map_: Dict[str, float] = v_agg["log_mean"].to_dict()
        self.vendor_log_std_map_: Dict[str, float] = v_agg["log_std_safe"].to_dict()
        self.vendor_freq_map_: Dict[str, float] = (v_agg["count"] / n_train).to_dict()

        # Per-human-user habitual UTC [P05, P95] hour interval & weekend habit learned on X_train ONLY
        users_series = df["utilisateur"]
        is_human_train = (~users_series.str.startswith("batch_")) & (
            ~users_series.isin(["NONE", "UNKNOWN", "Non renseigné", ""])
        )
        human_df = pd.DataFrame(
            {
                "utilisateur": users_series[is_human_train],
                "hour": df.loc[is_human_train, "date_saisie"].dt.hour.fillna(12).astype(int),
                "is_weekend": (df.loc[is_human_train, "date_saisie"].dt.dayofweek.fillna(0) >= 5).astype(int),
            }
        )
        self.user_hour_bounds_: Dict[str, Tuple[int, int, bool]] = {}
        if not human_df.empty:
            for user_id, grp in human_df.groupby("utilisateur", sort=False):
                if len(grp) >= self.min_user_history_for_tz:
                    # Union of global business hours [07h, 19h] with Train [P05-1h, P95+1h]
                    # so DST shifts and routine early/late regional shifts are not flagged
                    h_low = max(0, min(int(np.floor(grp["hour"].quantile(0.05))) - 1, self.off_hours_start))
                    h_high = min(23, max(int(np.ceil(grp["hour"].quantile(0.95))) + 1, self.off_hours_end - 1))
                    wknd_cnt = int(grp["is_weekend"].sum())
                    wknd_rate = float(grp["is_weekend"].mean())
                    allow_weekend = (wknd_rate >= 0.05) and (wknd_cnt >= 10)
                    self.user_hour_bounds_[str(user_id)] = (h_low, h_high, allow_weekend)

        # Entity frequency dictionaries learned exclusively on X_train
        u_counts = df["utilisateur"].value_counts()
        self.known_users_: Set[str] = set(u_counts.index.astype(str))
        self.user_freq_map_: Dict[str, float] = (u_counts / n_train).to_dict()

        self.categorie_freq_map_: Dict[str, float] = (
            df["categorie"].value_counts() / n_train
        ).to_dict()
        self.type_doc_freq_map_: Dict[str, float] = (
            df["type_doc"].value_counts() / n_train
        ).to_dict()

        # Build unscaled feature matrix on X_train and fit RobustScaler ONLY here
        raw_df = self._compute_raw_features(df)
        self.feature_names_ = list(FEATURE_COLUMNS)
        self.scaler_ = RobustScaler()
        self.scaler_.fit(raw_df[self.feature_names_].to_numpy(dtype=np.float64))

        # Store Train baseline location/scale for transparent feature-level explanations
        self.train_feature_median_: Dict[str, float] = {
            col: float(raw_df[col].median()) for col in self.feature_names_
        }
        q75 = raw_df[self.feature_names_].quantile(0.75)
        q25 = raw_df[self.feature_names_].quantile(0.25)
        std_vals = raw_df[self.feature_names_].std(ddof=0)
        self.train_feature_scale_: Dict[str, float] = {}
        for col in self.feature_names_:
            iqr = float(q75[col] - q25[col])
            s = iqr if iqr > 1e-6 else float(std_vals[col])
            self.train_feature_scale_[col] = s if s > 1e-6 else 1.0

        return self

    def transform(self, X: pd.DataFrame) -> np.ndarray:
        """Transform any split or uploaded CSV using frozen Train parameters only."""
        X_scaled, _ = self.transform_with_details(X)
        return X_scaled

    def transform_with_details(
        self, X: pd.DataFrame
    ) -> Tuple[np.ndarray, pd.DataFrame]:
        """Return both scaled numpy features and interpretable unscaled feature frame."""
        if not hasattr(self, "scaler_"):
            raise RuntimeError("AccountingFeatureExtractor must be fitted before transform().")

        df = self._normalize_input(X)
        raw_df = self._compute_raw_features(df)
        X_scaled = self.scaler_.transform(
            raw_df[self.feature_names_].to_numpy(dtype=np.float64)
        )
        return X_scaled, raw_df

    @staticmethod
    def _normalize_input(X: pd.DataFrame) -> pd.DataFrame:
        df = X.copy()
        if not pd.api.types.is_datetime64_any_dtype(df["date_saisie"]):
            df["date_saisie"] = pd.to_datetime(
                df["date_saisie"], utc=True, format="ISO8601", errors="coerce"
            )
        else:
            if df["date_saisie"].dt.tz is None:
                df["date_saisie"] = df["date_saisie"].dt.tz_localize("UTC")
            else:
                df["date_saisie"] = df["date_saisie"].dt.tz_convert("UTC")

        df["montant"] = pd.to_numeric(df["montant"], errors="coerce").fillna(0.0).clip(lower=0.0)
        for col in ["fournisseur", "categorie", "type_doc", "operation", "utilisateur"]:
            if col not in df.columns:
                df[col] = "UNKNOWN"
            df[col] = df[col].fillna("UNKNOWN").astype(str).str.strip()
            df.loc[df[col] == "", col] = "UNKNOWN"
        return df

    def _compute_personalized_off_hours(
        self,
        users: pd.Series,
        hour: np.ndarray,
        is_batch_user: np.ndarray,
        is_system_none: np.ndarray,
    ) -> np.ndarray:
        """Compute out-of-habit hours using Train per-user [P05, P95] or global 07h-20h fallback."""
        bounds = getattr(self, "user_hour_bounds_", {})
        min_bounds = users.map(lambda u: bounds[u][0] if u in bounds else self.off_hours_start).to_numpy(dtype=np.float64)
        # Global fallback off_hours_end=20 means >=20 is off-hours (i.e. > 19), while user P95 is inclusive
        max_bounds = users.map(
            lambda u: bounds[u][1] if u in bounds else (self.off_hours_end - 1)
        ).to_numpy(dtype=np.float64)

        is_human = (is_batch_user < 0.5) & (is_system_none < 0.5)
        out_of_hours = (hour < min_bounds) | (hour > max_bounds)
        return (is_human & out_of_hours).astype(np.float64)

    def _compute_raw_features(self, df: pd.DataFrame) -> pd.DataFrame:
        montant = df["montant"].to_numpy(dtype=np.float64)
        log_montant = np.log1p(montant)

        dt = df["date_saisie"]
        hour = dt.dt.hour.fillna(12).to_numpy(dtype=np.float64)
        day_of_week = dt.dt.dayofweek.fillna(0).to_numpy(dtype=np.float64)
        is_weekend = (day_of_week >= 5).astype(np.float64)

        users = df["utilisateur"]
        is_batch_user = users.str.startswith("batch_").to_numpy(dtype=np.float64)
        is_system_none = users.isin(["NONE", "UNKNOWN", "Non renseigné", ""]).to_numpy(dtype=np.float64)
        is_off_hours = self._compute_personalized_off_hours(
            users=users,
            hour=hour,
            is_batch_user=is_batch_user,
            is_system_none=is_system_none,
        )

        vendors = df["fournisseur"]
        is_new_vendor = (~vendors.isin(self.known_vendors_)).to_numpy(dtype=np.float64)

        # Cold-start fallback strictly to Train global median & Train global std
        v_ref_amt = (
            vendors.map(self.vendor_mean_map_)
            .fillna(self.global_amount_median_)
            .to_numpy(dtype=np.float64)
        )
        v_ref_std = (
            vendors.map(self.vendor_std_map_)
            .fillna(self.global_amount_std_)
            .to_numpy(dtype=np.float64)
        )
        v_ref_log_mean = (
            vendors.map(self.vendor_log_mean_map_)
            .fillna(self.global_log_median_)
            .to_numpy(dtype=np.float64)
        )
        v_ref_log_std = (
            vendors.map(self.vendor_log_std_map_)
            .fillna(self.global_log_std_)
            .to_numpy(dtype=np.float64)
        )

        vendor_rel_diff = np.clip(
            (montant - v_ref_amt) / np.maximum(v_ref_amt, 1.0),
            -1.0,
            50.0,
        )
        vendor_amount_zscore = np.clip(
            (montant - v_ref_amt) / np.maximum(v_ref_std, 1.0),
            -10.0,
            50.0,
        )
        vendor_log_zscore = np.clip(
            (log_montant - v_ref_log_mean) / np.maximum(v_ref_log_std, 0.20),
            -10.0,
            20.0,
        )

        vendor_freq = vendors.map(self.vendor_freq_map_).fillna(0.0).to_numpy(dtype=np.float64)
        user_freq = users.map(self.user_freq_map_).fillna(0.0).to_numpy(dtype=np.float64)
        is_new_user = (~users.isin(self.known_users_)).to_numpy(dtype=np.float64)
        categorie_freq = (
            df["categorie"].map(self.categorie_freq_map_).fillna(0.0).to_numpy(dtype=np.float64)
        )
        type_doc_freq = (
            df["type_doc"].map(self.type_doc_freq_map_).fillna(0.0).to_numpy(dtype=np.float64)
        )

        ops = df["operation"]
        raw = pd.DataFrame(
            {
                "log_montant": log_montant,
                "hour": hour,
                "day_of_week": day_of_week,
                "is_weekend": is_weekend,
                "is_off_hours": is_off_hours,
                "is_batch_user": is_batch_user,
                "is_system_none": is_system_none,
                "vendor_rel_diff": vendor_rel_diff,
                "vendor_amount_zscore": vendor_amount_zscore,
                "vendor_log_zscore": vendor_log_zscore,
                "vendor_freq": vendor_freq,
                "is_new_vendor": is_new_vendor,
                "user_freq": user_freq,
                "is_new_user": is_new_user,
                "categorie_freq": categorie_freq,
                "type_doc_freq": type_doc_freq,
                "op_record_invoice": (ops == "Record Invoice Receipt").to_numpy(dtype=np.float64),
                "op_clear_invoice": (ops == "Clear Invoice").to_numpy(dtype=np.float64),
                "op_vendor_creates": (ops == "Vendor creates invoice").to_numpy(dtype=np.float64),
                "op_subsequent_invoice": (ops == "Record Subsequent Invoice").to_numpy(dtype=np.float64),
            },
            index=df.index,
        )
        return raw
