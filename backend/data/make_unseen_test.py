"""Generate an unseen 5,000-row Test batch excluding bpi_demo_upload.csv."""

from __future__ import annotations

import argparse
from pathlib import Path

import pandas as pd


def make_unseen_test(
    clean_csv: Path,
    demo_csv: Path,
    output_csv: Path,
    size: int = 5000,
    train_ratio: float = 0.70,
    val_ratio: float = 0.15,
) -> Path:
    df = pd.read_csv(clean_csv)
    df = df.sort_values(
        by=["date_saisie", "id_ecriture", "operation"], kind="mergesort"
    ).reset_index(drop=True)

    n = len(df)
    val_end = int(round(n * (train_ratio + val_ratio)))
    test_df = df.iloc[val_end:].reset_index(drop=True)

    if demo_csv.exists():
        demo_df = pd.read_csv(demo_csv)
        demo_keys = set(
            zip(
                demo_df["id_ecriture"].astype(str),
                demo_df["operation"].astype(str),
                demo_df["date_saisie"].astype(str),
                pd.to_numeric(demo_df["montant"], errors="coerce").round(2),
            )
        )
        test_keys = list(
            zip(
                test_df["id_ecriture"].astype(str),
                test_df["operation"].astype(str),
                test_df["date_saisie"].astype(str),
                pd.to_numeric(test_df["montant"], errors="coerce").round(2),
            )
        )
        keep_mask = [k not in demo_keys for k in test_keys]
        unseen_pool = test_df.loc[keep_mask].reset_index(drop=True)
    else:
        unseen_pool = test_df

    if len(unseen_pool) < size:
        raise ValueError(
            f"Not enough unseen Test rows ({len(unseen_pool)}) to extract {size} rows."
        )

    # Pick a contiguous multi-day chronological block in the unseen Test pool
    # that does not straddle the excluded demo window (if demo was in the middle)
    dt = pd.to_datetime(unseen_pool["date_saisie"], utc=True)
    best_start = 0
    best_score = -1
    step = max(1, (len(unseen_pool) - size) // 40)

    for start in range(0, len(unseen_pool) - size + 1, step):
        sl = dt.iloc[start : start + size]
        # Avoid jumping across the removed demo gap (> 3 days gap inside contiguous block)
        max_gap_hours = sl.diff().dt.total_seconds().max() / 3600.0 if len(sl) > 1 else 0.0
        if pd.notna(max_gap_hours) and max_gap_hours > 96.0:
            continue
        score = sl.dt.date.nunique() * 24 + sl.dt.hour.nunique()
        if score > best_score:
            best_score = score
            best_start = start

    unseen_5k = unseen_pool.iloc[best_start : best_start + size].reset_index(drop=True)
    output_csv.parent.mkdir(parents=True, exist_ok=True)
    unseen_5k.to_csv(output_csv, index=False)

    print(
        f"[make_unseen_test] Generated {len(unseen_5k):,} unseen Test rows -> {output_csv}"
    )
    print(
        f"[make_unseen_test] Date span: {unseen_5k['date_saisie'].iloc[0]} .. {unseen_5k['date_saisie'].iloc[-1]}"
    )
    print(
        f"[make_unseen_test] Overlap with demo CSV: "
        f"{sum(k in demo_keys for k in zip(unseen_5k['id_ecriture'].astype(str), unseen_5k['operation'].astype(str), unseen_5k['date_saisie'].astype(str), pd.to_numeric(unseen_5k['montant']).round(2))) if demo_csv.exists() else 0}"
    )
    return output_csv


def main() -> None:
    data_dir = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(
        description="Generate 5,000-row unseen Test CSV excluding bpi_demo_upload.csv."
    )
    parser.add_argument("--clean-csv", type=Path, default=data_dir / "bpi_clean.csv")
    parser.add_argument("--demo-csv", type=Path, default=data_dir / "bpi_demo_upload.csv")
    parser.add_argument("--output-csv", type=Path, default=data_dir / "bpi_unseen_5k.csv")
    parser.add_argument("--size", type=int, default=5000)
    args = parser.parse_args()

    make_unseen_test(
        clean_csv=args.clean_csv,
        demo_csv=args.demo_csv,
        output_csv=args.output_csv,
        size=args.size,
    )


if __name__ == "__main__":
    main()
