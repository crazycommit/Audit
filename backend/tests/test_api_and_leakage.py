"""Pytest verification suite for zero data leakage, hybrid engine, and FastAPI endpoints."""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import main
from engine.features import AccountingFeatureExtractor
from engine.model import HybridAnomalyDetector
from engine.rules import AccountingRuleEngine
from main import app


@pytest.fixture(autouse=True)
def isolate_sqlite_db(tmp_path, monkeypatch):
    """Ensure tests use an isolated temporary SQLite DB and clean AppState."""
    test_db = tmp_path / "test_audit_sessions.db"
    monkeypatch.setattr(main, "DB_PATH", test_db)
    main.state.session_id = None
    main.state.scored_df = None
    main.state.alerts_records = []
    main.state.alert_index_by_uid = {}
    main.state.filename = None
    main.state.schema_info = {}
    main.state.external_scope = {}
    main.state.drift_info = {}
    main.state.analyzed_at = None
    yield


def _sample_df(rows):
    return pd.DataFrame(rows)


def test_feature_extractor_zero_leakage_and_cold_start():
    train = _sample_df(
        [
            {
                "id_ecriture": "PO1_001",
                "fournisseur": "V_KNOWN",
                "categorie": "CAPEX",
                "type_doc": "Standard PO",
                "operation": "Record Invoice Receipt",
                "date_saisie": "2018-01-10T10:00:00Z",
                "utilisateur": "user_001",
                "montant": 100.0,
            },
            {
                "id_ecriture": "PO2_001",
                "fournisseur": "V_KNOWN",
                "categorie": "CAPEX",
                "type_doc": "Standard PO",
                "operation": "Clear Invoice",
                "date_saisie": "2018-01-11T11:00:00Z",
                "utilisateur": "user_002",
                "montant": 200.0,
            },
            {
                "id_ecriture": "PO3_001",
                "fournisseur": "V_KNOWN2",
                "categorie": "IT",
                "type_doc": "EC PO",
                "operation": "Vendor creates invoice",
                "date_saisie": "2018-01-12T22:59:00Z",
                "utilisateur": "NONE",
                "montant": 300.0,
            },
        ]
    )

    fe = AccountingFeatureExtractor().fit(train)
    mean_before = dict(fe.vendor_mean_map_)
    median_before = fe.global_amount_median_

    # Batch containing huge unseen values must NEVER alter fitted Train stats
    unseen = _sample_df(
        [
            {
                "id_ecriture": "PO9_001",
                "fournisseur": "V_BRAND_NEW",
                "categorie": "UNKNOWN_CAT",
                "type_doc": "EC PO",
                "operation": "Record Invoice Receipt",
                "date_saisie": "2019-02-01T23:30:00Z",
                "utilisateur": "user_999",
                "montant": 50000.0,
            }
        ]
    )
    X_scaled, raw = fe.transform_with_details(unseen)
    assert X_scaled.shape == (1, len(fe.feature_names_))
    assert fe.vendor_mean_map_ == mean_before
    assert fe.global_amount_median_ == median_before
    assert raw["is_new_vendor"].iloc[0] == 1.0
    assert raw["is_new_user"].iloc[0] == 1.0
    assert raw["vendor_freq"].iloc[0] == 0.0
    assert np.isclose(raw["vendor_rel_diff"].iloc[0], 50.0)


