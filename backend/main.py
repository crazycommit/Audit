"""FastAPI backend for IMSI-07 accounting anomaly & fraud detection prototype."""

from __future__ import annotations

import csv
import io
import json
import math
import re
from collections import Counter
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional, Tuple

import numpy as np
import pandas as pd
from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter
from pydantic import BaseModel, Field

from db import (
    activate_session,
    delete_session,
    get_audit_trail,
    init_db,
    list_sessions,
    load_latest_session,
    load_session_snapshot,
    log_audit_events,
    persist_qualifications,
    save_session,
)
from engine.model import CRITICALITY_THRESHOLDS, HybridAnomalyDetector

BACKEND_DIR = Path(__file__).resolve().parent
MODEL_PATH = BACKEND_DIR / "artifacts" / "hybrid_pipeline.joblib"
REPORT_PATH = BACKEND_DIR / "artifacts" / "evaluation_report.json"
DEMO_CSV_PATH = BACKEND_DIR / "data" / "bpi_demo_upload.csv"
DB_PATH = BACKEND_DIR / "audit_sessions.db"

REQUIRED_MIN_COLUMNS = [
    "id_ecriture",
    "date_saisie",
    "fournisseur",
    "montant",
]

OPTIONAL_COLUMN_DEFAULTS: Dict[str, str] = {
    "utilisateur": "Non renseigné",
    "operation": "Écriture comptable",
    "categorie": "Non classée",
    "type_doc": "Pièce comptable",
}

ALL_STANDARD_COLUMNS = REQUIRED_MIN_COLUMNS + list(OPTIONAL_COLUMN_DEFAULTS.keys())

AuditStatus = Literal["À vérifier", "Faux positif", "Anomalie confirmée"]


class AlertStatusUpdateRequest(BaseModel):
    statut: AuditStatus
    motif_fp: Optional[str] = Field(default=None, max_length=120)
    commentaire: Optional[str] = Field(default="", max_length=1000)


class BulkAlertStatusUpdateRequest(BaseModel):
    alert_ids: List[str] = Field(..., min_length=1, max_length=500)
    statut: AuditStatus
    motif_fp: Optional[str] = Field(default=None, max_length=120)
    commentaire: Optional[str] = Field(default="", max_length=1000)


class AppState:
    detector: Optional[HybridAnomalyDetector] = None
    evaluation_report: Dict[str, Any] = {}
    session_id: Optional[int] = None
    scored_df: Optional[pd.DataFrame] = None
    alerts_records: List[Dict[str, Any]] = []
    alert_index_by_uid: Dict[str, int] = {}
    filename: Optional[str] = None
    schema_info: Dict[str, Any] = {}
    external_scope: Dict[str, Any] = {}
    drift_info: Dict[str, Any] = {}
    analyzed_at: Optional[str] = None


state = AppState()


def _load_artifacts() -> None:
    if MODEL_PATH.exists():
        state.detector = HybridAnomalyDetector.load(str(MODEL_PATH))
    if REPORT_PATH.exists():
        state.evaluation_report = json.loads(REPORT_PATH.read_text(encoding="utf-8"))


def _hydrate_state_from_session(restored: Optional[Dict[str, Any]]) -> None:
    if restored is None:
        state.session_id = None
        state.alerts_records = []
        state.alert_index_by_uid = {}
        state.filename = None
        state.schema_info = {}
        state.external_scope = {}
        state.drift_info = {}
        state.analyzed_at = None
        return
    state.session_id = restored["session_id"]
    state.filename = restored["filename"]
    state.analyzed_at = restored["analyzed_at"]
    state.schema_info = restored["schema_info"]
    state.external_scope = restored["external_scope"]
    state.drift_info = restored["drift_info"]
    state.alerts_records = restored["records"]
    state.alert_index_by_uid = {
        r["alert_id"]: idx for idx, r in enumerate(state.alerts_records)
    }


def _restore_persisted_session() -> None:
    init_db(DB_PATH)
    restored = load_latest_session(DB_PATH)
    _hydrate_state_from_session(restored)


@asynccontextmanager
async def lifespan(app: FastAPI):
    _load_artifacts()
    _restore_persisted_session()
    yield


