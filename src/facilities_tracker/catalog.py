SOURCE_CATALOG = "databricks_virtue_foundation_dataset_dais_2026"
SOURCE_SCHEMA = "virtue_foundation_dataset"

FACILITIES_TABLE = "facilities"
PINCODE_DIRECTORY_TABLE = "india_post_pincode_directory"
NFHS_DISTRICT_HEALTH_TABLE = "nfhs_5_district_health_indicators"
FACILITY_CAPABILITY_EVIDENCE_TABLE = "facility_capability_evidence"
FACILITY_CAPABILITY_TRUST_TABLE = "facility_capability_trust"


def source_table_name(table_name: str) -> str:
    return f"{SOURCE_CATALOG}.{SOURCE_SCHEMA}.{table_name}"