def test_rule_engine_all_four_rules_and_batch_exclusion():
    train = _sample_df(
        [
            {
                "id_ecriture": f"TR_{i}",
                "fournisseur": "V1",
                "categorie": "CAPEX",
                "type_doc": "PO",
                "operation": "Record Invoice Receipt",
                "date_saisie": "2018-01-05T10:00:00Z",
                "utilisateur": "user_001",
                "montant": float(100 * (i + 1)),
            }
            for i in range(20)
        ]
    )
    rules = AccountingRuleEngine().fit(train)

    test = _sample_df(
        [
            # 0: Normal baseline
            {
                "id_ecriture": "A1_001",
                "fournisseur": "V1",
                "categorie": "CAPEX",
                "type_doc": "PO",
                "operation": "Record Invoice Receipt",
                "date_saisie": "2019-01-02T10:00:00Z",
                "utilisateur": "user_001",
                "montant": 9850.0,  # Rule 3 split threshold
            },
            # 1: Duplicate of row 0 within 4h on different PO
            {
                "id_ecriture": "A2_001",
                "fournisseur": "V1",
                "categorie": "CAPEX",
                "type_doc": "PO",
                "operation": "Record Invoice Receipt",
                "date_saisie": "2019-01-02T14:00:00Z",
                "utilisateur": "user_001",
                "montant": 9850.0,
            },
            # 2: Batch user off-hours should NOT trigger human off-hours rule
            {
                "id_ecriture": "A3_001",
                "fournisseur": "V1",
                "categorie": "CAPEX",
                "type_doc": "PO",
                "operation": "Clear Invoice",
                "date_saisie": "2019-01-03T02:00:00Z",
                "utilisateur": "batch_00",
                "montant": 500.0,
            },
            # 3: Human off-hours + New vendor > P95
            {
                "id_ecriture": "A4_001",
                "fournisseur": "V_NEW",
                "categorie": "CAPEX",
                "type_doc": "PO",
                "operation": "Record Invoice Receipt",
                "date_saisie": "2019-01-05T22:15:00Z",  # Saturday 22:15 UTC
                "utilisateur": "user_002",
                "montant": 15000.0,
            },
        ]
    )
    out = rules.evaluate(test)
    assert bool(out["rule_split_threshold"].iloc[0]) is True
    assert bool(out["rule_duplicate_48h"].iloc[1]) is True
    assert bool(out["rule_off_hours_human"].iloc[2]) is False
    assert bool(out["rule_off_hours_human"].iloc[3]) is True
    assert bool(out["rule_new_vendor_high"].iloc[3]) is True


def test_user_timezone_habits_materiality_cap_and_closing_badge():
    # Train user_asia works 03h-06h UTC (>=20 entries); user_eu works 09h-16h UTC (>=20 entries)
    train_rows = []
    for i in range(25):
        train_rows.append(
            {
                "id_ecriture": f"AS_{i}",
                "fournisseur": "V1",
                "categorie": "CAPEX",
                "type_doc": "PO",
                "operation": "Record Invoice Receipt",
                "date_saisie": f"2018-03-{(i % 20) + 1:02d}T0{3 + (i % 4)}:15:00Z",
                "utilisateur": "user_asia",
                "montant": 1200.0 + i * 10,
            }
        )
        train_rows.append(
            {
                "id_ecriture": f"EU_{i}",
                "fournisseur": "V1",
                "categorie": "CAPEX",
                "type_doc": "PO",
                "operation": "Record Invoice Receipt",
                "date_saisie": f"2018-04-{(i % 20) + 1:02d}T{9 + (i % 7):02d}:15:00Z",
                "utilisateur": "user_eu",
                "montant": 1200.0 + i * 10,
            }
        )
    train_df = _sample_df(train_rows)
    det = HybridAnomalyDetector(n_estimators=50, max_samples=32, random_state=42).fit(train_df)

    test_df = _sample_df(
        [
            # 0: user_asia at 04:00 UTC -> inside [03, 06] habit -> NOT off-hours
            {
                "id_ecriture": "T_ASIA_OK",
                "fournisseur": "V1",
                "categorie": "CAPEX",
                "type_doc": "PO",
                "operation": "Record Invoice Receipt",
                "date_saisie": "2018-12-24T04:00:00Z",
                "utilisateur": "user_asia",
                "montant": 1300.0,
            },
            # 1: user_eu at 04:00 UTC -> outside [09, 15] habit -> off-hours + closing period badge
            {
                "id_ecriture": "T_EU_OUT",
                "fournisseur": "V1",
                "categorie": "CAPEX",
                "type_doc": "PO",
                "operation": "Record Invoice Receipt",
                "date_saisie": "2018-12-24T04:00:00Z",
                "utilisateur": "user_eu",
                "montant": 1300.0,
            },
            # 2 & 3: Micro duplicate (< 500 EUR) must be capped <= 49.9 (never Critique/Eleve)
            {
                "id_ecriture": "PO1001_00010",
                "fournisseur": "V_NEW_TINY",
                "categorie": "CAPEX",
                "type_doc": "PO",
                "operation": "Record Invoice Receipt",
                "date_saisie": "2018-12-24T23:00:00Z",
                "utilisateur": "user_eu",
                "montant": 155.0,
            },
            {
                "id_ecriture": "PO1002_00010",
                "fournisseur": "V_NEW_TINY",
                "categorie": "CAPEX",
                "type_doc": "PO",
                "operation": "Record Invoice Receipt",
                "date_saisie": "2018-12-24T23:30:00Z",
                "utilisateur": "user_eu",
                "montant": 155.0,
            },
        ]
    )
    scored = det.score_dataframe(test_df)
    assert bool(scored["rule_off_hours_human"].iloc[0]) is False
    assert bool(scored["rule_off_hours_human"].iloc[1]) is True
    assert bool(scored["is_closing_period"].iloc[1]) is True
    # Micro amount < 500 EUR capped strictly below 50.0 (max Modere)
    assert bool(scored["rule_duplicate_48h"].iloc[3]) is True
    assert float(scored["score_risque"].iloc[3]) <= 49.9
    assert scored["criticite"].iloc[3] in ("Normal", "Modéré")


