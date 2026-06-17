from __future__ import annotations

import math
import logging
import os
import re
import sys
import time
from pathlib import Path
from typing import Any

import pandas as pd
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field


PROJECT_ROOT = Path(__file__).resolve().parents[1]
SRC_PATH = PROJECT_ROOT / "src"
if SRC_PATH.exists():
    sys.path.insert(0, str(SRC_PATH))

from facilities_tracker.capabilities import CAPABILITIES as TRACKED_CAPABILITIES  # noqa: E402
from facilities_tracker.capabilities import CAPABILITY_RULES  # noqa: E402
from facilities_tracker.capabilities import EVIDENCE_FIELDS  # noqa: E402
from facilities_tracker.capabilities import (  # noqa: E402
    MAX_FACILITY_NAME_LENGTH,
    MAX_SCORE,
    capped_score,
    dedupe_matched_text,
    find_evidence,
    is_valid_facility_name,
    trust_signal,
)


logging.basicConfig(level=os.environ.get("TRUST_DESK_LOG_LEVEL", "INFO").upper())
logger = logging.getLogger("facility_trust_desk")

DEFAULT_CATALOG = "databricks_virtue_foundation_dataset_dais_2026"
DEFAULT_SCHEMA = "virtue_foundation_dataset"
FACILITIES_TABLE = "facilities"
PINCODE_TABLE = "india_post_pincode_directory"
NFHS_TABLE = "nfhs_5_district_health_indicators"
SOURCE_TABLE_ENV_VARS = {
    FACILITIES_TABLE: "TRUST_DESK_FACILITIES_TABLE",
    PINCODE_TABLE: "TRUST_DESK_PINCODE_TABLE",
    NFHS_TABLE: "TRUST_DESK_NFHS_TABLE",
}
FACILITY_SOURCE_COLUMNS = (
    "unique_id",
    "id",
    "facility_id",
    "facilityId",
    "name",
    "facility_name",
    "facilityName",
    "organization_type",
    "organizationType",
    "type",
    "facilityTypeId",
    "facility_type_id",
    "facility_type",
    "address_city",
    "city",
    "town",
    "address_stateOrRegion",
    "address_state",
    "state",
    "state_name",
    "address_zipOrPostcode",
    "address_zip_or_postcode",
    "postcode",
    "postal_code",
    "pincode",
    "pin_code",
    "latitude",
    "lat",
    "facility_latitude",
    "longitude",
    "lon",
    "lng",
    "facility_longitude",
    "map_geojson",
    "geojson",
    "geometry_geojson",
    *EVIDENCE_FIELDS,
)
LATITUDE_COLUMNS = ("latitude", "lat", "facility_latitude")
LONGITUDE_COLUMNS = ("longitude", "lon", "lng", "facility_longitude")
GEOJSON_COLUMNS = ("map_geojson", "geojson", "geometry_geojson")
PINCODE_SOURCE_COLUMNS = (
    "pincode",
    "pin_code",
    "pinCode",
    "postal_code",
    "postcode",
    "district",
    "district_name",
    "districtname",
    "state",
    "state_name",
    "statename",
)
NFHS_SOURCE_COLUMNS = (
    "district",
    "district_name",
    "districtname",
    "state",
    "state_name",
    "statename",
)

TRUST_COLUMNS = [
    "unique_id",
    "name",
    "organization_type",
    "facilityTypeId",
    "address_city",
    "address_stateOrRegion",
    "address_zipOrPostcode",
    "latitude",
    "longitude",
    "map_geojson",
    "capability",
    "trust_signal",
    "score",
    "evidence_count",
    "strong_evidence_count",
    "weak_evidence_count",
    "suspicious_evidence_count",
    "reason",
    "trust_explanation",
    "search_text",
]
EVIDENCE_COLUMNS = [
    "unique_id",
    "capability",
    "source_field",
    "matched_text",
    "match_strength",
    "evidence_reason",
    "relevant_evidence_items",
    "relevant_evidence_labels",
    "relevant_evidence_source",
    "score",
]
LAST_LOAD_DEBUG: dict[str, Any] = {
    "mode": "not_loaded",
    "message": "Data has not been requested yet.",
}


app = FastAPI(title="TrustLens Health")


class ChatRequest(BaseModel):
    question: str = Field(..., min_length=1, max_length=1000)
    selected_facility_id: str | None = None
    selected_capability: str | None = None


def _env_bool(name: str, default: bool) -> bool:
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _quote_identifier_part(part: str) -> str:
    return f"`{part.replace('`', '``')}`"


def _full_table_name(table_name: str) -> str:
    return ".".join(_quote_identifier_part(part) for part in table_name.split("."))


def _table_name(table: str) -> str:
    catalog = os.environ.get("TRUST_DESK_CATALOG", DEFAULT_CATALOG)
    schema = os.environ.get("TRUST_DESK_SCHEMA", DEFAULT_SCHEMA)
    return _full_table_name(f"{catalog}.{schema}.{table}")


def _source_table_name(table: str) -> str:
    configured = os.environ.get(SOURCE_TABLE_ENV_VARS[table])
    return _full_table_name(configured) if configured else _table_name(table)


def _databricks_host() -> str | None:
    host = os.environ.get("DATABRICKS_HOST") or os.environ.get("TRUST_DESK_DATABRICKS_HOST")
    if host:
        return host.replace("https://", "").rstrip("/")

    try:
        from databricks.sdk.core import Config
    except ImportError:
        return None

    try:
        config = Config()
    except Exception:
        return None

    if config.host:
        return config.host.replace("https://", "").rstrip("/")
    return None


def _warehouse_http_path() -> str | None:
    explicit_http_path = os.environ.get("DATABRICKS_HTTP_PATH")
    if explicit_http_path:
        return explicit_http_path
    warehouse_id = os.environ.get("TRUST_DESK_WAREHOUSE_ID")
    if warehouse_id:
        return f"/sql/1.0/warehouses/{warehouse_id}"
    return None


def _warehouse_id() -> str | None:
    warehouse_id = os.environ.get("TRUST_DESK_WAREHOUSE_ID")
    if warehouse_id:
        return warehouse_id
    http_path = os.environ.get("DATABRICKS_HTTP_PATH", "")
    marker = "/sql/1.0/warehouses/"
    if marker in http_path:
        return http_path.split(marker, 1)[1].strip("/")
    return None


def _sql_configured() -> bool:
    return bool(_databricks_host() and (_warehouse_http_path() or _warehouse_id()))


def _set_load_debug(**updates: Any) -> None:
    LAST_LOAD_DEBUG.clear()
    LAST_LOAD_DEBUG.update({"updated_at_unix": round(time.time(), 3), **updates})


def _sql_preview(sql_text: str) -> str:
    return " ".join(sql_text.split())[:500]


def _sdk_credentials_provider(host: str):
    try:
        from databricks.sdk.core import Config
    except ImportError as exc:
        raise RuntimeError("databricks-sdk is required for Databricks Apps SQL authentication.") from exc

    normalized_host = host if host.startswith("https://") else f"https://{host}"
    config = Config(host=normalized_host)

    def credentials_provider():
        return config.authenticate

    return credentials_provider


