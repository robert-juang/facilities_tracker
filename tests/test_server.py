from __future__ import annotations

import importlib
import sys
from pathlib import Path

import pandas as pd
from fastapi.testclient import TestClient


PROJECT_ROOT = Path(__file__).resolve().parents[1]
APP_PATH = PROJECT_ROOT / "app"
if str(APP_PATH) not in sys.path:
    sys.path.insert(0, str(APP_PATH))

server = importlib.import_module("server")


def test_trust_api_caps_scores_and_normalizes_weak_label(monkeypatch):
    trust_df = pd.DataFrame(
        [
            {
                "unique_id": "facility-1",
                "name": "City Hospital",
                "organization_type": "Hospital",
                "facilityTypeId": "general",
                "address_city": "Bengaluru",
                "address_stateOrRegion": "Karnataka",
                "address_zipOrPostcode": "560001",
                "capability": "icu",
                "trust_signal": "weak or suspicious evidence",
                "score": 12,
                "evidence_count": 4,
                "strong_evidence_count": 0,
                "weak_evidence_count": 3,
                "suspicious_evidence_count": 1,
                "trust_explanation": "Needs review.",
            }
        ]
    )
    monkeypatch.setattr(server, "load_data", lambda: (trust_df, pd.DataFrame(columns=server.EVIDENCE_COLUMNS)))

    response = TestClient(server.app).get("/api/trust")

    assert response.status_code == 200
    assert response.json()[0]["score"] == 6
    assert response.json()[0]["trust_signal"] == "weak evidence"


def test_trust_api_uses_local_fallback_when_sql_is_not_configured(monkeypatch):
    trust_df = pd.DataFrame(
        [
            {
                "unique_id": "facility-1",
                "name": "Local Hospital",
                "capability": "icu",
                "trust_signal": "partial evidence",
                "score": 3,
            }
        ]
    )
    monkeypatch.delenv("DATABRICKS_HOST", raising=False)
    monkeypatch.delenv("DATABRICKS_HTTP_PATH", raising=False)
    monkeypatch.delenv("TRUST_DESK_WAREHOUSE_ID", raising=False)
    monkeypatch.setattr(server, "_local_fallback", lambda: (trust_df, pd.DataFrame(columns=server.EVIDENCE_COLUMNS)))

    response = TestClient(server.app).get("/api/trust")

    assert response.status_code == 200
    assert response.json()[0]["name"] == "Local Hospital"


def test_evidence_api_filters_by_facility_and_capability(monkeypatch):
    evidence_df = pd.DataFrame(
        [
            {
                "unique_id": "facility-1",
                "capability": "icu",
                "source_field": "equipment",
                "matched_text": "Ventilator support",
                "match_strength": "strong",
                "evidence_reason": "critical care equipment or specialty",
                "score": 3,
            },
            {
                "unique_id": "facility-1",
                "capability": "maternity",
                "source_field": "description",
                "matched_text": "Maternity ward",
                "match_strength": "strong",
                "evidence_reason": "maternity or obstetrics term",
                "score": 3,
            },
        ]
    )
    monkeypatch.setattr(server, "load_data", lambda: (pd.DataFrame(columns=server.TRUST_COLUMNS), evidence_df))

    response = TestClient(server.app).get("/api/evidence", params={"unique_id": "facility-1", "capability": "icu"})

    assert response.status_code == 200
    assert [row["capability"] for row in response.json()] == ["icu"]
    assert response.json()[0]["relevant_evidence_items"] == ["Ventilator"]
    assert response.json()[0]["relevant_evidence_labels"] == ["ICU Availability"]
    assert response.json()[0]["relevant_evidence_source"] == "rule_terms"