app = FastAPI(
    title="IMSI-07 — Audit & Détection d'Anomalies Comptables ERP",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:4173",
        "http://127.0.0.1:4173",
        "*",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def _ensure_model_loaded() -> HybridAnomalyDetector:
    if state.detector is None:
        _load_artifacts()
    if state.detector is None:
        raise HTTPException(
            status_code=503,
            detail="Le modèle ML pré-entraîné est introuvable. Exécutez python -m engine.train_and_evaluate.",
        )
    return state.detector


def _decode_csv_text(raw_bytes: bytes) -> str:
    for enc in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            return raw_bytes.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw_bytes.decode("utf-8", errors="replace")


def _detect_delimiter(sample_text: str) -> str:
    first_lines = "\n".join(sample_text.splitlines()[:5])
    try:
        dialect = csv.Sniffer().sniff(first_lines, delimiters=",;\t|")
        return dialect.delimiter
    except csv.Error:
        header = first_lines.splitlines()[0] if first_lines.splitlines() else ""
        if header.count(";") > header.count(","):
            return ";"
        if header.count("\t") > header.count(","):
            return "\t"
        return ","


def _parse_amount_series(series: pd.Series) -> pd.Series:
    if pd.api.types.is_numeric_dtype(series):
        return pd.to_numeric(series, errors="coerce")

    def _clean_val(val: Any) -> Any:
        if pd.isna(val):
            return np.nan
        s = str(val).strip()
        if not s:
            return np.nan
        s = re.sub(r"[\s\u00a0€$£]", "", s)
        # Handle European comma decimal vs US thousand comma
        if "," in s and "." in s:
            if s.rfind(",") > s.rfind("."):
                s = s.replace(".", "").replace(",", ".")
            else:
                s = s.replace(",", "")
        elif "," in s:
            parts = s.split(",")
            if len(parts) == 2 and len(parts[1]) <= 2:
                s = parts[0] + "." + parts[1]
            else:
                s = s.replace(",", "")
        return s

    cleaned = series.map(_clean_val)
    return pd.to_numeric(cleaned, errors="coerce")


def _parse_date_series(series: pd.Series) -> pd.Series:
    dt_iso = pd.to_datetime(series, utc=True, format="ISO8601", errors="coerce")
    missing_mask = dt_iso.isna() & series.notna()
    if missing_mask.any():
        dt_flex = pd.to_datetime(
            series[missing_mask], utc=True, dayfirst=True, errors="coerce"
        )
        dt_iso = dt_iso.copy()
        dt_iso.loc[missing_mask] = dt_flex
    return dt_iso


def _validate_and_prepare_csv(
    raw_bytes: bytes,
    filename: str,
    column_mapping: Optional[Dict[str, str]] = None,
) -> Tuple[pd.DataFrame, Dict[str, Any]]:
    try:
        text = _decode_csv_text(raw_bytes)
        sep = _detect_delimiter(text)
        df = pd.read_csv(io.StringIO(text), sep=sep)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Impossible de lire le CSV : {exc}") from exc

    if df.empty:
        raise HTTPException(status_code=400, detail="Le fichier CSV est vide.")

    df.columns = [str(c).strip() for c in df.columns]

    if column_mapping:
        mapped_df = pd.DataFrame(index=df.index)
        for target_col in ALL_STANDARD_COLUMNS:
            src_col = column_mapping.get(target_col)
            if src_col and src_col != "__DEFAULT__" and src_col in df.columns:
                mapped_df[target_col] = df[src_col]
            elif target_col in df.columns and not src_col:
                mapped_df[target_col] = df[target_col]
        df = mapped_df

    missing = [c for c in REQUIRED_MIN_COLUMNS if c not in df.columns]
    if missing:
        raise HTTPException(
            status_code=400,
            detail=f"Colonnes obligatoires manquantes : {', '.join(missing)}.",
        )

    total_raw = len(df)
    df = df.copy()
    for opt_col, default_val in OPTIONAL_COLUMN_DEFAULTS.items():
        if opt_col not in df.columns:
            df[opt_col] = default_val
        else:
            df[opt_col] = df[opt_col].fillna(default_val).astype(str).str.strip()
            df.loc[df[opt_col] == "", opt_col] = default_val

    df["montant"] = _parse_amount_series(df["montant"])
    df["_dt"] = _parse_date_series(df["date_saisie"])

    valid_mask = df["montant"].notna() & (df["montant"] > 0) & df["_dt"].notna() & df["id_ecriture"].notna()
    rejected_count = int((~valid_mask).sum())
    df = df[valid_mask].copy()
    if df.empty:
        raise HTTPException(
            status_code=400,
            detail="Aucune ligne valide après contrôle des montants (> 0) et dates.",
        )

    for col in ["fournisseur", "categorie", "type_doc", "operation", "utilisateur"]:
        fallback = OPTIONAL_COLUMN_DEFAULTS.get(col, "UNKNOWN")
        df[col] = df[col].fillna(fallback).astype(str).str.strip()
        df.loc[df[col] == "", col] = fallback
    df["id_ecriture"] = df["id_ecriture"].astype(str).str.strip()
    df["montant"] = df["montant"].astype(float).round(2)
    df = df.sort_values(by=["_dt", "id_ecriture", "operation"], kind="mergesort").reset_index(drop=True)
    df["date_saisie"] = df["_dt"].dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    df = df.drop(columns=["_dt"])

    preview_rows = df.head(8).to_dict(orient="records")
    schema_info = {
        "filename": filename,
        "rows_raw": int(total_raw),
        "rows_valid": int(len(df)),
        "rows_rejected": rejected_count,
        "columns": list(df.columns),
        "date_min": str(df["date_saisie"].iloc[0]),
        "date_max": str(df["date_saisie"].iloc[-1]),
        "unique_vendors": int(df["fournisseur"].nunique()),
        "preview": preview_rows,
    }
    return df, schema_info


def _build_session_records(scored_df: pd.DataFrame) -> List[Dict[str, Any]]:
    records: List[Dict[str, Any]] = []
    for idx, row in scored_df.iterrows():
        score = float(row["score_risque"])
        criticite = str(row["criticite"])
        is_alert = score >= CRITICALITY_THRESHOLDS["Modéré"]
        etape = (
            "Investigation N2"
            if criticite in ("Critique", "Élevé")
            else ("Triage N1" if is_alert else "Clôturé — Conforme")
        )
        records.append(
            {
                "alert_id": f"{row['id_ecriture']}__{idx}",
                "row_index": int(idx),
                "id_ecriture": str(row["id_ecriture"]),
                "fournisseur": str(row["fournisseur"]),
                "categorie": str(row["categorie"]),
                "type_doc": str(row["type_doc"]),
                "operation": str(row["operation"]),
                "date_saisie": str(row["date_saisie"]),
                "utilisateur": str(row["utilisateur"]),
                "montant": float(row["montant"]),
                "score_ml": float(row["score_ml"]),
                "score_regles": float(row["score_regles"]),
                "score_risque": score,
                "criticite": criticite,
                "is_alert": bool(is_alert),
                "is_closing_period": bool(row.get("is_closing_period", False)),
                "rule_duplicate_48h": bool(row["rule_duplicate_48h"]),
                "rule_off_hours_human": bool(row["rule_off_hours_human"]),
                "rule_split_threshold": bool(row["rule_split_threshold"]),
                "rule_new_vendor_high": bool(row["rule_new_vendor_high"]),
                "regles_declenchees": list(row["regles_declenchees"]),
                "regles_ids": list(row["regles_ids"]),
                "facteurs_ml": list(row["facteurs_ml"]),
                "explications": list(row["explications"]),
                "statut_audit": "À vérifier" if is_alert else "Conforme",
                "motif_fp": None,
                "commentaire": "",
                "etape_controle": etape,
                "date_qualification": None,
            }
        )
    return records


def _compute_kpis_and_charts() -> Dict[str, Any]:
    records = state.alerts_records
    if not records:
        return {"kpis": {}, "charts": {}}

    total = len(records)
    alerts = [r for r in records if r["is_alert"]]
    nb_alertes = len(alerts)
    crit_count = sum(1 for r in records if r["criticite"] == "Critique")
    eleve_count = sum(1 for r in records if r["criticite"] == "Élevé")
    mod_count = sum(1 for r in records if r["criticite"] == "Modéré")
    norm_count = sum(1 for r in records if r["criticite"] == "Normal")

    montant_total = sum(r["montant"] for r in records)
    montant_risque = sum(r["montant"] for r in alerts)
    montant_crit_eleve = sum(
        r["montant"] for r in alerts if r["criticite"] in ("Critique", "Élevé")
    )
    montant_en_attente = sum(
        r["montant"] for r in alerts if r["statut_audit"] == "À vérifier"
    )
    montant_justifie = sum(
        r["montant"] for r in alerts if r["statut_audit"] == "Faux positif"
    )
    montant_avere = sum(
        r["montant"] for r in alerts if r["statut_audit"] == "Anomalie confirmée"
    )

    nb_fp = sum(1 for r in alerts if r["statut_audit"] == "Faux positif")
    nb_conf = sum(1 for r in alerts if r["statut_audit"] == "Anomalie confirmée")
    nb_todo = sum(1 for r in alerts if r["statut_audit"] == "À vérifier")
    nb_qualified = nb_fp + nb_conf
    taux_fp_pct = round(nb_fp / nb_alertes * 100.0, 2) if nb_alertes > 0 else 0.0
    taux_fp_qualifies_pct = round(nb_fp / nb_qualified * 100.0, 2) if nb_qualified > 0 else 0.0

    kpis = {
        "total_ecritures": total,
        "nb_alertes": nb_alertes,
        "nb_critiques_elevees": crit_count + eleve_count,
        "taux_alertes_pct": round(nb_alertes / total * 100.0, 2) if total else 0.0,
        "montant_total_analyse": round(montant_total, 2),
        "montant_a_risque": round(montant_risque, 2),
        "montant_critique_eleve": round(montant_crit_eleve, 2),
        "montant_en_attente": round(montant_en_attente, 2),
        "montant_justifie": round(montant_justifie, 2),
        "montant_avere": round(montant_avere, 2),
        "repartition_criticite": {
            "Critique": crit_count,
            "Élevé": eleve_count,
            "Modéré": mod_count,
            "Normal": norm_count,
        },
        "nb_faux_positifs": nb_fp,
        "nb_anomalies_confirmees": nb_conf,
        "nb_a_verifier": nb_todo,
        "nb_qualifiees": nb_qualified,
        "taux_faux_positifs_pct": taux_fp_pct,
        "taux_fp_sur_qualifiees_pct": taux_fp_qualifies_pct,
    }

    # Score distribution (10 bins: 0-10 .. 90-100)
    bins = [{"tranche": f"{b}-{b+10}", "min": b, "max": b + 10, "total": 0, "alertes": 0} for b in range(0, 100, 10)]
    for r in records:
        s = r["score_risque"]
        idx = min(int(s // 10), 9)
        bins[idx]["total"] += 1
        if r["is_alert"]:
            bins[idx]["alertes"] += 1

    # Alerts by hour (00..23)
    hourly = [{"heure": f"{h:02d}h", "critique_eleve": 0, "modere": 0, "total": 0} for h in range(24)]
    daily_map: Dict[str, Dict[str, Any]] = {}
    vendor_map: Dict[str, Dict[str, Any]] = {}
    motif_counts: Dict[str, int] = {
        "Doublon potentiel (48h)": 0,
        "Saisie hors habitudes / horaires": 0,
        "Fractionnement sous seuil": 0,
        "Nouveau fournisseur & montant élevé": 0,
        "Écart comportemental": 0,
    }
    fp_reason_counts: Dict[str, Dict[str, Any]] = {}

    for r in alerts:
        dt_str = r["date_saisie"]
        hour_int = int(dt_str[11:13]) if len(dt_str) >= 13 else 0
        day_str = dt_str[:10]

        hourly[hour_int]["total"] += 1
        if r["criticite"] in ("Critique", "Élevé"):
            hourly[hour_int]["critique_eleve"] += 1
        else:
            hourly[hour_int]["modere"] += 1

        if day_str not in daily_map:
            daily_map[day_str] = {"jour": day_str, "alertes": 0, "montant": 0.0}
        daily_map[day_str]["alertes"] += 1
        daily_map[day_str]["montant"] += r["montant"]

        v = r["fournisseur"]
        if v not in vendor_map:
            vendor_map[v] = {
                "fournisseur": v,
                "nb_alertes": 0,
                "nb_critiques_elevees": 0,
                "score_max": 0.0,
                "score_moyen": 0.0,
                "montant_risque": 0.0,
                "_sum_score": 0.0,
            }
        vm = vendor_map[v]
        vm["nb_alertes"] += 1
        if r["criticite"] in ("Critique", "Élevé"):
            vm["nb_critiques_elevees"] += 1
        vm["score_max"] = max(vm["score_max"], r["score_risque"])
        vm["_sum_score"] += r["score_risque"]
        vm["montant_risque"] += r["montant"]

        if r["regles_declenchees"]:
            for lbl in r["regles_declenchees"]:
                motif_counts[lbl] = motif_counts.get(lbl, 0) + 1
        else:
            motif_counts["Écart comportemental"] += 1

        if r["statut_audit"] == "Faux positif":
            motif_fp = r["motif_fp"] or "Non précisé"
            if motif_fp not in fp_reason_counts:
                fp_reason_counts[motif_fp] = {"motif": motif_fp, "count": 0, "montant": 0.0}
            fp_reason_counts[motif_fp]["count"] += 1
            fp_reason_counts[motif_fp]["montant"] += r["montant"]

    daily = sorted(daily_map.values(), key=lambda x: x["jour"])
    for d in daily:
        d["montant"] = round(d["montant"], 2)

    top_vendors = []
    for vm in vendor_map.values():
        vm["score_moyen"] = round(vm["_sum_score"] / vm["nb_alertes"], 2)
        vm["montant_risque"] = round(vm["montant_risque"], 2)
        del vm["_sum_score"]
        top_vendors.append(vm)
    top_vendors.sort(key=lambda x: (x["nb_critiques_elevees"], x["montant_risque"], x["nb_alertes"]), reverse=True)

    rules_breakdown = [
        {"motif": k, "count": v}
        for k, v in sorted(motif_counts.items(), key=lambda kv: kv[1], reverse=True)
        if v > 0
    ]

    fp_by_reason = sorted(
        [
            {"motif": v["motif"], "count": v["count"], "montant": round(v["montant"], 2)}
            for v in fp_reason_counts.values()
        ],
        key=lambda x: x["count"],
        reverse=True,
    )

    return {
        "kpis": kpis,
        "charts": {
            "score_distribution": bins,
            "alerts_by_hour": hourly,
            "alerts_by_day": daily,
            "top_vendors": top_vendors[:10],
            "rules_breakdown": rules_breakdown,
            "fp_by_reason": fp_by_reason,
            "benford_digits": _compute_benford_digits(records),
            "accounting_checks": _compute_accounting_checks(records),
        },
    }


def _compute_accounting_checks(records: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Compute deterministic ledger integrity metrics without external weights."""
    round_amounts_count = 0
    round_amounts_total = 0.0
    weekend_manual_count = 0
    closing_period_count = 0
    closing_period_amount = 0.0
    id_counts: Counter = Counter()

    for r in records:
        amt = float(r.get("montant") or 0.0)
        if amt >= 5000.0 and abs(amt - round(amt / 1000.0) * 1000.0) < 0.01:
            round_amounts_count += 1
            round_amounts_total += amt

        eid = str(r.get("id_ecriture") or "").strip()
        if eid:
            id_counts[eid] += 1

        user_low = str(r.get("utilisateur") or "").lower()
        dt_str = str(r.get("date_saisie") or "")
        if dt_str and "batch_" not in user_low:
            try:
                dt_obj = datetime.fromisoformat(dt_str.replace("Z", "+00:00"))
                if dt_obj.weekday() >= 5:
                    weekend_manual_count += 1
            except ValueError:
                pass

        if r.get("is_closing_period"):
            closing_period_count += 1
            closing_period_amount += amt

    duplicate_refs_count = sum(1 for c in id_counts.values() if c > 1)
    return {
        "round_amounts_count": round_amounts_count,
        "round_amounts_total": round(round_amounts_total, 2),
        "duplicate_refs_count": duplicate_refs_count,
        "weekend_manual_count": weekend_manual_count,
        "closing_period_count": closing_period_count,
        "closing_period_amount": round(closing_period_amount, 2),
    }


def _compute_benford_digits(records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Compute first-digit empirical distribution vs theoretical Benford's Law."""
    digit_counts: Dict[int, int] = {d: 0 for d in range(1, 10)}
    valid_count = 0
    for r in records:
        amt = float(r.get("montant") or 0.0)
        if amt <= 0.0:
            continue
        trimmed = f"{amt:.8f}".lstrip("0.")
        if trimmed and trimmed[0].isdigit() and trimmed[0] != "0":
            digit = int(trimmed[0])
            digit_counts[digit] += 1
            valid_count += 1

    result: List[Dict[str, Any]] = []
    for d in range(1, 10):
        expected_pct = float(np.log10(1.0 + 1.0 / d) * 100.0)
        actual_pct = (digit_counts[d] / valid_count * 100.0) if valid_count > 0 else 0.0
        result.append(
            {
                "digit": str(d),
                "actual_pct": round(actual_pct, 2),
                "expected_pct": round(expected_pct, 2),
                "deviation_pct": round(actual_pct - expected_pct, 2) if valid_count > 0 else 0.0,
                "count": digit_counts[d],
            }
        )
    return result


def _filter_and_paginate_alerts(
    page: int = 1,
    page_size: int = 25,
    criticite: Optional[str] = None,
    statut: Optional[str] = None,
    fournisseur: Optional[str] = None,
    search: Optional[str] = None,
    include_normal: bool = False,
    sort_by: str = "score_risque",
    sort_dir: str = "desc",
) -> Dict[str, Any]:
    rows = state.alerts_records
    if not include_normal:
        rows = [r for r in rows if r["is_alert"]]

    if criticite and criticite != "Toutes":
        rows = [r for r in rows if r["criticite"] == criticite]
    if statut and statut != "Tous":
        rows = [r for r in rows if r["statut_audit"] == statut]
    if fournisseur and fournisseur.strip():
        q_f = fournisseur.strip().lower()
        rows = [r for r in rows if q_f in r["fournisseur"].lower()]
    if search and search.strip():
        q = search.strip().lower()
        rows = [
            r
            for r in rows
            if (
                q in r["id_ecriture"].lower()
                or q in r["fournisseur"].lower()
                or q in r["operation"].lower()
                or q in r["utilisateur"].lower()
                or q in r["categorie"].lower()
                or any(q in ex.lower() for ex in r["explications"])
            )
        ]

    allowed_sort = {"score_risque", "score_ml", "score_regles", "montant", "date_saisie"}
    key_col = sort_by if sort_by in allowed_sort else "score_risque"
    reverse = sort_dir.lower() != "asc"
    rows = sorted(rows, key=lambda r: r[key_col], reverse=reverse)

    total = len(rows)
    total_pages = max(1, math.ceil(total / max(page_size, 1)))
    page_eff = max(1, min(page, total_pages))
    start = (page_eff - 1) * page_size
    items = rows[start : start + page_size]

    return {
        "items": items,
        "total": total,
        "page": page_eff,
        "page_size": page_size,
        "total_pages": total_pages,
    }


def _run_analysis_on_bytes(
    raw_bytes: bytes,
    filename: str,
    page: int,
    page_size: int,
    column_mapping: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    detector = _ensure_model_loaded()
    df, schema_info = _validate_and_prepare_csv(
        raw_bytes, filename, column_mapping=column_mapping
    )

    # Cold-start protection for external ERP scopes (< 5% recognized vendors)
    unique_vendors = set(df["fournisseur"].astype(str).unique())
    recognized_vendors = unique_vendors & detector.feature_extractor.known_vendors_
    recognized_ratio = len(recognized_vendors) / max(len(unique_vendors), 1)
    is_external_scope = recognized_ratio < 0.05
    recalibrated_p95 = (
        float(df["montant"].quantile(0.95))
        if (is_external_scope and len(df) >= 100)
        else None
    )

    scored_df = detector.score_dataframe(
        df,
        build_explanations=True,
        disable_new_vendor_rule=is_external_scope,
        external_amount_p95=recalibrated_p95,
    )

    external_scope_info = {
        "is_external_scope": bool(is_external_scope),
        "recognized_vendor_ratio_pct": round(recognized_ratio * 100.0, 2),
        "new_vendor_rule_disabled": bool(is_external_scope),
        "recalibrated_p95_eur": round(recalibrated_p95, 2)
        if recalibrated_p95 is not None
        else None,
    }

    # Lightweight drift check vs Train reference distribution (when >= 100 rows and non-external)
    if len(df) >= 100 and not is_external_scope:
        psi_val = detector.compute_batch_psi(
            scored_df["score_risque"].to_numpy(dtype=np.float64)
        )
        if psi_val < 0.10:
            dist_status = "stable"
        elif psi_val < 0.25:
            dist_status = "variation_moderee"
        else:
            dist_status = "variation_elevee"
        drift_info: Dict[str, Any] = {
            "distribution_status": dist_status,
            "psi": round(psi_val, 4),
            "evaluated": True,
        }
    else:
        drift_info = {
            "distribution_status": "non_applicable",
            "psi": None,
            "evaluated": False,
        }

    records = _build_session_records(scored_df)
    state.scored_df = scored_df
    state.alerts_records = records
    state.alert_index_by_uid = {r["alert_id"]: idx for idx, r in enumerate(records)}
    state.filename = filename
    state.schema_info = schema_info
    state.external_scope = external_scope_info
    state.drift_info = drift_info
    state.analyzed_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    summary = _compute_kpis_and_charts()
    state.session_id = save_session(
        DB_PATH,
        filename=filename,
        analyzed_at=state.analyzed_at,
        row_count=len(records),
        schema_info=schema_info,
        external_scope=external_scope_info,
        drift_info=drift_info,
        kpis=summary["kpis"],
        charts=summary["charts"],
        records=records,
    )
    paginated = _filter_and_paginate_alerts(page=page, page_size=page_size)
    return {
        "session_id": state.session_id,
        "filename": filename,
        "analyzed_at": state.analyzed_at,
        "schema_validation": schema_info,
        "external_scope": external_scope_info,
        "distribution_status": drift_info["distribution_status"],
        "drift_info": drift_info,
        "kpis": summary["kpis"],
        "charts": summary["charts"],
        "alerts": paginated,
    }


@app.get("/api/health")
def health() -> Dict[str, Any]:
    loaded = state.detector is not None
    return {
        "status": "ok" if loaded else "degraded",
        "model_loaded": loaded,
        "model_path": str(MODEL_PATH),
        "demo_csv_available": DEMO_CSV_PATH.exists(),
        "active_session_filename": state.filename,
        "active_session_rows": len(state.alerts_records),
    }


@app.get("/api/model-info")
def model_info() -> Dict[str, Any]:
    _ensure_model_loaded()
    if not state.evaluation_report and REPORT_PATH.exists():
        state.evaluation_report = json.loads(REPORT_PATH.read_text(encoding="utf-8"))
    return state.evaluation_report


@app.post("/api/analyze-csv")
async def analyze_csv(
    file: UploadFile = File(...),
    column_mapping: Optional[str] = Form(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=200),
) -> Dict[str, Any]:
    raw_bytes = await file.read()
    filename = file.filename or "upload.csv"
    parsed_mapping: Optional[Dict[str, str]] = None
    if column_mapping:
        try:
            loaded = json.loads(column_mapping)
            if isinstance(loaded, dict):
                parsed_mapping = {str(k): str(v) for k, v in loaded.items() if v}
        except json.JSONDecodeError as exc:
            raise HTTPException(
                status_code=400, detail=f"Format column_mapping JSON invalide : {exc}"
            ) from exc
    return _run_analysis_on_bytes(
        raw_bytes,
        filename=filename,
        page=page,
        page_size=page_size,
        column_mapping=parsed_mapping,
    )


@app.post("/api/analyze-demo")
def analyze_demo(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=200),
) -> Dict[str, Any]:
    if not DEMO_CSV_PATH.exists():
        raise HTTPException(
            status_code=404,
            detail="Fichier de démo introuvable (backend/data/bpi_demo_upload.csv).",
        )
    raw_bytes = DEMO_CSV_PATH.read_bytes()
    return _run_analysis_on_bytes(
        raw_bytes, filename="bpi_demo_upload.csv", page=page, page_size=page_size
    )


@app.get("/api/alerts")
def get_alerts(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=200),
    criticite: Optional[str] = Query(default=None),
    statut: Optional[str] = Query(default=None),
    fournisseur: Optional[str] = Query(default=None),
    search: Optional[str] = Query(default=None),
    include_normal: bool = Query(default=False),
    sort_by: str = Query(default="score_risque"),
    sort_dir: str = Query(default="desc"),
) -> Dict[str, Any]:
    if not state.alerts_records:
        return {
            "filename": None,
            "kpis": {},
            "charts": {},
            "alerts": {"items": [], "total": 0, "page": 1, "page_size": page_size, "total_pages": 1},
        }
    summary = _compute_kpis_and_charts()
    paginated = _filter_and_paginate_alerts(
        page=page,
        page_size=page_size,
        criticite=criticite,
        statut=statut,
        fournisseur=fournisseur,
        search=search,
        include_normal=include_normal,
        sort_by=sort_by,
        sort_dir=sort_dir,
    )
    return {
        "session_id": state.session_id,
        "filename": state.filename,
        "analyzed_at": state.analyzed_at,
        "schema_validation": state.schema_info,
        "external_scope": state.external_scope,
        "distribution_status": state.drift_info.get("distribution_status", "non_applicable"),
        "drift_info": state.drift_info,
        "kpis": summary["kpis"],
        "charts": summary["charts"],
        "alerts": paginated,
    }


def _apply_status_to_record(
    rec: Dict[str, Any],
    statut: AuditStatus,
    motif_fp: Optional[str],
    commentaire: Optional[str],
    now_iso: str,
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    old_statut = str(rec.get("statut_audit") or "À vérifier")
    rec["statut_audit"] = statut
    rec["motif_fp"] = motif_fp if statut == "Faux positif" else None
    rec["commentaire"] = (commentaire or "").strip()
    rec["date_qualification"] = now_iso
    if statut == "Faux positif":
        rec["etape_controle"] = "Boucle de rétroaction (FP qualifié)"
    elif statut == "Anomalie confirmée":
        rec["etape_controle"] = "Clôturé — Anomalie confirmée"
    else:
        rec["etape_controle"] = (
            "Investigation N2"
            if rec["criticite"] in ("Critique", "Élevé")
            else "Triage N1"
        )
    event = {
        "alert_id": rec["alert_id"],
        "id_ecriture": rec["id_ecriture"],
        "fournisseur": rec["fournisseur"],
        "montant": rec["montant"],
        "old_statut": old_statut,
        "new_statut": statut,
        "motif_fp": rec["motif_fp"],
        "commentaire": rec["commentaire"],
        "changed_at": now_iso,
    }
    return rec, event


def _commit_qualification_updates(
    matched_indices: List[int],
    statut: AuditStatus,
    motif_fp: Optional[str],
    commentaire: Optional[str],
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    updated_items: List[Dict[str, Any]] = []
    audit_events: List[Dict[str, Any]] = []
    for idx in matched_indices:
        updated_rec, ev = _apply_status_to_record(
            state.alerts_records[idx],
            statut=statut,
            motif_fp=motif_fp,
            commentaire=commentaire,
            now_iso=now_iso,
        )
        updated_items.append(updated_rec)
        audit_events.append(ev)

    summary = _compute_kpis_and_charts()
    if state.session_id is not None:
        persist_qualifications(
            DB_PATH,
            session_id=state.session_id,
            updated_records=updated_items,
            kpis=summary["kpis"],
            charts=summary["charts"],
        )
        log_audit_events(
            DB_PATH,
            session_id=state.session_id,
            events=audit_events,
        )
    return updated_items, summary


@app.get("/api/sessions")
def get_sessions() -> Dict[str, Any]:
    return {
        "sessions": list_sessions(DB_PATH),
        "active_session_id": state.session_id,
    }


@app.get("/api/sessions/compare")
def compare_sessions(
    base_id: int = Query(..., ge=1),
    target_id: Optional[int] = Query(default=None, ge=1),
) -> Dict[str, Any]:
    resolved_target = target_id if target_id is not None else state.session_id
    if resolved_target is None:
        raise HTTPException(status_code=404, detail="Aucune session cible active.")

    base = load_session_snapshot(DB_PATH, base_id)
    target = load_session_snapshot(DB_PATH, resolved_target)
    if base is None or target is None:
        raise HTTPException(status_code=404, detail="Session introuvable pour la comparaison.")

    base_kpis = base["kpis"]
    target_kpis = target["kpis"]
    base_benford = _compute_benford_digits(base["records"])
    target_benford = _compute_benford_digits(target["records"])
    base_max_dev = max((abs(d["deviation_pct"]) for d in base_benford), default=0.0)
    target_max_dev = max((abs(d["deviation_pct"]) for d in target_benford), default=0.0)

    base_high_vendors = {
        str(r["fournisseur"])
        for r in base["records"]
        if r.get("criticite") in ("Critique", "Élevé")
    }
    new_vendor_stats: Dict[str, Dict[str, Any]] = {}
    for r in target["records"]:
        if r.get("criticite") not in ("Critique", "Élevé"):
            continue
        v = str(r["fournisseur"])
        if v in base_high_vendors:
            continue
        if v not in new_vendor_stats:
            new_vendor_stats[v] = {
                "fournisseur": v,
                "nb_critiques_elevees": 0,
                "montant_risque": 0.0,
            }
        new_vendor_stats[v]["nb_critiques_elevees"] += 1
        new_vendor_stats[v]["montant_risque"] += float(r.get("montant") or 0.0)

    new_risky_vendors = sorted(
        [
            {
                "fournisseur": item["fournisseur"],
                "nb_critiques_elevees": item["nb_critiques_elevees"],
                "montant_risque": round(item["montant_risque"], 2),
            }
            for item in new_vendor_stats.values()
        ],
        key=lambda x: (x["nb_critiques_elevees"], x["montant_risque"]),
        reverse=True,
    )[:6]

    return {
        "base": {
            "session_id": base["session_id"],
            "filename": base["filename"],
            "total_ecritures": int(base_kpis.get("total_ecritures", 0)),
            "nb_critiques_elevees": int(base_kpis.get("nb_critiques_elevees", 0)),
            "montant_a_risque": float(base_kpis.get("montant_a_risque", 0.0)),
            "max_benford_deviation": round(base_max_dev, 2),
        },
        "target": {
            "session_id": target["session_id"],
            "filename": target["filename"],
            "total_ecritures": int(target_kpis.get("total_ecritures", 0)),
            "nb_critiques_elevees": int(target_kpis.get("nb_critiques_elevees", 0)),
            "montant_a_risque": float(target_kpis.get("montant_a_risque", 0.0)),
            "max_benford_deviation": round(target_max_dev, 2),
        },
        "deltas": {
            "ecritures": int(target_kpis.get("total_ecritures", 0)) - int(base_kpis.get("total_ecritures", 0)),
            "alertes_50": int(target_kpis.get("nb_critiques_elevees", 0)) - int(base_kpis.get("nb_critiques_elevees", 0)),
            "montant_a_risque": round(
                float(target_kpis.get("montant_a_risque", 0.0)) - float(base_kpis.get("montant_a_risque", 0.0)),
                2,
            ),
            "benford_max_pts": round(target_max_dev - base_max_dev, 2),
        },
        "new_risky_vendors": new_risky_vendors,
    }


@app.delete("/api/sessions/{session_id}")
def remove_saved_session(session_id: int) -> Dict[str, Any]:
    deleted = delete_session(DB_PATH, session_id)
    if not deleted:
        raise HTTPException(
            status_code=404, detail=f"Session {session_id} introuvable."
        )
    if state.session_id == session_id:
        _restore_persisted_session()
    return {
        "deleted_session_id": session_id,
        "active_session_id": state.session_id,
        "sessions": list_sessions(DB_PATH),
    }


@app.post("/api/sessions/{session_id}/activate")
def activate_saved_session(
    session_id: int,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=200),
) -> Dict[str, Any]:
    restored = activate_session(DB_PATH, session_id)
    if restored is None:
        raise HTTPException(
            status_code=404, detail=f"Session {session_id} introuvable."
        )
    _hydrate_state_from_session(restored)
    summary = _compute_kpis_and_charts()
    paginated = _filter_and_paginate_alerts(page=page, page_size=page_size)
    return {
        "session_id": state.session_id,
        "filename": state.filename,
        "analyzed_at": state.analyzed_at,
        "schema_validation": state.schema_info,
        "external_scope": state.external_scope,
        "distribution_status": state.drift_info.get("distribution_status", "non_applicable"),
        "drift_info": state.drift_info,
        "kpis": summary["kpis"],
        "charts": summary["charts"],
        "alerts": paginated,
    }


@app.get("/api/audit-trail")
def fetch_audit_trail(
    alert_id: Optional[str] = Query(default=None),
    limit: int = Query(default=30, ge=1, le=200),
) -> Dict[str, Any]:
    if state.session_id is None:
        return {"events": []}
    return {
        "events": get_audit_trail(
            DB_PATH,
            session_id=state.session_id,
            alert_id=alert_id,
            limit=limit,
        )
    }


@app.post("/api/alerts/bulk-status")
def bulk_update_alert_status(
    payload: BulkAlertStatusUpdateRequest,
) -> Dict[str, Any]:
    if not state.alerts_records:
        raise HTTPException(status_code=404, detail="Aucune session d'analyse active.")

    matched_indices: List[int] = []
    seen_indices: set = set()
    for uid in payload.alert_ids:
        if uid in state.alert_index_by_uid:
            idx = state.alert_index_by_uid[uid]
            if idx not in seen_indices:
                seen_indices.add(idx)
                matched_indices.append(idx)

    if not matched_indices:
        raise HTTPException(
            status_code=404, detail="Aucune des alertes sélectionnées n'existe dans la session active."
        )

    updated_items, summary = _commit_qualification_updates(
        matched_indices=matched_indices,
        statut=payload.statut,
        motif_fp=payload.motif_fp,
        commentaire=payload.commentaire,
    )
    return {
        "updated_count": len(updated_items),
        "updated_ids": [r["alert_id"] for r in updated_items],
        "kpis": summary["kpis"],
        "charts": summary["charts"],
    }


@app.patch("/api/alerts/{id_ecriture}/status")
def update_alert_status(
    id_ecriture: str, payload: AlertStatusUpdateRequest
) -> Dict[str, Any]:
    if not state.alerts_records:
        raise HTTPException(status_code=404, detail="Aucune session d'analyse active.")

    matched_indices: List[int] = []
    if id_ecriture in state.alert_index_by_uid:
        matched_indices = [state.alert_index_by_uid[id_ecriture]]
    else:
        matched_indices = [
            idx
            for idx, r in enumerate(state.alerts_records)
            if r["id_ecriture"] == id_ecriture
        ]

    if not matched_indices:
        raise HTTPException(
            status_code=404, detail=f"Alerte '{id_ecriture}' introuvable dans la session active."
        )

    updated_items, summary = _commit_qualification_updates(
        matched_indices=matched_indices,
        statut=payload.statut,
        motif_fp=payload.motif_fp,
        commentaire=payload.commentaire,
    )
    return {
        "updated": updated_items[0],
        "updated_count": len(updated_items),
        "kpis": summary["kpis"],
        "charts": summary["charts"],
    }


@app.get("/api/export-report")
def export_report(
    only_qualified: bool = Query(default=False),
    include_normal: bool = Query(default=False),
) -> StreamingResponse:
    if not state.alerts_records:
        raise HTTPException(
            status_code=404, detail="Aucune donnée analysée à exporter."
        )

    rows = state.alerts_records
    if not include_normal:
        rows = [r for r in rows if r["is_alert"]]
    if only_qualified:
        rows = [r for r in rows if r["statut_audit"] != "À vérifier"]

    export_cols = [
        "alert_id",
        "id_ecriture",
        "date_saisie",
        "fournisseur",
        "categorie",
        "type_doc",
        "operation",
        "utilisateur",
        "montant",
        "score_ml",
        "score_regles",
        "score_risque",
        "criticite",
        "is_closing_period",
        "statut_audit",
        "etape_controle",
        "motif_fp",
        "commentaire",
        "date_qualification",
        "regles_declenchees",
        "explications",
    ]
    flat_rows = []
    for r in rows:
        item = {k: r.get(k) for k in export_cols}
        item["regles_declenchees"] = " | ".join(r.get("regles_declenchees", []))
        item["explications"] = " | ".join(r.get("explications", []))
        flat_rows.append(item)

    df_out = pd.DataFrame(flat_rows, columns=export_cols)
    csv_buffer = io.StringIO()
    df_out.to_csv(csv_buffer, index=False)
    bom_bytes = ("\ufeff" + csv_buffer.getvalue()).encode("utf-8")

    return StreamingResponse(
        io.BytesIO(bom_bytes),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": 'attachment; filename="imsi07_rapport_audit.csv"'
        },
    )


def _display_status_fr(statut: str) -> str:
    return {
        "À vérifier": "À examiner",
        "Faux positif": "Écart justifié",
        "Anomalie confirmée": "Anomalie avérée",
    }.get(statut, statut)


@app.get("/api/export-xlsx")
def export_xlsx(
    only_qualified: bool = Query(default=False),
    include_normal: bool = Query(default=False),
) -> StreamingResponse:
    if not state.alerts_records:
        raise HTTPException(
            status_code=404, detail="Aucune donnée analysée à exporter."
        )

    summary = _compute_kpis_and_charts()
    kpis = summary["kpis"]
    charts = summary["charts"]
    checks = charts.get("accounting_checks", {})

    wb = Workbook()
    header_fill = PatternFill(start_color="09090B", end_color="09090B", fill_type="solid")
    header_font = Font(color="FFFFFF", bold=True, size=10)
    bold_font = Font(bold=True, size=10)

    ws_sum = wb.active
    ws_sum.title = "Synthèse"
    ws_sum.append(["AuditLedger — Rapport de contrôle comptable", state.filename or ""])
    ws_sum["A1"].font = Font(bold=True, size=12)
    ws_sum.append(["Date d'analyse (UTC)", state.analyzed_at or ""])
    ws_sum.append([])
    ws_sum.append(["Indicateur", "Valeur"])
    for cell in ws_sum[4]:
        cell.fill = header_fill
        cell.font = header_font

    kpi_rows = [
        ("Écritures analysées", kpis.get("total_ecritures", 0)),
        ("Alertes (indice >= 30)", kpis.get("nb_alertes", 0)),
        ("Alertes prioritaires (indice >= 50)", kpis.get("nb_critiques_elevees", 0)),
        ("Montant à risque (EUR)", kpis.get("montant_a_risque", 0.0)),
        ("Montant en attente (EUR)", kpis.get("montant_en_attente", 0.0)),
        ("Écritures qualifiées", kpis.get("nb_qualifiees", 0)),
        ("Anomalies avérées", kpis.get("nb_anomalies_confirmees", 0)),
        ("Écarts justifiés", kpis.get("nb_faux_positifs", 0)),
        ("Montants ronds >= 5 000 EUR", checks.get("round_amounts_count", 0)),
        ("Références répétées", checks.get("duplicate_refs_count", 0)),
        ("Saisies week-end (hors automate)", checks.get("weekend_manual_count", 0)),
        ("Écritures en période de clôture (20–31 déc.)", checks.get("closing_period_count", 0)),
    ]
    for label, val in kpi_rows:
        ws_sum.append([label, val])
        if isinstance(val, float):
            ws_sum.cell(row=ws_sum.max_row, column=2).number_format = '#,##0.00 "€"'

    ws_sum.append([])
    ws_sum.append(["Top fournisseurs à surveiller", "Alertes", "Crit. / Élev.", "Montant à risque (EUR)"])
    for cell in ws_sum[ws_sum.max_row]:
        cell.fill = header_fill
        cell.font = header_font
    for v in charts.get("top_vendors", []):
        ws_sum.append([v["fournisseur"], v["nb_alertes"], v["nb_critiques_elevees"], v["montant_risque"]])
        ws_sum.cell(row=ws_sum.max_row, column=4).number_format = '#,##0.00 "€"'

    ws_sum.column_dimensions["A"].width = 44
    ws_sum.column_dimensions["B"].width = 22
    ws_sum.column_dimensions["C"].width = 16
    ws_sum.column_dimensions["D"].width = 24

    ws_alerts = wb.create_sheet(title="Écritures en alerte")
    headers = [
        "Indice de risque",
        "Priorité",
        "Écriture",
        "Date UTC",
        "Fournisseur",
        "Montant (EUR)",
        "Écart comportemental",
        "Points de contrôle",
        "Clôture 20–31 déc.",
        "Statut",
        "Motif justifié",
        "Note d'audit",
        "Signaux relevés",
    ]
    ws_alerts.append(headers)
    for cell in ws_alerts[1]:
        cell.fill = header_fill
        cell.font = header_font

    rows = state.alerts_records
    if not include_normal:
        rows = [r for r in rows if r["is_alert"]]
    if only_qualified:
        rows = [r for r in rows if r["statut_audit"] != "À vérifier"]

    for r in rows:
        ws_alerts.append(
            [
                float(r["score_risque"]),
                r["criticite"],
                r["id_ecriture"],
                r["date_saisie"],
                r["fournisseur"],
                float(r["montant"]),
                float(r["score_ml"]),
                float(r["score_regles"]),
                "Oui" if r.get("is_closing_period") else "Non",
                _display_status_fr(str(r.get("statut_audit") or "À vérifier")),
                r.get("motif_fp") or "",
                r.get("commentaire") or "",
                " | ".join(r.get("explications", [])),
            ]
        )
        ws_alerts.cell(row=ws_alerts.max_row, column=1).font = bold_font
        ws_alerts.cell(row=ws_alerts.max_row, column=6).number_format = '#,##0.00 "€"'

    ws_alerts.freeze_panes = "A2"
    ws_alerts.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{max(ws_alerts.max_row, 1)}"
    col_widths = [16, 12, 20, 22, 18, 18, 20, 18, 18, 16, 24, 28, 60]
    for idx, width in enumerate(col_widths, start=1):
        ws_alerts.column_dimensions[get_column_letter(idx)].width = width

    out_stream = io.BytesIO()
    wb.save(out_stream)
    out_stream.seek(0)
    return StreamingResponse(
        out_stream,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": 'attachment; filename="auditledger_rapport.xlsx"'
        },
    )