def _workspace_client(host: str):
    try:
        from databricks.sdk import WorkspaceClient
    except ImportError as exc:
        raise RuntimeError("databricks-sdk is required for Databricks Apps SQL execution.") from exc

    normalized_host = host if host.startswith("https://") else f"https://{host}"
    token = os.environ.get("DATABRICKS_TOKEN")
    if token:
        return WorkspaceClient(host=normalized_host, token=token)
    return WorkspaceClient(host=normalized_host)


def _statement_error_message(response: Any) -> str:
    status = getattr(response, "status", None)
    error = getattr(status, "error", None)
    if error is None:
        return "Statement execution failed."
    message = getattr(error, "message", None)
    error_code = getattr(error, "error_code", None)
    return f"{error_code}: {message}" if error_code else str(message or error)


def _statement_response_to_dataframe(response: Any) -> pd.DataFrame:
    manifest = getattr(response, "manifest", None)
    result = getattr(response, "result", None)
    schema = getattr(manifest, "schema", None)
    columns = getattr(schema, "columns", None) or []
    column_names = [getattr(column, "name", None) or f"column_{index}" for index, column in enumerate(columns)]
    data_array = getattr(result, "data_array", None) or []
    return pd.DataFrame(data_array, columns=column_names)


def _query_with_statement_execution(sql_text: str) -> pd.DataFrame:
    host = _databricks_host()
    warehouse_id = _warehouse_id()
    if not host or not warehouse_id:
        raise RuntimeError("Set DATABRICKS_HOST and TRUST_DESK_WAREHOUSE_ID or DATABRICKS_HTTP_PATH.")

    try:
        from databricks.sdk.service import sql as sdk_sql
    except ImportError as exc:
        raise RuntimeError("databricks-sdk SQL service is not installed.") from exc

    client = _workspace_client(host)
    preview = _sql_preview(sql_text)
    catalog = os.environ.get("TRUST_DESK_CATALOG", DEFAULT_CATALOG)
    schema = os.environ.get("TRUST_DESK_SCHEMA", DEFAULT_SCHEMA)
    wait_timeout = os.environ.get("TRUST_DESK_SQL_WAIT_TIMEOUT", "30s")
    poll_timeout_seconds = float(os.environ.get("TRUST_DESK_SQL_POLL_TIMEOUT_SECONDS", "120"))
    logger.info(
        "statement_start host=%s warehouse_id=%s catalog=%s schema=%s wait_timeout=%s sql=%s",
        host,
        warehouse_id,
        catalog,
        schema,
        wait_timeout,
        preview,
    )
    started = time.perf_counter()
    response = client.statement_execution.execute_statement(
        sql_text,
        warehouse_id,
        catalog=catalog,
        schema=schema,
        disposition=sdk_sql.Disposition.INLINE,
        format=sdk_sql.Format.JSON_ARRAY,
        on_wait_timeout=sdk_sql.ExecuteStatementRequestOnWaitTimeout.CONTINUE,
        wait_timeout=wait_timeout,
    )
    terminal_states = {
        sdk_sql.StatementState.CANCELED,
        sdk_sql.StatementState.CLOSED,
        sdk_sql.StatementState.FAILED,
        sdk_sql.StatementState.SUCCEEDED,
    }

    while getattr(getattr(response, "status", None), "state", None) not in terminal_states:
        if time.perf_counter() - started > poll_timeout_seconds:
            raise RuntimeError(f"Timed out waiting for SQL statement after {poll_timeout_seconds} seconds: {preview}")
        time.sleep(1)
        response = client.statement_execution.get_statement(response.statement_id)

    state = getattr(getattr(response, "status", None), "state", None)
    if state != sdk_sql.StatementState.SUCCEEDED:
        raise RuntimeError(_statement_error_message(response))

    df = _statement_response_to_dataframe(response)
    elapsed_ms = round((time.perf_counter() - started) * 1000, 1)
    logger.info("statement_done rows=%s elapsed_ms=%s sql=%s", len(df), elapsed_ms, preview)
    return df


def _query_with_sql_connector(sql_text: str) -> pd.DataFrame:
    try:
        from databricks import sql
    except ImportError as exc:
        raise RuntimeError("databricks-sql-connector is not installed.") from exc

    host = _databricks_host()
    token = os.environ.get("DATABRICKS_TOKEN")
    http_path = _warehouse_http_path()
    if not host or not http_path:
        raise RuntimeError("Set DATABRICKS_HOST and TRUST_DESK_WAREHOUSE_ID or DATABRICKS_HTTP_PATH.")

    auth_mode = "token" if token else "sdk"
    preview = _sql_preview(sql_text)
    logger.info("query_start auth_mode=%s host=%s http_path=%s sql=%s", auth_mode, host, http_path, preview)
    started = time.perf_counter()
    if token:
        connection_args = {"server_hostname": host, "http_path": http_path, "access_token": token}
    else:
        connection_args = {"server_hostname": host, "http_path": http_path, "credentials_provider": _sdk_credentials_provider(host)}

    try:
        with sql.connect(**connection_args) as connection:
            df = pd.read_sql(sql_text, connection)
    except Exception:
        logger.exception("query_failed auth_mode=%s sql=%s", auth_mode, preview)
        raise

    elapsed_ms = round((time.perf_counter() - started) * 1000, 1)
    logger.info("query_done auth_mode=%s rows=%s elapsed_ms=%s sql=%s", auth_mode, len(df), elapsed_ms, preview)
    return df


def _query(sql_text: str) -> pd.DataFrame:
    query_mode = os.environ.get("TRUST_DESK_QUERY_MODE", "statement_execution").strip().lower()
    if query_mode == "sql_connector":
        return _query_with_sql_connector(sql_text)
    if query_mode == "auto":
        try:
            return _query_with_statement_execution(sql_text)
        except Exception:
            logger.exception("statement_execution_failed_falling_back_to_sql_connector")
            return _query_with_sql_connector(sql_text)

    return _query_with_statement_execution(sql_text)


def _local_export_path() -> Path:
    return PROJECT_ROOT / "local_exports" / "facilities.csv"


def _filter_valid_facility_names(facilities: pd.DataFrame) -> pd.DataFrame:
    name_column = _column_by_name(facilities, ("name", "facility_name", "facilityName"))
    if facilities.empty or not name_column:
        return facilities

    before = len(facilities)
    filtered = facilities.loc[facilities[name_column].map(is_valid_facility_name)].reset_index(drop=True)
    dropped = before - len(filtered)
    if dropped:
        logger.info("facility_name_rows_filtered max_length=%s dropped=%s", MAX_FACILITY_NAME_LENGTH, dropped)
    return filtered