def test_evidence_api_uses_databricks_model_for_relevant_items(monkeypatch):
    calls: list[str] = []
    evidence_df = pd.DataFrame(
        [
            {
                "unique_id": "facility-1",
                "capability": "icu",
                "source_field": "equipment",
                "matched_text": "Ventilator support, intensive care monitors, and unrelated text",
                "match_strength": "strong",
                "evidence_reason": "critical care equipment",
                "score": 3,
            }
        ]
    )

    def fake_query(sql_text: str) -> pd.DataFrame:
        calls.append(sql_text)
        return pd.DataFrame(
            [
                {
                    "request_index": 0,
                    "relevant_evidence_items": "ICU Availability::Ventilator support | Monitoring Capacity::intensive care monitors | Bad::not in source",
                }
            ]
        )

    monkeypatch.setenv("TRUST_DESK_CHAT_MODEL_ENDPOINT", "databricks-meta-llama-3-3-70b-instruct")
    monkeypatch.setattr(server, "_query", fake_query)
    monkeypatch.setattr(server, "load_data", lambda: (pd.DataFrame(columns=server.TRUST_COLUMNS), evidence_df))

    response = TestClient(server.app).get("/api/evidence", params={"unique_id": "facility-1", "capability": "icu"})

    assert response.status_code == 200
    assert "ai_query" in calls[0]
    body = response.json()[0]
    assert body["relevant_evidence_source"] == "databricks_ai"
    assert body["relevant_evidence_items"] == ["Ventilator support", "intensive care monitors"]
    assert body["relevant_evidence_labels"] == ["ICU Availability", "Monitoring Capacity"]


def test_evidence_item_parser_removes_duplicate_and_contained_items():
    items = server._parse_evidence_items(
        "Ventilator | ventilator | Ventilator support | intensive care monitors",
        "Ventilator support and intensive care monitors",
    )

    assert items == ["Ventilator support", "intensive care monitors"]


def test_evidence_label_parser_keeps_labels_separate_from_exact_phrases():
    items, labels = server._parse_evidence_labels(
        "ICU Availability::Operates 16 operation theatres",
        "Hospital operates 16 operation theatres with advanced equipment.",
        "icu",
    )

    assert items == ["operates 16 operation theatres"]
    assert labels == ["ICU Availability"]


def test_evidence_relevance_deduplicates_rows_before_llm(monkeypatch):
    calls: list[str] = []
    evidence_df = pd.DataFrame(
        [
            {
                "unique_id": "facility-1",
                "capability": "icu",
                "source_field": "equipment",
                "matched_text": "Ventilator support",
                "match_strength": "strong",
                "score": 3,
            },
            {
                "unique_id": "facility-1",
                "capability": "icu",
                "source_field": "equipment",
                "matched_text": " Ventilator   support ",
                "match_strength": "strong",
                "score": 3,
            },
        ]
    )

    def fake_query(sql_text: str) -> pd.DataFrame:
        calls.append(sql_text)
        values_clause = sql_text.split("SELECT * FROM VALUES", 1)[1].split(")", 1)[0]
        assert "(0," in values_clause
        assert "(1," not in values_clause
        return pd.DataFrame([{"request_index": 0, "relevant_evidence_items": "ICU Availability::Ventilator support"}])

    monkeypatch.setenv("TRUST_DESK_CHAT_MODEL_ENDPOINT", "databricks-meta-llama-3-3-70b-instruct")
    monkeypatch.setattr(server, "_query", fake_query)

    prepared = server._apply_evidence_relevance(evidence_df)

    assert len(calls) == 1
    assert prepared["relevant_evidence_source"].tolist() == ["databricks_ai", "databricks_ai"]
    assert prepared["relevant_evidence_items"].tolist() == [["Ventilator support"], ["Ventilator support"]]
    assert prepared["relevant_evidence_labels"].tolist() == [["ICU Availability"], ["ICU Availability"]]


def test_evidence_relevance_deduplicates_entities_before_llm(monkeypatch):
    calls: list[str] = []
    evidence_df = pd.DataFrame(
        [
            {
                "unique_id": "facility-1",
                "capability": "icu",
                "source_field": "specialties",
                "matched_text": '["internalMedicine", "internalMedicine", "criticalCareMedicine", "criticalCareMedicine"]',
                "match_strength": "strong",
                "score": 3,
            }
        ]
    )

    def fake_query(sql_text: str) -> pd.DataFrame:
        calls.append(sql_text)
        assert sql_text.count("internalMedicine") == 1
        assert sql_text.count("criticalCareMedicine") == 1
        return pd.DataFrame([{"request_index": 0, "relevant_evidence_items": "ICU Availability::criticalCareMedicine"}])

    monkeypatch.setenv("TRUST_DESK_CHAT_MODEL_ENDPOINT", "databricks-meta-llama-3-3-70b-instruct")
    monkeypatch.setattr(server, "_query", fake_query)

    prepared = server._apply_evidence_relevance(evidence_df)

    assert len(calls) == 1
    assert prepared.loc[0, "matched_text"] == "internalMedicine, criticalCareMedicine"