def test_fastapi_end_to_end_demo_patch_export():
    with TestClient(app) as client:
        h = client.get("/api/health")
        assert h.status_code == 200
        h_json = h.json()
        assert h_json["model_loaded"] is True
        assert h_json["demo_csv_available"] is True

        info = client.get("/api/model-info")
        assert info.status_code == 200
        info_json = info.json()
        assert "stability_train_val_test" in info_json
        assert "test_benchmark" in info_json

        # Bad CSV rejected cleanly
        bad = client.post(
            "/api/analyze-csv",
            files={"file": ("bad.csv", b"col1,col2\n1,2\n", "text/csv")},
        )
        assert bad.status_code == 400

        # Analyze demo slice
        demo = client.post("/api/analyze-demo?page=1&page_size=10")
        assert demo.status_code == 200
        d_json = demo.json()
        assert d_json["kpis"]["total_ecritures"] == 3000
        assert d_json["kpis"]["nb_alertes"] > 0
        assert len(d_json["alerts"]["items"]) == 10

        first_alert = d_json["alerts"]["items"][0]
        uid = first_alert["alert_id"]
        assert d_json["kpis"]["montant_en_attente"] == d_json["kpis"]["montant_a_risque"]

        # Verify no new-vendor alert repeats "vs moyenne" or duplicates threshold
        for item in d_json["alerts"]["items"]:
            if any("Nouveau fournisseur" in ex for ex in item["explications"]):
                assert not any("vs moyenne" in ex for ex in item["explications"])
                assert sum(1 for ex in item["explications"] if "seuil de référence" in ex) <= 1

        # Qualify as False Positive
        patch = client.patch(
            f"/api/alerts/{uid}/status",
            json={
                "statut": "Faux positif",
                "motif_fp": "Commande récurrente",
                "commentaire": "Contrat annuel validé.",
            },
        )
        assert patch.status_code == 200
        p_json = patch.json()
        assert p_json["updated"]["statut_audit"] == "Faux positif"
        assert p_json["kpis"]["nb_faux_positifs"] >= 1
        assert round(
            p_json["kpis"]["montant_a_risque"]
            - p_json["kpis"]["montant_justifie"]
            - p_json["kpis"]["montant_avere"],
            2,
        ) == p_json["kpis"]["montant_en_attente"]
        assert any(
            x["motif"] == "Commande récurrente" for x in p_json["charts"]["fp_by_reason"]
        )

        # Export CSV report
        exp = client.get("/api/export-report")
        assert exp.status_code == 200
        assert "text/csv" in exp.headers["content-type"]
        assert "Commande récurrente" in exp.text


