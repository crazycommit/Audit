"""Streaming preparation of BPI Challenge 2019 (.xes) into clean accounting CSVs.

Parses the ~700 MB XES XML log using constant-memory streaming
(`xml.etree.ElementTree.iterparse`), filters directly on accounting/payment
operations, normalizes timestamps to UTC, filters strictly positive amounts,
sorts chronologically by `date_saisie`, and produces:
  - `bpi_clean.csv`
  - `bpi_demo_upload.csv` (~3,000 rows drawn exclusively from the final Test split)
"""

from __future__ import annotations

import argparse
import csv
import json
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, Optional, Set, Tuple

import pandas as pd

MIN_VALID_TIMESTAMP_UTC = pd.Timestamp("2017-01-01T00:00:00Z")

TARGET_OPERATIONS: Set[str] = {
    "Record Invoice Receipt",
    "Clear Invoice",
    "Vendor creates invoice",
    "Record Subsequent Invoice",
}

ATTR_TAGS: Set[str] = {"string", "date", "float", "int", "boolean", "id"}

TRACE_ATTR_MAP: Dict[str, str] = {
    "concept:name": "id_ecriture",
    "Vendor": "fournisseur",
    "Spend area text": "categorie",
    "Document Type": "type_doc",
}

EVENT_ATTR_MAP: Dict[str, str] = {
    "concept:name": "operation",
    "time:timestamp": "date_saisie",
    "org:resource": "utilisateur",
    "Cumulative net worth (EUR)": "montant",
}

CSV_COLUMNS = [
    "id_ecriture",
    "fournisseur",
    "categorie",
    "type_doc",
    "operation",
    "date_saisie",
    "utilisateur",
    "montant",
]


def _strip_ns(tag: str) -> str:
    return tag.split("}", 1)[-1] if "}" in tag else tag


def resolve_default_xes_path() -> Path:
    """Locate BPI_Challenge_2019.xes relative to workspace layout."""
    script_dir = Path(__file__).resolve().parent  # .../imsi07-audit/backend/data
    candidates = [
        script_dir.parents[2] / "BPI_Challenge_2019.xes",  # workspace root
        script_dir.parents[1] / "BPI_Challenge_2019.xes",
        script_dir.parent / "BPI_Challenge_2019.xes",
        Path.cwd() / "BPI_Challenge_2019.xes",
    ]
    for path in candidates:
        if path.exists():
            return path
    return candidates[0]


def stream_xes_to_raw_csv(xes_path: Path, raw_csv_path: Path) -> Dict[str, int]:
    """Stream `<trace>` and `<event>` elements from `.xes` directly to a raw CSV."""
    if not xes_path.exists():
        raise FileNotFoundError(f"XES file not found: {xes_path}")

    trace_keys = set(TRACE_ATTR_MAP.keys())
    event_keys = set(EVENT_ATTR_MAP.keys())

    root: Optional[ET.Element] = None
    in_trace = False
    in_event = False
    trace_attrs: Dict[str, str] = {}
    event_attrs: Dict[str, str] = {}

    traces_seen = 0
    events_seen = 0
    rows_kept = 0

    raw_csv_path.parent.mkdir(parents=True, exist_ok=True)
    with raw_csv_path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(CSV_COLUMNS)

        context = ET.iterparse(str(xes_path), events=("start", "end"))
        for ev, elem in context:
            tag = _strip_ns(elem.tag)

            if ev == "start":
                if tag == "log" and root is None:
                    root = elem
                elif tag == "trace":
                    in_trace = True
                    in_event = False
                    trace_attrs = {}
                    traces_seen += 1
                elif tag == "event" and in_trace:
                    in_event = True
                    event_attrs = {}
                    events_seen += 1
                continue

            # ev == "end"
            if in_event and tag in ATTR_TAGS:
                key = elem.attrib.get("key")
                if key in event_keys:
                    event_attrs[key] = elem.attrib.get("value", "")
                elem.clear()
            elif in_trace and not in_event and tag in ATTR_TAGS:
                key = elem.attrib.get("key")
                if key in trace_keys:
                    trace_attrs[key] = elem.attrib.get("value", "")
                elem.clear()
            elif tag == "event":
                op = event_attrs.get("concept:name", "")
                if op in TARGET_OPERATIONS:
                    writer.writerow(
                        [
                            trace_attrs.get("concept:name", ""),
                            trace_attrs.get("Vendor", ""),
                            trace_attrs.get("Spend area text", ""),
                            trace_attrs.get("Document Type", ""),
                            op,
                            event_attrs.get("time:timestamp", ""),
                            event_attrs.get("org:resource", ""),
                            event_attrs.get("Cumulative net worth (EUR)", ""),
                        ]
                    )
                    rows_kept += 1
                in_event = False
                elem.clear()
            elif tag == "trace":
                in_trace = False
                elem.clear()
                if root is not None:
                    root.clear()
            elif tag == "global":
                elem.clear()
                if root is not None:
                    root.clear()

    return {
        "traces_seen": traces_seen,
        "events_seen": events_seen,
        "rows_kept_raw": rows_kept,
    }