def _local_fallback() -> tuple[pd.DataFrame, pd.DataFrame]:
    export_path = _local_export_path()
    if not export_path.exists():
        logger.warning("local_fallback_missing path=%s", export_path)
        _set_load_debug(
            mode="local_fallback",
            message="SQL was not configured and local fallback CSV was not found.",
            local_export_path=str(export_path),
            trust_rows=0,
            evidence_rows=0,
        )
        return pd.DataFrame(columns=TRUST_COLUMNS), pd.DataFrame(columns=EVIDENCE_COLUMNS)

    logger.info("local_fallback_start path=%s", export_path)
    facilities = _filter_valid_facility_names(pd.read_csv(export_path, low_memory=False).head(500))
    evidence_rows: list[dict[str, Any]] = []
    trust_rows: list[dict[str, Any]] = []

    for record in facilities.to_dict("records"):
        facility = {
            "unique_id": record.get("unique_id"),
            "name": record.get("name"),
            "organization_type": record.get("organization_type"),
            "facilityTypeId": record.get("facilityTypeId"),
            "address_city": record.get("address_city"),
            "address_stateOrRegion": record.get("address_stateOrRegion"),
            "address_zipOrPostcode": record.get("address_zipOrPostcode"),
            "latitude": _coalesce_coordinate(record, LATITUDE_COLUMNS, -90, 90),
            "longitude": _coalesce_coordinate(record, LONGITUDE_COLUMNS, -180, 180),
            "map_geojson": _coalesce(record, *GEOJSON_COLUMNS),
        }
        by_capability: dict[str, list[dict[str, Any]]] = {capability: [] for capability in TRACKED_CAPABILITIES}
        for item in find_evidence(record):
            row = {
                **facility,
                **item,
            }
            evidence_rows.append(row)
            by_capability[item["capability"]].append(item)

        for capability, items in by_capability.items():
            strong_count = sum(1 for item in items if item["match_strength"] == "strong")
            weak_count = sum(1 for item in items if item["match_strength"] == "weak")
            suspicious_count = sum(1 for item in items if item["match_strength"] == "suspicious")
            trust_rows.append(
                {
                    **facility,
                    "capability": capability,
                    "trust_signal": trust_signal(items),
                    "score": capped_score(items),
                    "evidence_count": len(items),
                    "strong_evidence_count": strong_count,
                    "weak_evidence_count": weak_count,
                    "suspicious_evidence_count": suspicious_count,
                    "reason": _source_columns_from_evidence(items),
                    "trust_explanation": (
                        f"Found {len(items)} local evidence match(es), including {strong_count} strong match(es)."
                        if items
                        else f"No internal evidence found for {capability}."
                    ),
                }
            )

    trust_df = pd.DataFrame(trust_rows, columns=TRUST_COLUMNS)
    evidence_df = pd.DataFrame(evidence_rows, columns=EVIDENCE_COLUMNS)
    logger.info("local_fallback_done facilities=%s trust_rows=%s evidence_rows=%s", len(facilities), len(trust_df), len(evidence_df))
    _set_load_debug(
        mode="local_fallback",
        message="Loaded data from local fallback CSV.",
        local_export_path=str(export_path),
        source_facility_rows=len(facilities),
        trust_rows=len(trust_df),
        evidence_rows=len(evidence_df),
    )
    return trust_df, evidence_df


def _normalized_column_name(name: str) -> str:
    return "".join(character for character in str(name).lower() if character.isalnum())


def _column_by_name(df: pd.DataFrame, candidates: tuple[str, ...]) -> str | None:
    if df.empty:
        return None
    normalized = {_normalized_column_name(column): column for column in df.columns}
    for candidate in candidates:
        column = normalized.get(_normalized_column_name(candidate))
        if column:
            return column
    return None


def _prefixed_columns(df: pd.DataFrame, prefix: str, exclude: set[str]) -> pd.DataFrame:
    renamed = df.copy()
    renamed = renamed.rename(columns={column: f"{prefix}_{column}" for column in renamed.columns if column not in exclude})
    return renamed


def _valid_join_value(value: Any) -> bool:
    cleaned = str(value).strip().lower()
    return cleaned not in {"", "none", "nan", "nat"}


def _deduplicate_lookup_rows(df: pd.DataFrame, join_columns: list[str], source_name: str) -> pd.DataFrame:
    if df.empty:
        return df

    prepared = df.copy()
    valid_mask = pd.Series(True, index=prepared.index)
    for column in join_columns:
        valid_mask &= prepared[column].map(_valid_join_value)

    before = len(prepared)
    prepared = prepared.loc[valid_mask].drop_duplicates(subset=join_columns, keep="first")
    dropped = before - len(prepared)
    if dropped:
        logger.info("lookup_rows_deduplicated source=%s join_columns=%s dropped=%s", source_name, join_columns, dropped)
    return prepared


def _unique_candidates(candidates: tuple[str, ...]) -> tuple[str, ...]:
    seen: set[str] = set()
    unique: list[str] = []
    for candidate in candidates:
        normalized = _normalized_column_name(candidate)
        if normalized in seen:
            continue
        seen.add(normalized)
        unique.append(candidate)
    return tuple(unique)


def _quote_column(column: str) -> str:
    return f"`{column.replace('`', '``')}`"


def _first_matching_column(columns: list[str], candidates: tuple[str, ...]) -> str | None:
    matched = _matching_columns(columns, candidates)
    return matched[0] if matched else None


def _geospatial_projection(selected_columns: list[str]) -> str | None:
    if _first_matching_column(selected_columns, GEOJSON_COLUMNS):
        return None
    latitude_column = _first_matching_column(selected_columns, LATITUDE_COLUMNS)
    longitude_column = _first_matching_column(selected_columns, LONGITUDE_COLUMNS)
    if not latitude_column or not longitude_column:
        return None
    return (
        "ST_AsGeoJSON(ST_Point("
        f"CAST({_quote_column(longitude_column)} AS DOUBLE), CAST({_quote_column(latitude_column)} AS DOUBLE)"
        ")) AS map_geojson"
    )


def _available_table_columns(table_name: str) -> list[str]:
    described = _query(f"DESCRIBE TABLE {table_name}")
    if described.empty:
        return []
    col_name_column = _column_by_name(described, ("col_name", "column_name", "name"))
    if not col_name_column:
        return []
    columns: list[str] = []
    for value in described[col_name_column].dropna().astype(str):
        value = value.strip()
        if not value or value.startswith("#"):
            continue
        columns.append(value)
    return columns


def _matching_columns(available_columns: list[str], candidates: tuple[str, ...]) -> list[str]:
    by_normalized = {_normalized_column_name(column): column for column in available_columns}
    selected: list[str] = []
    for candidate in _unique_candidates(candidates):
        column = by_normalized.get(_normalized_column_name(candidate))
        if column and column not in selected:
            selected.append(column)
    return selected


def _load_projected_table(table_name: str, candidates: tuple[str, ...], *, limit: int | None = None) -> pd.DataFrame:
    available_columns = _available_table_columns(table_name)
    selected_columns = _matching_columns(available_columns, candidates)
    if not selected_columns:
        logger.warning("projected_table_no_matching_columns table=%s available_columns=%s", table_name, available_columns)
        return pd.DataFrame()

    select_parts = [_quote_column(column) for column in selected_columns]
    geo_projection = _geospatial_projection(selected_columns)
    if geo_projection:
        select_parts.append(geo_projection)

    sql_text = f"SELECT {', '.join(select_parts)} FROM {table_name}"
    limited_sql_text = f"{sql_text} LIMIT {limit}" if limit is not None else sql_text
    logger.info("projected_table_query table=%s columns=%s limit=%s", table_name, selected_columns, limit)
    try:
        return _query(limited_sql_text)
    except Exception:
        if not geo_projection:
            raise
        fallback_sql_text = f"SELECT {', '.join(_quote_column(column) for column in selected_columns)} FROM {table_name}"
        if limit is not None:
            fallback_sql_text = f"{fallback_sql_text} LIMIT {limit}"
        logger.exception("geospatial_projection_failed_retrying_without_geojson table=%s", table_name)
        return _query(fallback_sql_text)