def test_external_csv_mapping_and_cold_start_protection():
    # External ERP CSV with semicolon delimiter, custom columns, DD/MM/YYYY dates,
    # European amounts, missing utilisateur/operation, and 120 brand-new vendors (<5% recognized)
    lines = ["Ref_Piece;Date_Compta;Tiers;Montant_TTC"]
    for i in range(120):
        amt = f"{1000 + i * 250},50 €"
        day = (i % 25) + 1
        lines.append(f"EXT_{i:04d};{day:02d}/03/2025;EXT_SUPPLIER_{i:03d};{amt}")
    csv_bytes = "\n".join(lines).encode("utf-8")

    mapping = {
        "id_ecriture": "Ref_Piece",
        "date_saisie": "Date_Compta",
        "fournisseur": "Tiers",
        "montant": "Montant_TTC",
        "utilisateur": "__DEFAULT__",
        "operation": "__DEFAULT__",
        "categorie": "__DEFAULT__",
    }

    with TestClient(app) as client:
        res = client.post(
            "/api/analyze-csv?page=1&page_size=50",
            files={"file": ("grand_livre_externe.csv", csv_bytes, "text/csv")},
            data={"column_mapping": json.dumps(mapping)},
        )
        assert res.status_code == 200
        body = res.json()
        assert body["kpis"]["total_ecritures"] == 120
        assert body["external_scope"]["is_external_scope"] is True
        assert body["external_scope"]["new_vendor_rule_disabled"] is True
        assert body["external_scope"]["recognized_vendor_ratio_pct"] == 0.0
        assert body["external_scope"]["recalibrated_p95_eur"] is not None
        assert body["distribution_status"] == "non_applicable"
        assert body["drift_info"]["evaluated"] is False

        # Verify defaults filled & new-vendor / human off-hours rules not triggered
        all_rows = client.get("/api/alerts?page=1&page_size=200&include_normal=true").json()
        for item in all_rows["alerts"]["items"]:
            assert item["utilisateur"] == "Non renseigné"
            assert item["operation"] == "Écriture comptable"
            assert item["rule_new_vendor_high"] is False
            assert item["rule_off_hours_human"] is False


def test_unseen_5k_csv_disjoint_from_demo_and_scores_cleanly():
    demo_path = BACKEND_DIR / "data" / "bpi_demo_upload.csv"
    unseen_path = BACKEND_DIR / "data" / "bpi_unseen_5k.csv"
    assert unseen_path.exists()

    demo_df = pd.read_csv(demo_path)
    unseen_df = pd.read_csv(unseen_path)
    assert len(unseen_df) == 5000

    demo_keys = set(
        zip(
            demo_df["id_ecriture"].astype(str),
            demo_df["operation"].astype(str),
            demo_df["date_saisie"].astype(str),
            demo_df["montant"].round(2),
        )
    )
    unseen_keys = set(
        zip(
            unseen_df["id_ecriture"].astype(str),
            unseen_df["operation"].astype(str),
            unseen_df["date_saisie"].astype(str),
            unseen_df["montant"].round(2),
        )
    )
    assert len(demo_keys & unseen_keys) == 0

    with TestClient(app) as client:
        res = client.post(
            "/api/analyze-csv?page=1&page_size=25",
            files={"file": ("bpi_unseen_5k.csv", unseen_path.read_bytes(), "text/csv")},
        )
        assert res.status_code == 200
        body = res.json()
        assert body["kpis"]["total_ecritures"] == 5000
        assert body["external_scope"]["is_external_scope"] is False
        assert body["distribution_status"] in ("stable", "variation_moderee", "variation_elevee")
        assert body["drift_info"]["evaluated"] is True


