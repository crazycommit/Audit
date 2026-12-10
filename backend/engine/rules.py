"""Deterministic, explainable accounting business rules for ERP fraud & anomaly detection."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Set, Tuple

import numpy as np
import pandas as pd

SPLIT_THRESHOLDS: Tuple[Tuple[float, float, str], ...] = (
    (9500.0, 9999.99, "10 000 €"),
    (4750.0, 4999.99, "5 000 €"),
    (47500.0, 49999.99, "50 000 €"),
)

MATERIALITY_HIGH_EUR = 2000.0
MATERIALITY_FLOOR_EUR = 500.0


@dataclass(frozen=True)
class RuleDefinition:
    rule_id: str
    short_name: str
    weight: float
    description: str


RULE_CATALOG: Dict[str, RuleDefinition] = {
    "DOUBLON_48H": RuleDefinition(
        rule_id="DOUBLON_48H",
        short_name="Doublon potentiel (48h)",
        weight=50.0,
        description=(
            "Même fournisseur, même opération et même montant dans une fenêtre de 48h "
            "(hors multi-lignes d'un même bon de commande et lots batch ; poids modulé selon "
            "matérialité : 50 pts ≥ 2 000 €, 25 pts entre 500–1 999 €, 15 pts < 500 €)."
        ),
    ),
    "HORS_HORAIRES_HUMAIN": RuleDefinition(
        rule_id="HORS_HORAIRES_HUMAIN",
        short_name="Saisie hors habitudes / horaires",
        weight=45.0,
        description=(
            "Saisie humaine hors plage horaire habituelle [P05, P95] de l'utilisateur apprise "
            "sur le Train (si ≥ 20 écritures) ou hors 07h–20h UTC + week-end en fallback "
            "(comptes batch_ et NONE exclus)."
        ),
    ),
    "FRACTIONNEMENT_SEUIL": RuleDefinition(
        rule_id="FRACTIONNEMENT_SEUIL",
        short_name="Fractionnement sous seuil",
        weight=48.0,
        description=(
            "Montant positionné juste sous un seuil d'approbation critique "
            "(4 750–4 999 €, 9 500–9 999 € ou 47 500–49 999 €)."
        ),
    ),
    "NOUVEAU_FOURNISSEUR_ELEVE": RuleDefinition(
        rule_id="NOUVEAU_FOURNISSEUR_ELEVE",
        short_name="Nouveau fournisseur & montant élevé",
        weight=58.0,
        description=(
            "Fournisseur inconnu de l'historique d'entraînement avec un montant "
            "supérieur au 95e percentile du Train."
        ),
    ),
}

DAY_NAMES_FR = ("Lundi", "Mardi", "Mercredi", "Jeudi", "Vendredi", "Samedi", "Dimanche")


def format_eur_fr(amount: float, decimals: int = 2) -> str:
    """Format euro amounts in strict French style (non-breaking space + comma decimal)."""
    formatted = f"{amount:,.{decimals}f}"
    return formatted.replace(",", "\u00a0").replace(".", ",") + " €"


class AccountingRuleEngine:
    """Applies deterministic accounting audit rules using Train-fitted reference thresholds."""

    def __init__(
        self,
        duplicate_window_hours: float = 48.0,
        off_hours_start: int = 7,
        off_hours_end: int = 20,
        min_user_history_for_tz: int = 20,
    ) -> None:
        self.duplicate_window_hours = duplicate_window_hours
        self.off_hours_start = off_hours_start
        self.off_hours_end = off_hours_end
        self.min_user_history_for_tz = min_user_history_for_tz
        self.known_vendors_: Set[str] = set()
        self.train_amount_p95_: float = 0.0
        self.user_hour_bounds_: Dict[str, Tuple[int, int, bool]] = {}
        self.is_fitted_: bool = False

    def fit(self, train_df: pd.DataFrame) -> "AccountingRuleEngine":
        """Learn known vendors, P95 amount, and per-user [P05, P95] hour habits strictly from X_train."""
        vendors = train_df["fournisseur"].fillna("UNKNOWN").astype(str).str.strip()
        montants = pd.to_numeric(train_df["montant"], errors="coerce").dropna()
        self.known_vendors_ = set(vendors.unique())
        self.train_amount_p95_ = float(montants.quantile(0.95))

        dt = (
            pd.to_datetime(train_df["date_saisie"], utc=True, format="ISO8601", errors="coerce")
            if not pd.api.types.is_datetime64_any_dtype(train_df["date_saisie"])
            else train_df["date_saisie"]
        )
        users = train_df["utilisateur"].fillna("UNKNOWN").astype(str).str.strip()
        is_human = (~users.str.startswith("batch_")) & (~users.isin(["NONE", "UNKNOWN", "Non renseigné", ""]))
        human_df = pd.DataFrame(
            {
                "utilisateur": users[is_human],
                "hour": dt[is_human].dt.hour.fillna(12).astype(int),
                "is_weekend": (dt[is_human].dt.dayofweek.fillna(0) >= 5).astype(int),
            }
        )
        self.user_hour_bounds_ = {}
        if not human_df.empty:
            for uid, grp in human_df.groupby("utilisateur", sort=False):
                if len(grp) >= self.min_user_history_for_tz:
                    # Union of global 07h-19h UTC business window with Train [P05-1h, P95+1h]
                    h_low = max(0, min(int(np.floor(grp["hour"].quantile(0.05))) - 1, self.off_hours_start))
                    h_high = min(23, max(int(np.ceil(grp["hour"].quantile(0.95))) + 1, self.off_hours_end - 1))
                    wknd_cnt = int(grp["is_weekend"].sum())
                    wknd_rate = float(grp["is_weekend"].mean())
                    allow_weekend = (wknd_rate >= 0.05) and (wknd_cnt >= 10)
                    self.user_hour_bounds_[str(uid)] = (h_low, h_high, allow_weekend)

        self.is_fitted_ = True
        return self

    def evaluate(
        self, df: pd.DataFrame, disable_new_vendor_rule: bool = False
    ) -> pd.DataFrame:
        """Evaluate all 4 business rules row-by-row with full French explanations."""
        if not self.is_fitted_:
            raise RuntimeError("AccountingRuleEngine must be fitted on X_train before evaluate().")

        work = df.copy()
        work["_orig_pos"] = np.arange(len(work))
        if not pd.api.types.is_datetime64_any_dtype(work["date_saisie"]):
            work["_dt"] = pd.to_datetime(
                work["date_saisie"], utc=True, format="ISO8601", errors="coerce"
            )
        else:
            work["_dt"] = (
                work["date_saisie"].dt.tz_convert("UTC")
                if work["date_saisie"].dt.tz
                else work["date_saisie"].dt.tz_localize("UTC")
            )

        work["_amt"] = pd.to_numeric(work["montant"], errors="coerce").fillna(0.0).round(2)
        work["_vendor"] = work["fournisseur"].fillna("UNKNOWN").astype(str).str.strip()
        work["_op"] = work["operation"].fillna("UNKNOWN").astype(str).str.strip()
        work["_user"] = work["utilisateur"].fillna("UNKNOWN").astype(str).str.strip()
        work["_id"] = work["id_ecriture"].fillna("").astype(str).str.strip()
        work["_po"] = work["_id"].str.split("_").str[0]

        n = len(work)

        # --- Rule 1: Doublons potentiels (same vendor + operation + amount within 48h) ---
        batch_ts_counts = work.groupby(["_vendor", "_op", "_amt", "_dt"])["_id"].transform("count")
        sorted_w = work.sort_values(
            ["_vendor", "_op", "_amt", "_dt", "_id"], kind="mergesort"
        )
        grp = sorted_w.groupby(["_vendor", "_op", "_amt"], sort=False)
        prev_dt = grp["_dt"].shift(1)
        prev_po = grp["_po"].shift(1)
        prev_id = grp["_id"].shift(1)

        delta_hours = (sorted_w["_dt"] - prev_dt).dt.total_seconds() / 3600.0
        same_entry_or_diff_po = (sorted_w["_id"] == prev_id) | (sorted_w["_po"] != prev_po)
        is_mass_batch_clearing = (
            (delta_hours == 0.0)
            & (batch_ts_counts.loc[sorted_w.index] >= 3)
            & (sorted_w["_op"].isin(["Clear Invoice", "Vendor creates invoice"]))
        )
        dup_sorted = (
            (delta_hours.notna())
            & (delta_hours >= 0.0)
            & (delta_hours <= self.duplicate_window_hours)
            & same_entry_or_diff_po
            & (~is_mass_batch_clearing)
        )

        dup_flag = pd.Series(False, index=work.index)
        dup_delta = pd.Series(np.nan, index=work.index, dtype=float)
        dup_ref_id = pd.Series("", index=work.index, dtype=object)

        dup_flag.loc[sorted_w.index] = dup_sorted
        dup_delta.loc[sorted_w.index] = delta_hours
        dup_ref_id.loc[sorted_w.index] = prev_id.fillna("")

        # --- Rule 2: Saisies hors habitudes / horaires par utilisateur humain ---
        hours = work["_dt"].dt.hour.fillna(12).to_numpy()
        dows = work["_dt"].dt.dayofweek.fillna(0).to_numpy()
        is_batch = work["_user"].str.startswith("batch_").to_numpy()
        is_none = work["_user"].isin(["NONE", "UNKNOWN", "Non renseigné", ""]).to_numpy()
        is_human = (~is_batch) & (~is_none)
        is_weekend = dows >= 5

        users_arr = work["_user"].to_numpy()
        off_hours_flag = np.zeros(n, dtype=bool)
        off_hours_reason = np.full(n, "", dtype=object)

        for i in range(n):
            if not is_human[i]:
                continue
            u = users_arr[i]
            hr = int(hours[i])
            wk = bool(is_weekend[i])
            if u in self.user_hour_bounds_:
                h_low, h_high, allow_wknd = self.user_hour_bounds_[u]
                out_h = (hr < h_low) or (hr > h_high)
                out_w = wk and (not allow_wknd)
                if out_h or out_w:
                    off_hours_flag[i] = True
                    if out_w and not out_h:
                        off_hours_reason[i] = (
                            f"week-end inhabituel pour {u} (plage Train : {h_low:02d}h–{h_high:02d}h UTC en semaine)"
                        )
                    else:
                        off_hours_reason[i] = (
                            f"hors plage habituelle Train de {u} ({h_low:02d}h–{h_high:02d}h UTC)"
                        )
            else:
                out_h = (hr < self.off_hours_start) or (hr >= self.off_hours_end)
                if out_h or wk:
                    off_hours_flag[i] = True
                    off_hours_reason[i] = (
                        f"hors plage globale 07h–20h UTC / week-end (utilisateur {u} < {self.min_user_history_for_tz} écritures Train)"
                    )

        # --- Rule 3: Fractionnement / seuil d'approbation ---
        amt_arr = work["_amt"].to_numpy()
        split_flag = np.zeros(n, dtype=bool)
        split_threshold_lbl = np.full(n, "", dtype=object)
        for low, high, lbl in SPLIT_THRESHOLDS:
            hit = (amt_arr >= low) & (amt_arr <= high)
            split_flag |= hit
            split_threshold_lbl[hit] = lbl

        # --- Rule 4: Nouveau fournisseur avec montant élevé (> P95 Train) ---
        if disable_new_vendor_rule:
            new_vendor_high_flag = np.zeros(n, dtype=bool)
        else:
            is_new_vendor = (~work["_vendor"].isin(self.known_vendors_)).to_numpy()
            new_vendor_high_flag = is_new_vendor & (amt_arr > self.train_amount_p95_)

        # --- Aggregate materiality-aware weights and French explanations ---
        w1_base = RULE_CATALOG["DOUBLON_48H"].weight
        w2 = RULE_CATALOG["HORS_HORAIRES_HUMAIN"].weight
        w3 = RULE_CATALOG["FRACTIONNEMENT_SEUIL"].weight
        w4 = RULE_CATALOG["NOUVEAU_FOURNISSEUR_ELEVE"].weight

        dup_arr = dup_flag.to_numpy()
        dup_dh_arr = dup_delta.to_numpy()
        dup_ref_arr = dup_ref_id.to_numpy()
        minutes_arr = work["_dt"].dt.minute.fillna(0).to_numpy()

        # Materiality weighting on duplicate rule: full >=2000€, 25 for 500–1999€, 15 for <500€
        w1_arr = np.where(
            amt_arr >= MATERIALITY_HIGH_EUR,
            w1_base,
            np.where(amt_arr >= MATERIALITY_FLOOR_EUR, 25.0, 15.0),
        )

        raw_score = (
            dup_arr.astype(float) * w1_arr
            + off_hours_flag.astype(float) * w2
            + split_flag.astype(float) * w3
            + new_vendor_high_flag.astype(float) * w4
        )
        rule_score = np.clip(raw_score, 0.0, 100.0)

        triggered_ids: List[List[str]] = []
        triggered_labels: List[List[str]] = []
        explanations: List[List[str]] = []

        for i in range(n):
            ids_i: List[str] = []
            lbls_i: List[str] = []
            expl_i: List[str] = []

            if dup_arr[i]:
                ids_i.append("DOUBLON_48H")
                lbls_i.append(RULE_CATALOG["DOUBLON_48H"].short_name)
                dh = dup_dh_arr[i]
                ref = dup_ref_arr[i]
                mat_note = ""
                if amt_arr[i] < MATERIALITY_FLOOR_EUR:
                    mat_note = " (sous seuil de matérialité 500 € : poids réduit)"
                elif amt_arr[i] < MATERIALITY_HIGH_EUR:
                    mat_note = " (montant < 2 000 € : poids atténué)"
                expl_i.append(
                    f"Doublon potentiel sous 48h : montant identique ({format_eur_fr(amt_arr[i], 2)}) "
                    f"sur la même opération déjà constaté {dh:.1f}h plus tôt (réf. {ref}){mat_note}."
                )

            if off_hours_flag[i]:
                ids_i.append("HORS_HORAIRES_HUMAIN")
                lbls_i.append(RULE_CATALOG["HORS_HORAIRES_HUMAIN"].short_name)
                day_fr = DAY_NAMES_FR[int(dows[i]) % 7]
                expl_i.append(
                    f"Saisie {off_hours_reason[i]} — constatée {day_fr} à {int(hours[i]):02d}h{int(minutes_arr[i]):02d} UTC."
                )

            if split_flag[i]:
                ids_i.append("FRACTIONNEMENT_SEUIL")
                lbls_i.append(RULE_CATALOG["FRACTIONNEMENT_SEUIL"].short_name)
                expl_i.append(
                    f"Fractionnement potentiel : montant de {format_eur_fr(amt_arr[i], 2)} "
                    f"juste sous le seuil d'approbation critique de {split_threshold_lbl[i]}."
                )

            if new_vendor_high_flag[i]:
                ids_i.append("NOUVEAU_FOURNISSEUR_ELEVE")
                lbls_i.append(RULE_CATALOG["NOUVEAU_FOURNISSEUR_ELEVE"].short_name)
                expl_i.append(
                    f"Nouveau fournisseur absent du référentiel avec "
                    f"montant élevé ({format_eur_fr(amt_arr[i], 2)} > seuil de référence : {format_eur_fr(self.train_amount_p95_, 0)})."
                )

            triggered_ids.append(ids_i)
            triggered_labels.append(lbls_i)
            explanations.append(expl_i)

        return pd.DataFrame(
            {
                "rule_duplicate_48h": dup_arr,
                "rule_off_hours_human": off_hours_flag,
                "rule_split_threshold": split_flag,
                "rule_new_vendor_high": new_vendor_high_flag,
                "rule_score": np.round(rule_score, 2),
                "triggered_rule_ids": triggered_ids,
                "triggered_rule_labels": triggered_labels,
                "rule_explanations": explanations,
            },
            index=df.index,
        )
