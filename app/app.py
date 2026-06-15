from __future__ import annotations

import os
import pandas as pd
import streamlit as st

from server import load_data as load_server_data


TRUST_ORDER = ["strong evidence", "partial evidence", "weak evidence", "no claim"]
CAPABILITIES = ["icu", "maternity", "emergency", "oncology", "trauma", "nicu"]


def _table_name(table: str) -> str:
    catalog = os.environ.get("TRUST_DESK_CATALOG", "workspace")
    schema = os.environ.get("TRUST_DESK_SCHEMA", "default")
    return f"`{catalog}`.`{schema}`.`{table}`"


def _warehouse_http_path() -> str | None:
    explicit_http_path = os.environ.get("DATABRICKS_HTTP_PATH")
    if explicit_http_path:
        return explicit_http_path
    warehouse_id = os.environ.get("TRUST_DESK_WAREHOUSE_ID")
    if warehouse_id:
        return f"/sql/1.0/warehouses/{warehouse_id}"
    return None


@st.cache_data(ttl=30)
def _query(sql_text: str) -> pd.DataFrame:
    try:
        from databricks import sql
    except ImportError as exc:
        raise RuntimeError("databricks-sql-connector is not installed.") from exc

    host = os.environ.get("DATABRICKS_HOST", "").replace("https://", "")
    token = os.environ.get("DATABRICKS_TOKEN")
    http_path = _warehouse_http_path()
    if not host or not http_path:
        raise RuntimeError("Set DATABRICKS_HOST and TRUST_DESK_WAREHOUSE_ID or DATABRICKS_HTTP_PATH.")

    with sql.connect(server_hostname=host, http_path=http_path, access_token=token) as connection:
        return pd.read_sql(sql_text, connection)


@st.cache_data(ttl=30)
def load_data() -> tuple[pd.DataFrame, pd.DataFrame]:
    return load_server_data()


def _multiselect(label: str, values: list[str], default: list[str] | None = None) -> list[str]:
    return st.sidebar.multiselect(label, values, default=default if default is not None else values)


def main() -> None:
    st.set_page_config(page_title="Facility Trust Desk", layout="wide")
    st.title("Facility Trust Desk")

    trust_df, evidence_df = load_data()
    if trust_df.empty:
        st.info("No facility capability trust rows are available.")
        return

    states = sorted(value for value in trust_df["address_stateOrRegion"].dropna().unique())
    capabilities = [capability for capability in CAPABILITIES if capability in set(trust_df["capability"])]
    signals = [signal for signal in TRUST_ORDER if signal in set(trust_df["trust_signal"])]

    selected_states = _multiselect("State or region", states, states[:10] if len(states) > 10 else states)
    selected_capabilities = _multiselect("Capability", capabilities, capabilities)
    selected_signals = _multiselect("Trust signal", signals, signals)
    search = st.sidebar.text_input("Facility search").strip().lower()

    filtered = trust_df[
        trust_df["capability"].isin(selected_capabilities) & trust_df["trust_signal"].isin(selected_signals)
    ]
    if selected_states:
        filtered = filtered[filtered["address_stateOrRegion"].isin(selected_states)]
    if search:
        filtered = filtered[filtered["name"].fillna("").str.lower().str.contains(search, regex=False)]

    metric_cols = st.columns(4)
    metric_cols[0].metric("Facility-capability rows", f"{len(filtered):,}")
    metric_cols[1].metric("Facilities", f"{filtered['unique_id'].nunique():,}")
    metric_cols[2].metric("Strong evidence", f"{(filtered['trust_signal'] == 'strong evidence').sum():,}")
    metric_cols[3].metric("Weak evidence", f"{(filtered['trust_signal'] == 'weak evidence').sum():,}")

    st.dataframe(
        filtered[
            [
                "name",
                "address_city",
                "address_stateOrRegion",
                "capability",
                "trust_signal",
                "score",
                "evidence_count",
                "trust_explanation",
            ]
        ].sort_values(["trust_signal", "score"], ascending=[True, False]),
        width="stretch",
        hide_index=True,
    )

    facility_options = filtered.assign(label=filtered["name"].fillna("Unknown") + " | " + filtered["capability"]).sort_values(
        "label"
    )
    if facility_options.empty:
        return

    selected_label = st.selectbox("Review evidence", facility_options["label"].tolist())
    selected = facility_options[facility_options["label"] == selected_label].iloc[0]
    detail = evidence_df[
        (evidence_df["unique_id"] == selected["unique_id"]) & (evidence_df["capability"] == selected["capability"])
    ]

    st.subheader("Evidence")
    if detail.empty:
        st.info("No matched internal evidence for this facility and capability.")
    else:
        st.dataframe(
            detail[["source_field", "match_strength", "score", "evidence_reason", "matched_text"]],
            width="stretch",
            hide_index=True,
        )


if __name__ == "__main__":
    main()