def test_sqlite_persistence_across_restarts():
    with TestClient(app) as client1:
        demo = client1.post("/api/analyze-demo?page=1&page_size=10")
        assert demo.status_code == 200
        d_json = demo.json()
        uid = d_json["alerts"]["items"][0]["alert_id"]
        assert d_json["distribution_status"] in ("stable", "variation_moderee", "variation_elevee")

        patch = client1.patch(
            f"/api/alerts/{uid}/status",
            json={
                "statut": "Faux positif",
                "motif_fp": "Opération de clôture",
                "commentaire": "Justificatif archivé avant redémarrage.",
            },
        )
        assert patch.status_code == 200

    # Simulate process restart by wiping in-memory state completely
    main.state.session_id = None
    main.state.alerts_records = []
    main.state.alert_index_by_uid = {}
    main.state.filename = None
    main.state.drift_info = {}

    # New TestClient runs FastAPI lifespan -> restores latest SQLite session
    with TestClient(app) as client2:
        h = client2.get("/api/health").json()
        assert h["active_session_filename"] == "bpi_demo_upload.csv"
        assert h["active_session_rows"] == 3000

        restored = client2.get("/api/alerts?page=1&page_size=10").json()
        assert restored["filename"] == "bpi_demo_upload.csv"
        assert restored["kpis"]["nb_faux_positifs"] == 1
        assert restored["distribution_status"] in ("stable", "variation_moderee", "variation_elevee")
        matched = [a for a in restored["alerts"]["items"] if a["alert_id"] == uid]
        assert len(matched) == 1
        assert matched[0]["statut_audit"] == "Faux positif"
        assert matched[0]["motif_fp"] == "Opération de clôture"
        assert matched[0]["commentaire"] == "Justificatif archivé avant redémarrage."


def test_batch_drift_non_applicable_on_small_or_external():
    small_csv = (
        "id_ecriture,fournisseur,categorie,type_doc,operation,date_saisie,utilisateur,montant\n"
        "SM_1,V1,CAT,PO,Record Invoice Receipt,2018-12-24T10:00:00Z,user_001,1500.0\n"
    ).encode("utf-8")
    with TestClient(app) as client:
        res = client.post(
            "/api/analyze-csv",
            files={"file": ("small.csv", small_csv, "text/csv")},
        )
        assert res.status_code == 200
        body = res.json()
        assert body["distribution_status"] == "non_applicable"
        assert body["drift_info"]["evaluated"] is False


def test_critique_synergy_boost_respects_materiality():
    det = HybridAnomalyDetector(n_estimators=50, max_samples=32, random_state=42)
    det.is_fitted_ = True
    # High ML (85) + high-severity rule (58) >= 500 EUR should boost above 75 Critique
    fin_mat, syn_mat, cap_mat = det._compute_final_scores(
        np.array([85.0]), np.array([58.0]), np.array([25000.0])
    )
    assert syn_mat[0] >= 10.0
    assert cap_mat[0] == False  # noqa: E712
    assert fin_mat[0] >= 75.0

    # Same high ML + rule on < 500 EUR must still respect 49.9 materiality cap
    fin_micro, _, cap_micro = det._compute_final_scores(
        np.array([85.0]), np.array([58.0]), np.array([150.0])
    )
    assert cap_micro[0] == True  # noqa: E712
    assert fin_micro[0] <= 49.9