def clean_and_sort_dataframe(raw_csv_path: Path) -> Tuple[pd.DataFrame, Dict[str, Any]]:
    """Clean types, normalize UTC timestamps, filter corrupted SAP dates & positive amounts, and sort."""
    df = pd.read_csv(
        raw_csv_path,
        dtype={
            "id_ecriture": "string",
            "fournisseur": "string",
            "categorie": "string",
            "type_doc": "string",
            "operation": "string",
            "date_saisie": "string",
            "utilisateur": "string",
        },
    )
    rows_raw = len(df)

    df["montant"] = pd.to_numeric(df["montant"], errors="coerce")
    df["date_saisie"] = pd.to_datetime(
        df["date_saisie"], utc=True, format="ISO8601", errors="coerce"
    )

    invalid_core = df["date_saisie"].isna() | df["montant"].isna() | df["id_ecriture"].isna() | df["operation"].isna()
    dropped_invalid_core = int(invalid_core.sum())
    df = df[~invalid_core].copy()

    non_positive_amt = df["montant"] <= 0.0
    dropped_non_positive_amount = int(non_positive_amt.sum())
    df = df[~non_positive_amt].copy()

    # Filter out corrupted legacy SAP timestamps (< 2017-01-01, e.g. 1948, 1993, 2001, 2008)
    corrupted_pre_2017_mask = df["date_saisie"] < MIN_VALID_TIMESTAMP_UTC
    corrupted_pre_2017_years = (
        df.loc[corrupted_pre_2017_mask, "date_saisie"]
        .dt.year.value_counts()
        .sort_index()
        .to_dict()
    )
    dropped_corrupted_pre_2017 = int(corrupted_pre_2017_mask.sum())
    df = df[~corrupted_pre_2017_mask].copy()

    for col in ["fournisseur", "categorie", "type_doc", "utilisateur"]:
        df[col] = df[col].fillna("UNKNOWN").astype(str).str.strip()
        df.loc[df[col] == "", col] = "UNKNOWN"

    df["id_ecriture"] = df["id_ecriture"].astype(str).str.strip()
    df["operation"] = df["operation"].astype(str).str.strip()
    df["montant"] = df["montant"].astype(float).round(2)

    # Deterministic chronological sort (zero leakage ordering)
    df = df.sort_values(
        by=["date_saisie", "id_ecriture", "operation"],
        kind="mergesort",
    ).reset_index(drop=True)

    df["date_saisie"] = df["date_saisie"].dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    quality_stats: Dict[str, Any] = {
        "rows_after_operation_filter": int(rows_raw),
        "dropped_invalid_core": dropped_invalid_core,
        "dropped_non_positive_amount": dropped_non_positive_amount,
        "dropped_corrupted_pre_2017": dropped_corrupted_pre_2017,
        "corrupted_pre_2017_years": {str(k): int(v) for k, v in corrupted_pre_2017_years.items()},
        "clean_rows_retained": int(len(df)),
        "clean_date_min": str(df["date_saisie"].iloc[0]),
        "clean_date_max": str(df["date_saisie"].iloc[-1]),
    }
    return df[CSV_COLUMNS], quality_stats