def test_evidence_api_provides_highlight_item_when_rules_do_not_match(monkeypatch):
    evidence_df = pd.DataFrame(
        [
            {
                "unique_id": "facility-1",
                "capability": "icu",
                "source_field": "description",
                "matched_text": "Advanced monitoring beds are available",
                "match_strength": "weak",
                "evidence_reason": "manual evidence",
                "score": 1,
            }
        ]
    )
    monkeypatch.delenv("TRUST_DESK_CHAT_MODEL_ENDPOINT", raising=False)
    monkeypatch.setattr(server, "load_data", lambda: (pd.DataFrame(columns=server.TRUST_COLUMNS), evidence_df))

    response = TestClient(server.app).get("/api/evidence", params={"unique_id": "facility-1", "capability": "icu"})

    assert response.status_code == 200
    assert response.json()[0]["relevant_evidence_items"] == ["Advanced monitoring beds are"]
    assert response.json()[0]["relevant_evidence_labels"] == ["ICU Evidence"]


def test_chat_api_answers_from_loaded_results(monkeypatch):
    trust_df = pd.DataFrame(
        [
            {
                "unique_id": "facility-1",
                "name": "City Hospital",
                "address_city": "Bengaluru",
                "address_stateOrRegion": "Karnataka",
                "capability": "icu",
                "trust_signal": "strong evidence",
                "score": 6,
                "evidence_count": 1,
                "trust_explanation": "Found strong ICU evidence.",
            }
        ]
    )
    evidence_df = pd.DataFrame(
        [
            {
                "unique_id": "facility-1",
                "capability": "icu",
                "source_field": "equipment",
                "matched_text": "Ventilator support and intensive care monitors",
                "match_strength": "strong",
                "evidence_reason": "critical care equipment",
                "score": 3,
            }
        ]
    )
    monkeypatch.delenv("TRUST_DESK_CHAT_MODEL_ENDPOINT", raising=False)
    monkeypatch.setattr(server, "load_data", lambda: (trust_df, evidence_df))

    response = TestClient(server.app).post(
        "/api/chat",
        json={"question": "Why is City Hospital good for ICU?", "selected_facility_id": "facility-1", "selected_capability": "icu"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["source"] == "result_summary"
    assert "City Hospital" in body["answer"]
    assert "Ventilator support" in body["answer"]
    assert len(body["answer"].split()) <= 50


def test_chat_api_uses_configured_databricks_model(monkeypatch):
    calls: list[str] = []
    trust_df = pd.DataFrame(
        [
            {
                "unique_id": "facility-1",
                "name": "City Hospital",
                "capability": "icu",
                "trust_signal": "strong evidence",
                "score": 6,
                "evidence_count": 1,
            }
        ]
    )
    evidence_df = pd.DataFrame(
        [
            {
                "unique_id": "facility-1",
                "capability": "icu",
                "source_field": "equipment",
                "matched_text": "Ventilator support",
                "match_strength": "strong",
                "score": 3,
            }
        ]
    )

    def fake_query(sql_text: str) -> pd.DataFrame:
        calls.append(sql_text)
        return pd.DataFrame([{"answer": " ".join(["City Hospital has strong ICU evidence from ventilator support."] * 30)}])

    monkeypatch.setenv("TRUST_DESK_CHAT_MODEL_ENDPOINT", "databricks-meta-llama-3-3-70b-instruct")
    monkeypatch.setattr(server, "load_data", lambda: (trust_df, evidence_df))
    monkeypatch.setattr(server, "_query", fake_query)

    response = TestClient(server.app).post("/api/chat", json={"question": "Explain the ICU result."})

    assert response.status_code == 200
    body = response.json()
    assert body["source"] == "databricks_ai"
    assert len(body["answer"].split()) <= 50
    assert "ai_query" in calls[0]
    assert "databricks-meta-llama-3-3-70b-instruct" in calls[0]
    assert "50 words" in calls[0]


def test_trust_api_includes_evidence_search_text(monkeypatch):
    trust_df = pd.DataFrame(
        [
            {
                "unique_id": "facility-1",
                "name": "City Hospital",
                "capability": "icu",
                "trust_signal": "partial evidence",
                "score": 3,
            }
        ]
    )
    evidence_df = pd.DataFrame(
        [
            {
                "unique_id": "facility-1",
                "capability": "icu",
                "source_field": "equipment",
                "matched_text": "Ventilator support",
                "evidence_reason": "critical care equipment or specialty",
                "score": 3,
            }
        ]
    )
    monkeypatch.setattr(server, "load_data", lambda: (trust_df, evidence_df))

    response = TestClient(server.app).get("/api/trust")

    assert response.status_code == 200
    assert "equipment Ventilator support" in response.json()[0]["search_text"]


def test_trust_api_reason_lists_contributing_evidence_columns(monkeypatch):
    trust_df = pd.DataFrame(
        [
            {
                "unique_id": "facility-1",
                "name": "City Hospital",
                "capability": "icu",
                "trust_signal": "partial evidence",
                "score": 3,
            }
        ]
    )
    evidence_df = pd.DataFrame(
        [
            {
                "unique_id": "facility-1",
                "capability": "icu",
                "source_field": "equipment",
                "matched_text": "Ventilator support",
                "evidence_reason": "critical care equipment or specialty",
                "match_strength": "strong",
                "score": 3,
            }
        ]
    )
    monkeypatch.setattr(server, "load_data", lambda: (trust_df, evidence_df))

    response = TestClient(server.app).get("/api/trust")

    assert response.status_code == 200
    assert response.json()[0]["reason"] == "equipment"


def test_trust_api_reason_lists_checked_columns_when_no_evidence_exists(monkeypatch):
    trust_df = pd.DataFrame(
        [
            {
                "unique_id": "facility-1",
                "name": "City Hospital",
                "capability": "oncology",
                "trust_signal": "no claim",
                "score": 0,
                "reason": None,
            }
        ]
    )
    monkeypatch.setattr(server, "load_data", lambda: (trust_df, pd.DataFrame(columns=server.EVIDENCE_COLUMNS)))

    response = TestClient(server.app).get("/api/trust")

    assert response.status_code == 200
    row = response.json()[0]
    assert "capability" in row["reason"]
    assert "specialties" in row["reason"]
    assert "equipment" in row["reason"]


def test_sql_query_path_is_used_when_configured(monkeypatch):
    calls: list[str] = []

    def fake_query(sql_text: str) -> pd.DataFrame:
        calls.append(sql_text)
        if sql_text.startswith("DESCRIBE TABLE") and "facilities" in sql_text:
            return pd.DataFrame(
                {
                    "col_name": [
                        "unique_id",
                        "name",
                        "organization_type",
                        "facilityTypeId",
                        "address_city",
                        "address_stateOrRegion",
                        "address_zipOrPostcode",
                        "equipment",
                    ]
                }
            )
        if sql_text.startswith("DESCRIBE TABLE") and "india_post_pincode_directory" in sql_text:
            return pd.DataFrame({"col_name": ["pincode", "district", "state"]})
        if sql_text.startswith("DESCRIBE TABLE") and "nfhs_5_district_health_indicators" in sql_text:
            return pd.DataFrame({"col_name": ["district", "state", "institutional_births"]})
        if "india_post_pincode_directory" in sql_text:
            return pd.DataFrame(
                [
                    {
                        "pincode": "560001",
                        "district": "Bengaluru Urban",
                        "state": "Karnataka",
                    }
                ]
            )
        if "nfhs_5_district_health_indicators" in sql_text:
            return pd.DataFrame(
                [
                    {
                        "district": "Bengaluru Urban",
                        "state": "Karnataka",
                        "institutional_births": 95,
                    }
                ]
            )
        return pd.DataFrame(
            [
                {
                    "unique_id": "facility-1",
                    "name": "City Hospital",
                    "organization_type": "Hospital",
                    "facilityTypeId": "general",
                    "address_city": "Bengaluru",
                    "address_stateOrRegion": "Karnataka",
                    "address_zipOrPostcode": "560001",
                    "equipment": "Ventilator support",
                }
            ]
        )

    monkeypatch.setenv("DATABRICKS_HOST", "https://example.cloud.databricks.com")
    monkeypatch.setenv("DATABRICKS_HTTP_PATH", "/sql/1.0/warehouses/abc")
    monkeypatch.setenv("DATABRICKS_TOKEN", "token")
    monkeypatch.setattr(server, "_query", fake_query)

    trust_df, evidence_df = server.load_data()

    assert not trust_df.empty
    assert not evidence_df.empty
    assert len(calls) == 6
    assert calls[0].startswith("DESCRIBE TABLE")
    assert "SELECT" in calls[1]
    assert "facilities" in calls[1]
    assert "institutional_births" not in calls[-1]
    assert trust_df.loc[trust_df["capability"] == "icu", "score"].iloc[0] == 3


def test_unity_catalog_lookup_joins_do_not_duplicate_capability_rows(monkeypatch):
    def fake_query(sql_text: str) -> pd.DataFrame:
        if sql_text.startswith("DESCRIBE TABLE") and "facilities" in sql_text:
            return pd.DataFrame(
                {
                    "col_name": [
                        "unique_id",
                        "name",
                        "address_stateOrRegion",
                        "address_zipOrPostcode",
                        "equipment",
                    ]
                }
            )
        if sql_text.startswith("DESCRIBE TABLE") and "india_post_pincode_directory" in sql_text:
            return pd.DataFrame({"col_name": ["pincode", "district", "state"]})
        if sql_text.startswith("DESCRIBE TABLE") and "nfhs_5_district_health_indicators" in sql_text:
            return pd.DataFrame({"col_name": ["district", "state"]})
        if "india_post_pincode_directory" in sql_text:
            return pd.DataFrame(
                [
                    {"pincode": "560001", "district": "Bengaluru Urban", "state": "Karnataka"},
                    {"pincode": "560001", "district": "Bengaluru Urban", "state": "Karnataka"},
                ]
            )
        if "nfhs_5_district_health_indicators" in sql_text:
            return pd.DataFrame(
                [
                    {"district": "Bengaluru Urban", "state": "Karnataka"},
                    {"district": "Bengaluru Urban", "state": "Karnataka"},
                ]
            )
        return pd.DataFrame(
            [
                {
                    "unique_id": "facility-1",
                    "name": "City Hospital",
                    "address_stateOrRegion": "Karnataka",
                    "address_zipOrPostcode": "560001",
                    "equipment": "Ventilator support",
                }
            ]
        )

    monkeypatch.setenv("DATABRICKS_HOST", "https://example.cloud.databricks.com")
    monkeypatch.setenv("DATABRICKS_HTTP_PATH", "/sql/1.0/warehouses/abc")
    monkeypatch.setattr(server, "_query", fake_query)

    trust_df, evidence_df = server.load_data()

    assert len(trust_df[trust_df["unique_id"].eq("facility-1") & trust_df["capability"].eq("icu")]) == 1
    assert len(trust_df) == len(server.TRACKED_CAPABILITIES)
    assert len(evidence_df.drop_duplicates()) == len(evidence_df)


def test_build_trust_filters_facility_names_longer_than_60_characters():
    malformed_ajanta_name = (
        "and accountability in equal measures and is providing assisted reproduction techniques of International "
        "standards within the reach of every individual. Dr. Anil Khanna has also established Ajanta Hospital"
    )
    trust_df, evidence_df = server._build_trust_from_facilities(
        pd.DataFrame(
            [
                {
                    "unique_id": "facility-1",
                    "name": "City Hospital",
                    "equipment": "Ventilator support",
                },
                {
                    "unique_id": "facility-2",
                    "name": "A" * 61,
                    "equipment": "Ventilator support",
                },
                {
                    "unique_id": "facility-3",
                    "name": malformed_ajanta_name,
                    "equipment": "Ventilator support",
                },
            ]
        )
    )

    assert set(trust_df["unique_id"]) == {"facility-1"}
    assert set(evidence_df["unique_id"]) == {"facility-1"}


def test_build_trust_exposes_valid_facility_coordinates():
    trust_df, _ = server._build_trust_from_facilities(
        pd.DataFrame(
            [
                {
                    "unique_id": "facility-1",
                    "name": "City Hospital",
                    "facility_latitude": "12.9716",
                    "facility_longitude": "77.5946",
                    "equipment": "Ventilator support",
                }
            ]
        )
    )

    icu_row = trust_df.loc[trust_df["capability"] == "icu"].iloc[0]
    assert icu_row["latitude"] == 12.9716
    assert icu_row["longitude"] == 77.5946


def test_projected_facility_query_adds_geospatial_point_projection(monkeypatch):
    calls: list[str] = []

    def fake_query(sql_text: str) -> pd.DataFrame:
        calls.append(sql_text)
        if sql_text.startswith("DESCRIBE TABLE"):
            return pd.DataFrame({"col_name": ["unique_id", "name", "latitude", "longitude", "equipment"]})
        return pd.DataFrame(
            [
                {
                    "unique_id": "facility-1",
                    "name": "City Hospital",
                    "latitude": 12.9716,
                    "longitude": 77.5946,
                    "map_geojson": '{"type":"Point","coordinates":[77.5946,12.9716]}',
                    "equipment": "Ventilator support",
                }
            ]
        )

    monkeypatch.setattr(server, "_query", fake_query)

    facilities = server._load_projected_table("catalog.schema.facilities", server.FACILITY_SOURCE_COLUMNS, limit=10)

    assert "ST_Point(CAST(`longitude` AS DOUBLE), CAST(`latitude` AS DOUBLE))" in calls[1]
    assert "AS map_geojson" in calls[1]
    assert facilities.loc[0, "map_geojson"].startswith('{"type":"Point"')


def test_sql_query_path_does_not_require_pat_when_sdk_auth_is_available(monkeypatch):
    calls: list[str] = []

    def fake_query(sql_text: str) -> pd.DataFrame:
        calls.append(sql_text)
        if sql_text.startswith("DESCRIBE TABLE"):
            return pd.DataFrame({"col_name": []})
        return pd.DataFrame(columns=server.TRUST_COLUMNS)

    monkeypatch.setenv("DATABRICKS_HOST", "https://example.cloud.databricks.com")
    monkeypatch.setenv("DATABRICKS_HTTP_PATH", "/sql/1.0/warehouses/abc")
    monkeypatch.delenv("DATABRICKS_TOKEN", raising=False)
    monkeypatch.delenv("DATABRICKS_CLIENT_ID", raising=False)
    monkeypatch.delenv("DATABRICKS_CLIENT_SECRET", raising=False)
    monkeypatch.setattr(server, "_query", fake_query)

    server.load_data()

    assert len(calls) == 3


def test_status_api_reports_sql_configuration_without_secrets(monkeypatch):
    monkeypatch.setenv("DATABRICKS_HOST", "https://example.cloud.databricks.com")
    monkeypatch.setenv("DATABRICKS_HTTP_PATH", "/sql/1.0/warehouses/abc")
    monkeypatch.setenv("DATABRICKS_TOKEN", "secret-token")
    monkeypatch.setenv("TRUST_DESK_SHOW_DEBUG_STATUS", "false")
    monkeypatch.setenv("TRUST_DESK_SHOW_DEBUG_ON_EMPTY", "false")

    response = TestClient(server.app).get("/api/status")

    assert response.status_code == 200
    body = response.json()
    assert body["sql_configured"] is True
    assert body["using_token_auth"] is True
    assert body["show_debug_status"] is False
    assert body["show_debug_on_empty"] is False
    assert body["tables"]["table"].endswith(".`facilities`")
    assert "secret-token" not in str(body)


def test_sql_query_failure_is_not_masked_by_local_fallback(monkeypatch):
    monkeypatch.setenv("DATABRICKS_HOST", "https://example.cloud.databricks.com")
    monkeypatch.setenv("DATABRICKS_HTTP_PATH", "/sql/1.0/warehouses/abc")
    monkeypatch.setenv("DATABRICKS_TOKEN", "token")
    monkeypatch.setattr(server, "_query", lambda _: (_ for _ in ()).throw(RuntimeError("warehouse failed")))
    monkeypatch.setattr(server, "_local_fallback", lambda: (_ for _ in ()).throw(AssertionError("should not fallback")))

    response = TestClient(server.app).get("/api/trust")

    assert response.status_code == 503
    assert "warehouse failed" in response.json()["detail"]