def test_session_history_switch_bulk_triage_and_benford():
    from main import app

    csv_batch_1 = (
        "id_ecriture,fournisseur,categorie,type_doc,operation,date_saisie,utilisateur,montant\n"
        "S1_A,NEW_B1_V1,CAT,PO,Record Invoice Receipt,2018-12-24T02:30:00Z,user_b1,9850.0\n"
        "S1_B,NEW_B1_V2,CAT,PO,Record Invoice Receipt,2018-12-24T02:35:00Z,user_b1,19750.0\n"
        "S1_C,NEW_B1_V3,CAT,PO,Record Invoice Receipt,2018-12-24T10:00:00Z,user_b1,420.0\n"
    ).encode("utf-8")

    csv_batch_2 = (
        "id_ecriture,fournisseur,categorie,type_doc,operation,date_saisie,utilisateur,montant\n"
        "S2_A,NEW_B2_V1,CAT,PO,Record Invoice Receipt,2018-11-12T22:15:00Z,user_b2,29900.0\n"
        "S2_B,NEW_B2_V2,CAT,PO,Record Invoice Receipt,2018-11-12T10:15:00Z,user_b2,3500.0\n"
    ).encode("utf-8")

    with TestClient(app) as client:
        r1 = client.post(
            "/api/analyze-csv?include_normal=true",
            files={"file": ("lot_un.csv", csv_batch_1, "text/csv")},
        )
        assert r1.status_code == 200
        b1 = r1.json()
        sid1 = b1["session_id"]
        assert sid1 is not None
        benford = b1["charts"]["benford_digits"]
        assert len(benford) == 9
        assert abs(sum(d["actual_pct"] for d in benford) - 100.0) < 0.2

        alerts_1 = client.get("/api/alerts?include_normal=true").json()["alerts"]["items"]
        target_ids = [a["alert_id"] for a in alerts_1[:2]]
        assert len(target_ids) == 2

        bulk_res = client.post(
            "/api/alerts/bulk-status",
            json={
                "alert_ids": target_ids,
                "statut": "Faux positif",
                "motif_fp": "Opération de clôture",
                "commentaire": "Validé en revue groupée",
            },
        )
        assert bulk_res.status_code == 200
        assert bulk_res.json()["updated_count"] == 2

        r2 = client.post(
            "/api/analyze-csv",
            files={"file": ("lot_deux.csv", csv_batch_2, "text/csv")},
        )
        assert r2.status_code == 200
        sid2 = r2.json()["session_id"]
        assert sid2 != sid1

        sess_res = client.get("/api/sessions")
        assert sess_res.status_code == 200
        sess_body = sess_res.json()
        assert sess_body["active_session_id"] == sid2
        sessions_by_id = {s["session_id"]: s for s in sess_body["sessions"]}
        assert sid1 in sessions_by_id and sid2 in sessions_by_id
        assert sessions_by_id[sid1]["filename"] == "lot_un.csv"

        act_res = client.post(f"/api/sessions/{sid1}/activate")
        assert act_res.status_code == 200
        act_body = act_res.json()
        assert act_body["session_id"] == sid1
        assert act_body["filename"] == "lot_un.csv"

        restored_items = client.get("/api/alerts?include_normal=true").json()["alerts"]["items"]
        restored_map = {item["alert_id"]: item for item in restored_items}
        for uid in target_ids:
            assert restored_map[uid]["statut_audit"] == "Faux positif"
            assert restored_map[uid]["motif_fp"] == "Opération de clôture"

        missing_res = client.post("/api/sessions/999999/activate")
        assert missing_res.status_code == 404