def build_demo_slice_from_test(
    df: pd.DataFrame,
    demo_size: int = 3000,
    train_ratio: float = 0.70,
    val_ratio: float = 0.15,
) -> pd.DataFrame:
    """Extract a contiguous chronological demo CSV strictly from the final Test split.

    Selects the contiguous Test window maximizing temporal coverage (distinct
    days and hours) so charts and 48h duplicate windows behave realistically,
    without inspecting any model scores or vendor outcomes.
    """
    n = len(df)
    val_end = int(round(n * (train_ratio + val_ratio)))
    test_df = df.iloc[val_end:].reset_index(drop=True)
    if len(test_df) == 0:
        raise ValueError("Test split is empty; cannot extract demo upload CSV.")

    take = min(demo_size, len(test_df))
    if len(test_df) <= take:
        return test_df

    dt = pd.to_datetime(test_df["date_saisie"], utc=True)
    best_start = 0
    best_score = -1
    step = max(1, (len(test_df) - take) // 30)
    for start in range(0, len(test_df) - take + 1, step):
        dt_slice = dt.iloc[start : start + take]
        coverage_score = dt_slice.dt.date.nunique() * 24 + dt_slice.dt.hour.nunique()
        if coverage_score > best_score:
            best_score = coverage_score
            best_start = start

    return test_df.iloc[best_start : best_start + take].reset_index(drop=True)


def prepare_bpi(
    xes_path: Path,
    output_dir: Path,
    demo_size: int = 3000,
    train_ratio: float = 0.70,
    val_ratio: float = 0.15,
    from_clean: bool = False,
) -> None:
    t0 = time.time()
    output_dir.mkdir(parents=True, exist_ok=True)
    raw_tmp = output_dir / "_bpi_raw_tmp.csv"
    clean_csv = output_dir / "bpi_clean.csv"
    demo_csv = output_dir / "bpi_demo_upload.csv"

    quality_path = output_dir / "data_quality_report.json"

    if from_clean and clean_csv.exists():
        print(f"[prepare_bpi] Reading existing clean CSV: {clean_csv}")
        df = pd.read_csv(clean_csv)
        dt_check = pd.to_datetime(df["date_saisie"], utc=True, format="ISO8601", errors="coerce")
        pre2017_mask = dt_check < MIN_VALID_TIMESTAMP_UTC
        dropped_pre = int(pre2017_mask.sum())
        if dropped_pre > 0:
            df = df[~pre2017_mask].reset_index(drop=True)
            df.to_csv(clean_csv, index=False)
        quality_report: Dict[str, Any] = {
            "source_xes": str(xes_path),
            "clean_rows_retained": int(len(df)),
            "dropped_corrupted_pre_2017_on_reclean": dropped_pre,
            "clean_date_min": str(df["date_saisie"].iloc[0]),
            "clean_date_max": str(df["date_saisie"].iloc[-1]),
        }
    else:
        print(f"[prepare_bpi] Streaming XES from: {xes_path}")
        stats = stream_xes_to_raw_csv(xes_path, raw_tmp)
        print(
            f"[prepare_bpi] Parsed {stats['traces_seen']:,} traces, "
            f"{stats['events_seen']:,} events -> {stats['rows_kept_raw']:,} accounting rows "
            f"in {time.time() - t0:.2f}s"
        )

        print("[prepare_bpi] Cleaning, normalizing UTC timestamps, filtering <2017 & montant <= 0, sorting...")
        df, quality_stats = clean_and_sort_dataframe(raw_tmp)
        raw_tmp.unlink(missing_ok=True)
        df.to_csv(clean_csv, index=False)
        quality_report = {
            "source_xes": str(xes_path),
            **stats,
            **quality_stats,
        }
        quality_path.write_text(
            json.dumps(quality_report, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        print(
            f"[prepare_bpi] Data quality: dropped {quality_stats['dropped_corrupted_pre_2017']} corrupted timestamps (< 2017: {quality_stats['corrupted_pre_2017_years']}), "
            f"{quality_stats['dropped_non_positive_amount']} non-positive amounts -> {quality_path}"
        )

    demo_df = build_demo_slice_from_test(
        df, demo_size=demo_size, train_ratio=train_ratio, val_ratio=val_ratio
    )
    demo_df.to_csv(demo_csv, index=False)

    n = len(df)
    train_end = int(round(n * train_ratio))
    val_end = int(round(n * (train_ratio + val_ratio)))
    print(f"[prepare_bpi] Clean rows: {n:,} -> {clean_csv}")
    print(
        f"[prepare_bpi] Date span: {df['date_saisie'].iloc[0]} .. {df['date_saisie'].iloc[-1]}"
    )
    print(
        f"[prepare_bpi] Temporal boundaries: "
        f"Train[0:{train_end}] ({df['date_saisie'].iloc[0]}..{df['date_saisie'].iloc[train_end-1]}), "
        f"Val[{train_end}:{val_end}] ({df['date_saisie'].iloc[train_end]}..{df['date_saisie'].iloc[val_end-1]}), "
        f"Test[{val_end}:{n}] ({df['date_saisie'].iloc[val_end]}..{df['date_saisie'].iloc[-1]})"
    )
    print(
        f"[prepare_bpi] Demo upload CSV ({len(demo_df):,} rows from Test): "
        f"{demo_df['date_saisie'].iloc[0]} .. {demo_df['date_saisie'].iloc[-1]} -> {demo_csv}"
    )
    print(f"[prepare_bpi] Done in {time.time() - t0:.2f}s")


def main() -> None:
    default_out = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(description="Prepare BPI Challenge 2019 XES data.")
    parser.add_argument("--xes", type=Path, default=resolve_default_xes_path())
    parser.add_argument("--output-dir", type=Path, default=default_out)
    parser.add_argument("--demo-size", type=int, default=3000)
    parser.add_argument("--from-clean", action="store_true")
    args = parser.parse_args()

    prepare_bpi(
        xes_path=args.xes,
        output_dir=args.output_dir,
        demo_size=args.demo_size,
        from_clean=args.from_clean,
    )


if __name__ == "__main__":
    main()