def _enrich_with_pincode(facilities: pd.DataFrame, pincode: pd.DataFrame) -> pd.DataFrame:
    facility_pin_column = _column_by_name(
        facilities,
        ("address_zipOrPostcode", "address_zip_or_postcode", "postcode", "postal_code", "postalCode", "pincode", "pin_code"),
    )
    pincode_column = _column_by_name(pincode, ("pincode", "pin_code", "pinCode", "postal_code", "postcode"))
    if not facility_pin_column or not pincode_column:
        return facilities

    left = facilities.copy()
    right = pincode.copy()
    left["_join_pincode"] = left[facility_pin_column].astype(str).str.strip()
    right["_join_pincode"] = right[pincode_column].astype(str).str.strip()
    right = _deduplicate_lookup_rows(right, ["_join_pincode"], PINCODE_TABLE)
    right = _prefixed_columns(right, "pincode", {"_join_pincode"})
    return left.merge(right, on="_join_pincode", how="left").drop(columns=["_join_pincode"], errors="ignore")


def _enrich_with_nfhs(facilities: pd.DataFrame, nfhs: pd.DataFrame) -> pd.DataFrame:
    facility_district_column = _column_by_name(
        facilities,
        (
            "pincode_district",
            "pincode_districtname",
            "pincode_district_name",
            "district",
            "district_name",
            "address_district",
            "address_city",
        ),
    )
    nfhs_district_column = _column_by_name(nfhs, ("district", "district_name", "districtname"))
    if not facility_district_column or not nfhs_district_column:
        return facilities

    facility_state_column = _column_by_name(
        facilities,
        ("pincode_state", "pincode_statename", "pincode_state_name", "address_stateOrRegion", "state", "state_name"),
    )
    nfhs_state_column = _column_by_name(nfhs, ("state", "state_name", "statename"))
    left = facilities.copy()
    right = nfhs.copy()
    left["_join_district"] = left[facility_district_column].astype(str).str.lower().str.strip()
    right["_join_district"] = right[nfhs_district_column].astype(str).str.lower().str.strip()
    join_columns = ["_join_district"]

    if facility_state_column and nfhs_state_column:
        left["_join_state"] = left[facility_state_column].astype(str).str.lower().str.strip()
        right["_join_state"] = right[nfhs_state_column].astype(str).str.lower().str.strip()
        join_columns.append("_join_state")

    right = _deduplicate_lookup_rows(right, join_columns, NFHS_TABLE)
    right = _prefixed_columns(right, "nfhs", set(join_columns))
    return left.merge(right, on=join_columns, how="left").drop(columns=join_columns, errors="ignore")


def _coalesce(record: dict[str, Any], *field_names: str) -> Any:
    normalized = {_normalized_column_name(key): value for key, value in record.items()}
    for field_name in field_names:
        value = normalized.get(_normalized_column_name(field_name))
        if _clean_value(value) is not None:
            return value
    return None


def _clean_coordinate(value: Any, minimum: float, maximum: float) -> float | None:
    cleaned = _clean_value(value)
    if cleaned is None:
        return None
    try:
        coordinate = float(cleaned)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(coordinate) or coordinate < minimum or coordinate > maximum:
        return None
    return coordinate


def _coalesce_coordinate(record: dict[str, Any], field_names: tuple[str, ...], minimum: float, maximum: float) -> float | None:
    return _clean_coordinate(_coalesce(record, *field_names), minimum, maximum)


def _source_search_text(record: dict[str, Any]) -> str:
    values: list[str] = []
    for key, value in record.items():
        if not key.startswith(("pincode_", "nfhs_")):
            continue
        cleaned = _clean_value(value)
        if cleaned is not None:
            values.append(str(cleaned))
    return " ".join(values)


def _clean_reason(value: Any) -> str | None:
    cleaned = _clean_value(value)
    if cleaned is None:
        return None
    text = re.sub(r"\s+", " ", str(cleaned)).strip()
    return text or None


def _word_limited(value: Any, limit: int) -> str:
    cleaned = re.sub(r"\s+", " ", str(value or "")).strip()
    return " ".join(cleaned.split()[:limit])


def _sql_string(value: Any) -> str:
    return "'" + str(value or "").replace("'", "''") + "'"


def _source_columns_from_evidence(items: list[dict[str, Any]] | None = None) -> str:
    columns = [str(item.get("source_field") or "").strip() for item in items or [] if item.get("source_field")]
    if not columns:
        columns = list(EVIDENCE_FIELDS)

    seen: set[str] = set()
    unique: list[str] = []
    for column in columns:
        if column in seen:
            continue
        seen.add(column)
        unique.append(column)
    return ", ".join(unique)


def _clean_source_columns(value: Any) -> str | None:
    cleaned = _clean_value(value)
    if cleaned is None:
        return None
    columns = [column.strip() for column in str(cleaned).split(",") if column.strip()]
    return ", ".join(dict.fromkeys(columns)) or None


def _sql_string(value: Any) -> str:
    return "'" + str(value or "").replace("'", "''") + "'"