def test_audit_trail_accounting_checks_compare_delete_and_xlsx():
    from openpyxl import load_workbook
    from main import app

    csv_base = (
        "id_ecriture,fournisseur,categorie,type_doc,operation,date_saisie,utilisateur,montant\n"
        "DUP_REF,V_BASE_1,CAT,PO,Record Invoice Receipt,2018-12-22T10:00:00Z,user_wk,10000.0\n"
        "DUP_REF,V_BASE_1,CAT,PO,Record Invoice Receipt,2018-12-22T11:00:00Z,user_wk,10000.0\n"
        "NOR_1,V_BASE_2,CAT,PO,Record Invoice Receipt,2018-12-10T10:00:00Z,user_ok,250.0\n"
    ).encode("utf-8")

    csv_target = (
        "id_ecriture,fournisseur,categorie,type_doc,operation,date_saisie,utilisateur,montant\n"
        "TGT_1,V_NEW_HIGH,CAT,PO,Record Invoice Receipt,2018-12-24T02:30:00Z,user_tg,35000.0\n"
        "TGT_2,V_NEW_HIGH,CAT,PO,Record Invoice Receipt,2018-12-24T02:32:00Z,user_tg,35000.0\n"
        "TGT_3,V_BASE_2,CAT,PO,Record Invoice Receipt,2018-12-11T10:00:00Z,user_ok,410.0\n"
        "TGT_4,V_BASE_2,CAT,PO,Record Invoice Receipt,2018-12-12T10:00:00Z,user_ok,520.0\n"
    ).encode("utf-8")

    with TestClient(app) as client:
        r_base = client.post(
            "/api/analyze-csv",
            files={"file": ("base_q3.csv", csv_base, "text/csv")},
        )
        assert r_base.status_code == 200
        b_json = r_base.json()
        sid_base = b_json["session_id"]
        checks = b_json["charts"]["accounting_checks"]
        assert checks["round_amounts_count"] == 2
        assert checks["duplicate_refs_count"] == 1
        assert checks["weekend_manual_count"] == 2
        assert checks["closing_period_count"] == 2

        base_items = client.get("/api/alerts?include_normal=true").json()["alerts"]["items"]
        target_uid = base_items[0]["alert_id"]

        p1 = client.patch(
            f"/api/alerts/{target_uid}/status",
            json={"statut": "Anomalie confirmée", "commentaire": "Première passe"},
        )
        assert p1.status_code == 200
        p2 = client.patch(
            f"/api/alerts/{target_uid}/status",
            json={
                "statut": "Faux positif",
                "motif_fp": "Achat exceptionnel validé",
                "commentaire": "Pièce justificative reçue",
            },
        )
        assert p2.status_code == 200

        trail = client.get(f"/api/audit-trail?alert_id={target_uid}").json()["events"]
        assert len(trail) == 2
        assert trail[0]["old_statut"] == "Anomalie confirmée"
        assert trail[0]["new_statut"] == "Faux positif"
        assert trail[1]["old_statut"] == "À vérifier"
        assert trail[1]["new_statut"] == "Anomalie confirmée"

        r_target = client.post(
            "/api/analyze-csv",
            files={"file": ("target_q4.csv", csv_target, "text/csv")},
        )
        assert r_target.status_code == 200
        sid_target = r_target.json()["session_id"]

        cmp_res = client.get(f"/api/sessions/compare?base_id={sid_base}")
        assert cmp_res.status_code == 200
        cmp_body = cmp_res.json()
        assert cmp_body["base"]["session_id"] == sid_base
        assert cmp_body["target"]["session_id"] == sid_target
        assert cmp_body["deltas"]["ecritures"] == 1
        assert any(v["fournisseur"] == "V_NEW_HIGH" for v in cmp_body["new_risky_vendors"])

        xlsx_res = client.get("/api/export-xlsx")
        assert xlsx_res.status_code == 200
        assert xlsx_res.content[:2] == b"PK"
        wb = load_workbook(io.BytesIO(xlsx_res.content))
        assert "Synthèse" in wb.sheetnames
        assert "Écritures en alerte" in wb.sheetnames
        ws_alerts = wb["Écritures en alerte"]
        header_row = [c.value for c in ws_alerts[1]]
        assert "Écart comportemental" in header_row
        assert not any("ML" in str(h) for h in header_row)

        del_res = client.delete(f"/api/sessions/{sid_target}")
        assert del_res.status_code == 200
        del_body = del_res.json()
        assert del_body["active_session_id"] == sid_base
        assert all(s["session_id"] != sid_target for s in del_body["sessions"])
