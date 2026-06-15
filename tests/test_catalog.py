from facilities_tracker.catalog import (
    FACILITIES_TABLE,
    FACILITY_CAPABILITY_EVIDENCE_TABLE,
    FACILITY_CAPABILITY_TRUST_TABLE,
    NFHS_DISTRICT_HEALTH_TABLE,
    PINCODE_DIRECTORY_TABLE,
    SOURCE_CATALOG,
    SOURCE_SCHEMA,
    source_table_name,
)


def test_source_table_names():
    assert SOURCE_CATALOG == "databricks_virtue_foundation_dataset_dais_2026"
    assert SOURCE_SCHEMA == "virtue_foundation_dataset"
    assert source_table_name(FACILITIES_TABLE).endswith(".virtue_foundation_dataset.facilities")
    assert source_table_name(PINCODE_DIRECTORY_TABLE).endswith(
        ".virtue_foundation_dataset.india_post_pincode_directory"
    )
    assert source_table_name(NFHS_DISTRICT_HEALTH_TABLE).endswith(
        ".virtue_foundation_dataset.nfhs_5_district_health_indicators"
    )
    assert FACILITY_CAPABILITY_EVIDENCE_TABLE == "facility_capability_evidence"
    assert FACILITY_CAPABILITY_TRUST_TABLE == "facility_capability_trust"