def _deduplicate_output_rows(trust_df: pd.DataFrame, evidence_df: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    trust_before = len(trust_df)
    evidence_before = len(evidence_df)

    if not trust_df.empty:
        trust_df = trust_df.drop_duplicates(subset=["unique_id", "capability"], keep="first").reset_index(drop=True)
    if not evidence_df.empty:
        evidence_df = evidence_df.drop_duplicates(subset=EVIDENCE_COLUMNS, keep="first").reset_index(drop=True)

    dropped_trust = trust_before - len(trust_df)
    dropped_evidence = evidence_before - len(evidence_df)
    if dropped_trust or dropped_evidence:
        logger.info("output_rows_deduplicated trust_rows=%s evidence_rows=%s", dropped_trust, dropped_evidence)
    return trust_df, evidence_df


def _build_trust_from_facilities(facilities: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    facilities = _filter_valid_facility_names(facilities)
    if facilities.empty:
        return pd.DataFrame(columns=TRUST_COLUMNS), pd.DataFrame(columns=EVIDENCE_COLUMNS)

    evidence_rows: list[dict[str, Any]] = []
    trust_rows: list[dict[str, Any]] = []

    for record in facilities.to_dict("records"):
        facility = {
            "unique_id": _coalesce(record, "unique_id", "id", "facility_id", "facilityId"),
            "name": _coalesce(record, "name", "facility_name", "facilityName"),
            "organization_type": _coalesce(record, "organization_type", "organizationType", "type"),
            "facilityTypeId": _coalesce(record, "facilityTypeId", "facility_type_id", "facility_type"),
            "address_city": _coalesce(record, "address_city", "city", "town", "pincode_district", "pincode_districtname"),
            "address_stateOrRegion": _coalesce(
                record, "address_stateOrRegion", "address_state", "state", "state_name", "pincode_state", "pincode_statename"
            ),
            "address_zipOrPostcode": _coalesce(
                record, "address_zipOrPostcode", "address_zip_or_postcode", "postcode", "postal_code", "pincode", "pin_code"
            ),
            "latitude": _coalesce_coordinate(record, LATITUDE_COLUMNS, -90, 90),
            "longitude": _coalesce_coordinate(record, LONGITUDE_COLUMNS, -180, 180),
            "map_geojson": _coalesce(record, *GEOJSON_COLUMNS),
        }
        if not facility["unique_id"]:
            facility["unique_id"] = f"{facility['name'] or 'facility'}-{facility['address_zipOrPostcode'] or len(trust_rows)}"

        by_capability: dict[str, list[dict[str, Any]]] = {capability: [] for capability in TRACKED_CAPABILITIES}
        for item in find_evidence(record):
            evidence_row = {**facility, **item}
            evidence_rows.append(evidence_row)
            by_capability[item["capability"]].append(item)

        source_search_text = _source_search_text(record)
        for capability, items in by_capability.items():
            strong_count = sum(1 for item in items if item["match_strength"] == "strong")
            weak_count = sum(1 for item in items if item["match_strength"] == "weak")
            suspicious_count = sum(1 for item in items if item["match_strength"] == "suspicious")
            trust_rows.append(
                {
                    **facility,
                    "capability": capability,
                    "trust_signal": trust_signal(items),
                    "score": capped_score(items),
                    "evidence_count": len(items),
                    "strong_evidence_count": strong_count,
                    "weak_evidence_count": weak_count,
                    "suspicious_evidence_count": suspicious_count,
                    "reason": _source_columns_from_evidence(items),
                    "trust_explanation": (
                        f"Found {len(items)} Unity Catalog evidence match(es), including {strong_count} strong match(es)."
                        if items
                        else f"No internal evidence found for {capability}."
                    ),
                    "search_text": source_search_text,
                }
            )

    return _deduplicate_output_rows(
        pd.DataFrame(trust_rows, columns=TRUST_COLUMNS),
        pd.DataFrame(evidence_rows, columns=EVIDENCE_COLUMNS),
    )


def _load_unity_catalog_sources() -> tuple[pd.DataFrame, pd.DataFrame]:
    row_limit = int(os.environ.get("TRUST_DESK_ROW_LIMIT", "500"))
    lookup_row_limit = int(os.environ.get("TRUST_DESK_LOOKUP_ROW_LIMIT", "200000"))
    table_names = {
        "facilities": _source_table_name(FACILITIES_TABLE),
        "pincode": _source_table_name(PINCODE_TABLE),
        "nfhs": _source_table_name(NFHS_TABLE),
    }
    logger.info("uc_load_start row_limit=%s lookup_row_limit=%s tables=%s", row_limit, lookup_row_limit, table_names)
    started = time.perf_counter()
    try:
        facilities = _filter_valid_facility_names(
            _load_projected_table(table_names["facilities"], FACILITY_SOURCE_COLUMNS, limit=row_limit)
        )
        pincode = _load_projected_table(table_names["pincode"], PINCODE_SOURCE_COLUMNS, limit=lookup_row_limit)
        nfhs = _load_projected_table(table_names["nfhs"], NFHS_SOURCE_COLUMNS, limit=lookup_row_limit)
    except Exception as exc:
        _set_load_debug(
            mode="unity_catalog",
            message="Unity Catalog query failed.",
            error=repr(exc),
            tables=table_names,
            row_limit=row_limit,
            lookup_row_limit=lookup_row_limit,
        )
        raise

    enriched = _enrich_with_pincode(facilities, pincode)
    enriched = _enrich_with_nfhs(enriched, nfhs)
    trust_df, evidence_df = _build_trust_from_facilities(enriched)
    elapsed_ms = round((time.perf_counter() - started) * 1000, 1)
    logger.info(
        "uc_load_done facilities=%s pincode=%s nfhs=%s enriched=%s trust_rows=%s evidence_rows=%s elapsed_ms=%s",
        len(facilities),
        len(pincode),
        len(nfhs),
        len(enriched),
        len(trust_df),
        len(evidence_df),
        elapsed_ms,
    )
    _set_load_debug(
        mode="unity_catalog",
        message="Loaded data from Unity Catalog source tables.",
        tables=table_names,
        row_limit=row_limit,
        lookup_row_limit=lookup_row_limit,
        source_facility_rows=len(facilities),
        pincode_rows=len(pincode),
        nfhs_rows=len(nfhs),
        enriched_rows=len(enriched),
        trust_rows=len(trust_df),
        evidence_rows=len(evidence_df),
        elapsed_ms=elapsed_ms,
    )
    return trust_df, evidence_df


def load_data() -> tuple[pd.DataFrame, pd.DataFrame]:
    if not _sql_configured():
        logger.warning(
            "sql_not_configured host_configured=%s warehouse_configured=%s",
            bool(_databricks_host()),
            bool(_warehouse_http_path()),
        )
        return _local_fallback()

    return _load_unity_catalog_sources()


def _clean_value(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, float) and math.isnan(value):
        return None
    if isinstance(value, (list, tuple, dict, set)):
        return value
    if pd.isna(value):
        return None
    return value


def _clean_record(record: dict[str, Any], columns: list[str]) -> dict[str, Any]:
    cleaned = {column: _clean_value(record.get(column)) for column in columns}
    if cleaned.get("trust_signal") == "weak or suspicious evidence":
        cleaned["trust_signal"] = "weak evidence"
    if "score" in cleaned:
        try:
            cleaned["score"] = min(MAX_SCORE, int(cleaned.get("score") or 0))
        except (TypeError, ValueError):
            cleaned["score"] = 0
    if "reason" in cleaned:
        cleaned["reason"] = _clean_reason(cleaned.get("reason"))
    if "latitude" in cleaned:
        cleaned["latitude"] = _clean_coordinate(cleaned.get("latitude"), -90, 90)
    if "longitude" in cleaned:
        cleaned["longitude"] = _clean_coordinate(cleaned.get("longitude"), -180, 180)
    return cleaned


def _records(df: pd.DataFrame, columns: list[str]) -> list[dict[str, Any]]:
    if df.empty:
        return []
    prepared = df.copy()
    for column in columns:
        if column not in prepared.columns:
            prepared[column] = None
    return [_clean_record(record, columns) for record in prepared[columns].to_dict("records")]


def _with_search_text(trust_df: pd.DataFrame, evidence_df: pd.DataFrame) -> pd.DataFrame:
    prepared = trust_df.copy()
    if prepared.empty:
        return prepared
    if "search_text" not in prepared.columns:
        prepared["search_text"] = ""
    if evidence_df.empty:
        return prepared

    evidence_prepared = evidence_df.copy()
    for column in EVIDENCE_COLUMNS:
        if column not in evidence_prepared.columns:
            evidence_prepared[column] = ""
    evidence_prepared["search_text"] = (
        evidence_prepared[["source_field", "matched_text", "evidence_reason"]]
        .fillna("")
        .astype(str)
        .agg(" ".join, axis=1)
    )
    grouped = (
        evidence_prepared.groupby(["unique_id", "capability"], dropna=False)["search_text"]
        .apply(lambda values: " ".join(value for value in values if value))
        .reset_index()
    )
    return prepared.merge(grouped, on=["unique_id", "capability"], how="left", suffixes=("", "_evidence")).assign(
        search_text=lambda df: df["search_text_evidence"].fillna(df["search_text"]).fillna("")
    ).drop(columns=["search_text_evidence"], errors="ignore")


def _with_reasons(trust_df: pd.DataFrame, evidence_df: pd.DataFrame) -> pd.DataFrame:
    prepared = trust_df.copy()
    if prepared.empty:
        return prepared
    if "reason" not in prepared.columns:
        prepared["reason"] = None
    if evidence_df.empty:
        prepared["reason"] = _source_columns_from_evidence()
        return prepared

    evidence_prepared = evidence_df.copy()
    for column in EVIDENCE_COLUMNS:
        if column not in evidence_prepared.columns:
            evidence_prepared[column] = None

    evidence_by_key = {
        (str(unique_id), str(capability)): rows.to_dict("records")
        for (unique_id, capability), rows in evidence_prepared.groupby(["unique_id", "capability"], dropna=False)
    }
    prepared["reason"] = prepared.apply(
        lambda row: _source_columns_from_evidence(
            evidence_by_key.get((str(row.get("unique_id")), str(row.get("capability"))), [])
        ),
        axis=1,
    )
    return prepared


def _chat_model_endpoint() -> str | None:
    endpoint = os.environ.get("TRUST_DESK_CHAT_MODEL_ENDPOINT", "").strip()
    return endpoint or None


def _chat_tokens(question: str) -> set[str]:
    return {token for token in re.findall(r"[a-z0-9]+", question.lower()) if len(token) >= 3}


def _chat_record_text(record: dict[str, Any]) -> str:
    return " ".join(
        str(record.get(column) or "")
        for column in (
            "name",
            "address_city",
            "address_stateOrRegion",
            "capability",
            "trust_signal",
            "reason",
            "trust_explanation",
            "search_text",
        )
    ).lower()


def _rank_chat_rows(
    trust_df: pd.DataFrame,
    question: str,
    selected_facility_id: str | None,
    selected_capability: str | None,
) -> list[dict[str, Any]]:
    if trust_df.empty:
        return []

    prepared = trust_df.copy()
    for column in TRUST_COLUMNS:
        if column not in prepared.columns:
            prepared[column] = None
    tokens = _chat_tokens(question)
    ranked: list[tuple[int, dict[str, Any]]] = []
    for record in prepared.to_dict("records"):
        score = 0
        if selected_facility_id and str(record.get("unique_id")) == str(selected_facility_id):
            score += 100
        if selected_capability and str(record.get("capability")) == str(selected_capability):
            score += 60
        text = _chat_record_text(record)
        score += sum(6 for token in tokens if token in text)
        score += int(record.get("score") or 0)
        score += min(int(record.get("evidence_count") or 0), 5)
        ranked.append((score, record))
    return [record for _, record in sorted(ranked, key=lambda item: item[0], reverse=True)]


def _evidence_snippets_for_chat(evidence_df: pd.DataFrame, unique_id: Any, capability: Any, limit: int = 2) -> list[str]:
    if evidence_df.empty:
        return []
    prepared = evidence_df.copy()
    for column in EVIDENCE_COLUMNS:
        if column not in prepared.columns:
            prepared[column] = None
    filtered = prepared[
        (prepared["unique_id"].astype(str) == str(unique_id))
        & (prepared["capability"].astype(str) == str(capability))
    ].copy()
    if filtered.empty:
        return []
    filtered["_strength_rank"] = filtered["match_strength"].map(lambda value: 0 if value == "strong" else 1)
    filtered["_score_rank"] = filtered["score"].map(lambda value: -int(value or 0))
    snippets: list[str] = []
    for record in filtered.sort_values(["_strength_rank", "_score_rank"]).head(limit).to_dict("records"):
        source_field = str(record.get("source_field") or "evidence").replace("_", " ")
        strength = str(record.get("match_strength") or "match")
        matched_text = _word_limited(record.get("matched_text"), 22)
        if matched_text:
            snippets.append(f"{source_field} ({strength}): {matched_text}")
    return snippets


def _chat_context(
    trust_df: pd.DataFrame,
    evidence_df: pd.DataFrame,
    question: str,
    selected_facility_id: str | None,
    selected_capability: str | None,
) -> tuple[list[dict[str, Any]], str]:
    max_rows = int(os.environ.get("TRUST_DESK_CHAT_CONTEXT_ROWS", "8"))
    ranked = _rank_chat_rows(trust_df, question, selected_facility_id, selected_capability)[:max_rows]
    context_items: list[dict[str, Any]] = []
    context_lines: list[str] = []
    for record in ranked:
        evidence = _evidence_snippets_for_chat(evidence_df, record.get("unique_id"), record.get("capability"))
        item = {
            "facility": record.get("name") or "Unknown facility",
            "city": record.get("address_city") or "",
            "state": record.get("address_stateOrRegion") or "",
            "capability": record.get("capability") or "",
            "signal": record.get("trust_signal") or "",
            "score": int(record.get("score") or 0),
            "reason": _clean_reason(record.get("reason")) or record.get("trust_explanation") or "",
            "evidence": evidence,
        }
        context_items.append(item)
        location = ", ".join(part for part in (str(item["city"]), str(item["state"])) if part)
        context_lines.append(
            (
                f"Facility: {item['facility']}"
                f"{f' ({location})' if location else ''}; "
                f"Capability: {str(item['capability']).upper()}; "
                f"Signal: {item['signal']}; Score: {item['score']}/{MAX_SCORE}; "
                f"Reason: {item['reason'] or 'No reason available'}; "
                f"Evidence: {' | '.join(evidence) if evidence else 'No evidence snippets'}"
            )[:900]
        )
    return context_items, "\n".join(context_lines)[:7000]


def _local_chat_answer(context_items: list[dict[str, Any]]) -> str:
    if not context_items:
        return "I do not have matching TrustLens Health result rows to answer that from the loaded data."

    best = context_items[:3]
    lines = [
        f"Based on the loaded TrustLens Health results, the most relevant match is {best[0]['facility']} "
        f"for {str(best[0]['capability']).upper()}."
    ]
    for item in best:
        evidence = "; ".join(item["evidence"][:2]) if item["evidence"] else item["reason"]
        lines.append(
            f"- {item['facility']}: {str(item['capability']).upper()} is {item['signal']} "
            f"with score {item['score']}/{MAX_SCORE}. {evidence or 'No matched evidence text is available.'}"
        )
    lines.append("I only used the loaded facility result rows and evidence snippets.")
    return _word_limited("\n".join(lines), 50)


def _databricks_chat_answer(question: str, context_text: str) -> str | None:
    endpoint = _chat_model_endpoint()
    if not endpoint or not context_text:
        return None
    prompt = (
        "You are TrustLens Health's dashboard assistant. Answer the user using only the provided "
        "facility result context. Be concise, mention facility names and signals when relevant, "
        "and say when the loaded data is insufficient. Keep the answer to 50 words or fewer. "
        "Never return more than 50 words.\n\n"
        f"Context:\n{context_text}\n\nQuestion: {question}"
    )
    sql_text = f"SELECT ai_query({_sql_string(endpoint)}, {_sql_string(prompt)}) AS answer"
    logger.info("chat_ai_query_start endpoint=%s context_chars=%s", endpoint, len(context_text))
    try:
        answer_df = _query(sql_text)
    except Exception:
        logger.exception("chat_ai_query_failed endpoint=%s", endpoint)
        return None
    if answer_df.empty or "answer" not in answer_df.columns:
        return None
    answer = str(answer_df.iloc[0]["answer"] or "").strip()
    logger.info("chat_ai_query_done has_answer=%s", bool(answer))
    return _word_limited(answer, 50) if answer else None


def _parse_evidence_items(value: Any, matched_text: Any, limit: int = 5) -> list[str]:
    text = str(matched_text or "")
    if not text:
        return []
    lower_text = text.lower()
    raw = str(value or "")
    candidates = re.split(r"\s*(?:\||\n|;)\s*", raw)
    items: list[str] = []
    seen: set[str] = set()
    for candidate in candidates:
        cleaned = re.sub(r"^\s*(?:[-*]|\d+[.)])\s*", "", candidate).strip().strip("\"'")
        cleaned = re.sub(r"\s+", " ", cleaned)
        if len(cleaned) < 3:
            continue
        start = lower_text.find(cleaned.lower())
        if start == -1:
            continue
        exact = text[start : start + len(cleaned)]
        key = exact.lower()
        if key in seen:
            continue
        contained = False
        for index, existing in enumerate(list(seen)):
            if key in existing:
                contained = True
                break
            if existing in key:
                seen.remove(existing)
                seen.add(key)
                for item_index, item in enumerate(items):
                    if item.lower() == existing:
                        items[item_index] = exact
                        break
                contained = True
                break
        if contained:
            continue
        seen.add(key)
        items.append(exact)
        if len(items) >= limit:
            break
    return items


def _label_for_evidence_item(capability: str, item: str) -> str:
    capability_label = str(capability or "evidence").upper()
    normalized = item.lower()
    if any(term in normalized for term in ("icu", "intensive care", "critical care", "ventilator", "ventilation")):
        return "ICU Availability"
    if any(term in normalized for term in ("operation theatre", "operating theatre", "operation theater", "operating room", "surgery")):
        return "Surgical Capacity"
    if any(term in normalized for term in ("emergency", "casualty", "ambulance", "urgent")):
        return "Emergency Readiness"
    if any(term in normalized for term in ("maternity", "obstetric", "delivery", "labour", "labor")):
        return "Maternity Services"
    if any(term in normalized for term in ("oncology", "cancer", "chemotherapy", "radiotherapy", "radiation")):
        return "Oncology Services"
    if any(term in normalized for term in ("nicu", "neonatal", "newborn")):
        return "NICU Availability"
    if "trauma" in normalized or "accident" in normalized:
        return "Trauma Support"
    return f"{capability_label} Evidence"


def _parse_evidence_labels(value: Any, matched_text: Any, capability: Any, limit: int = 5) -> tuple[list[str], list[str]]:
    text = str(matched_text or "")
    if not text:
        return [], []

    labels: list[str] = []
    items: list[str] = []
    seen_items: set[str] = set()
    raw = str(value or "")
    for candidate in re.split(r"\s*(?:\||\n|;)\s*", raw):
        cleaned = re.sub(r"^\s*(?:[-*]|\d+[.)])\s*", "", candidate).strip().strip("\"'")
        if "::" in cleaned:
            label, phrase = cleaned.split("::", 1)
        else:
            label, phrase = "", cleaned
        parsed_items = _parse_evidence_items(phrase, text, limit=1)
        if not parsed_items:
            continue
        item = parsed_items[0]
        key = item.lower()
        if key in seen_items:
            continue
        seen_items.add(key)
        label = _word_limited(label, 5).strip()
        labels.append(label or _label_for_evidence_item(str(capability or ""), item))
        items.append(item)
        if len(items) >= limit:
            break
    return items, labels


def _fallback_relevant_evidence_items(record: dict[str, Any], limit: int = 5) -> list[str]:
    text = str(record.get("matched_text") or "")
    capability = str(record.get("capability") or "")
    if not text:
        return []
    items: list[str] = []
    seen: set[str] = set()
    rules = [rule for rule in CAPABILITY_RULES if rule.capability == capability]
    for rule in rules:
        for match in re.finditer(rule.pattern, text, flags=re.IGNORECASE):
            item = re.sub(r"\s+", " ", match.group(0)).strip()
            key = item.lower()
            if item and key not in seen:
                seen.add(key)
                items.append(item)
                if len(items) >= limit:
                    return items
    reason = str(record.get("evidence_reason") or "")
    for token in re.findall(r"[A-Za-z][A-Za-z0-9 /-]{2,}", reason):
        if token.lower() in text.lower() and token.lower() not in seen:
            seen.add(token.lower())
            items.append(token)
            if len(items) >= limit:
                break
    if not items:
        phrase = " ".join(re.findall(r"[A-Za-z0-9][A-Za-z0-9/-]*", text)[:4]).strip()
        if phrase:
            items.append(phrase)
    return items


def _evidence_relevance_key(row: pd.Series) -> tuple[str, str, str, str, str]:
    return (
        str(row.get("unique_id") or ""),
        str(row.get("capability") or ""),
        str(row.get("source_field") or "").strip().lower(),
        str(row.get("match_strength") or "").strip().lower(),
        re.sub(r"\s+", " ", str(row.get("matched_text") or "")).strip().lower(),
    )


def _apply_evidence_relevance(evidence_df: pd.DataFrame) -> pd.DataFrame:
    prepared = evidence_df.copy()
    if prepared.empty:
        return prepared

    for column in EVIDENCE_COLUMNS:
        if column not in prepared.columns:
            prepared[column] = None
    prepared["matched_text"] = prepared["matched_text"].map(dedupe_matched_text)

    endpoint = _chat_model_endpoint()
    max_rows = int(os.environ.get("TRUST_DESK_EVIDENCE_LLM_MAX_ROWS", "20"))
    max_chars = int(os.environ.get("TRUST_DESK_EVIDENCE_LLM_TEXT_CHARS", "1600"))
    ai_items: dict[int, list[str]] = {}
    ai_labels: dict[int, list[str]] = {}
    ai_sources: dict[int, str] = {}
    canonical_by_key: dict[tuple[str, str, str, str, str], int] = {}
    duplicate_to_canonical: dict[int, int] = {}
    for row_index, row in prepared.iterrows():
        key = _evidence_relevance_key(row)
        canonical_index = canonical_by_key.setdefault(key, int(row_index))
        duplicate_to_canonical[int(row_index)] = canonical_index

    if endpoint:
        values: list[str] = []
        index_lookup: dict[int, int] = {}
        unique_prompt_rows = prepared.loc[list(dict.fromkeys(duplicate_to_canonical.values()))].head(max_rows)
        for request_index, (row_index, row) in enumerate(unique_prompt_rows.iterrows()):
            matched_text = str(row.get("matched_text") or "")
            if not matched_text:
                continue
            index_lookup[request_index] = int(row_index)
            prompt = (
                "List up to five relevant evidence items that show why this hospital is good for the capability. "
                "Return only items separated by |. Each item must use this format: short label::exact phrase copied from matched text. "
                "The label should summarize the evidence, like ICU Availability or Surgical Capacity. "
                f"Capability: {row.get('capability')}. Source field: {row.get('source_field')}. "
                f"Matched text: {matched_text[:max_chars]}"
            )
            values.append(f"({request_index}, {_sql_string(prompt)})")

        if values:
            sql_text = f"""
                WITH prompts(request_index, prompt) AS (
                  SELECT * FROM VALUES {", ".join(values)}
                )
                SELECT request_index, ai_query({_sql_string(endpoint)}, prompt) AS relevant_evidence_items
                FROM prompts
            """
            logger.info("evidence_relevance_ai_query_start endpoint=%s rows=%s", endpoint, len(values))
            try:
                relevance_df = _query(sql_text)
                for record in relevance_df.to_dict("records"):
                    request_index = int(record.get("request_index"))
                    row_index = index_lookup.get(request_index)
                    if row_index is None:
                        continue
                    matched_text = prepared.loc[row_index, "matched_text"]
                    capability = prepared.loc[row_index, "capability"]
                    items, labels = _parse_evidence_labels(record.get("relevant_evidence_items"), matched_text, capability)
                    if items:
                        ai_items[row_index] = items
                        ai_labels[row_index] = labels
                        ai_sources[row_index] = "databricks_ai"
                logger.info("evidence_relevance_ai_query_done rows=%s hits=%s", len(values), len(ai_items))
            except Exception:
                logger.exception("evidence_relevance_ai_query_failed endpoint=%s", endpoint)

    relevant_items: list[list[str]] = []
    relevant_labels: list[list[str]] = []
    relevant_sources: list[str] = []
    for row_index, row in prepared.iterrows():
        canonical_index = duplicate_to_canonical.get(int(row_index), int(row_index))
        items = ai_items.get(canonical_index)
        if items:
            relevant_items.append(items)
            relevant_labels.append(ai_labels.get(canonical_index) or [_label_for_evidence_item(str(row.get("capability") or ""), item) for item in items])
            relevant_sources.append(ai_sources.get(canonical_index, "databricks_ai"))
            continue
        fallback = _fallback_relevant_evidence_items(row.to_dict())
        relevant_items.append(fallback)
        relevant_labels.append([_label_for_evidence_item(str(row.get("capability") or ""), item) for item in fallback])
        relevant_sources.append("rule_terms" if fallback else "none")

    prepared["relevant_evidence_items"] = relevant_items
    prepared["relevant_evidence_labels"] = relevant_labels
    prepared["relevant_evidence_source"] = relevant_sources
    return prepared


@app.get("/api/trust")
def get_trust() -> list[dict[str, Any]]:
    try:
        trust_df, evidence_df = load_data()
    except Exception as exc:
        logger.exception("api_trust_failed")
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    records = _records(_with_search_text(_with_reasons(trust_df, evidence_df), evidence_df), TRUST_COLUMNS)
    logger.info("api_trust_done rows=%s debug=%s", len(records), LAST_LOAD_DEBUG)
    return records


@app.get("/api/status")
def get_status() -> dict[str, Any]:
    return {
        "sql_configured": _sql_configured(),
        "databricks_host_configured": bool(_databricks_host()),
        "warehouse_configured": bool(_warehouse_http_path()),
        "using_token_auth": bool(os.environ.get("DATABRICKS_TOKEN")),
        "using_sdk_auth": not bool(os.environ.get("DATABRICKS_TOKEN")),
        "tables": {
            "table": _source_table_name(FACILITIES_TABLE),
            "table-2": _source_table_name(PINCODE_TABLE),
            "table-3": _source_table_name(NFHS_TABLE),
        },
        "row_limit": int(os.environ.get("TRUST_DESK_ROW_LIMIT", "500")),
        "chat_model_endpoint_configured": bool(_chat_model_endpoint()),
        "chat_model_endpoint": _chat_model_endpoint(),
        "show_debug_status": _env_bool("TRUST_DESK_SHOW_DEBUG_STATUS", False),
        "show_debug_on_empty": _env_bool("TRUST_DESK_SHOW_DEBUG_ON_EMPTY", False),
        "last_load": LAST_LOAD_DEBUG,
    }


@app.post("/api/chat")
def chat(request: ChatRequest) -> dict[str, Any]:
    question = request.question.strip()
    if not question:
        raise HTTPException(status_code=400, detail="Question is required.")
    try:
        trust_df, evidence_df = load_data()
    except Exception as exc:
        logger.exception("api_chat_failed_load")
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    prepared = _with_search_text(_with_reasons(trust_df, evidence_df), evidence_df)
    context_items, context_text = _chat_context(
        prepared,
        evidence_df,
        question,
        request.selected_facility_id,
        request.selected_capability,
    )
    answer = _databricks_chat_answer(question, context_text)
    source = "databricks_ai" if answer else "result_summary"
    if not answer:
        answer = _local_chat_answer(context_items)
    logger.info(
        "api_chat_done source=%s context_items=%s selected_facility=%s selected_capability=%s",
        source,
        len(context_items),
        request.selected_facility_id,
        request.selected_capability,
    )
    return {"answer": answer, "source": source, "context_count": len(context_items)}


@app.get("/api/evidence")
def get_evidence(unique_id: str = Query(...), capability: str = Query(...)) -> list[dict[str, Any]]:
    try:
        _, evidence_df = load_data()
    except Exception as exc:
        logger.exception("api_evidence_failed unique_id=%s capability=%s", unique_id, capability)
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    if evidence_df.empty:
        logger.info("api_evidence_done unique_id=%s capability=%s rows=0", unique_id, capability)
        return []
    filtered = evidence_df[
        (evidence_df["unique_id"].astype(str) == str(unique_id))
        & (evidence_df["capability"].astype(str) == str(capability))
    ]
    records = _records(_apply_evidence_relevance(filtered), EVIDENCE_COLUMNS)
    logger.info("api_evidence_done unique_id=%s capability=%s rows=%s", unique_id, capability, len(records))
    return records


FRONTEND_DIST = Path(__file__).resolve().parent / "frontend" / "dist"
if (FRONTEND_DIST / "assets").exists():
    app.mount("/assets", StaticFiles(directory=FRONTEND_DIST / "assets"), name="assets")


@app.get("/", include_in_schema=False)
def index():
    index_path = FRONTEND_DIST / "index.html"
    if index_path.exists():
        return FileResponse(index_path)
    return JSONResponse({"message": "Frontend build not found. Run `npm run build` in app/frontend."}, status_code=503)


@app.get("/{full_path:path}", include_in_schema=False)
def frontend_fallback(full_path: str):
    requested = FRONTEND_DIST / full_path
    if requested.is_file():
        return FileResponse(requested)
    return index()
