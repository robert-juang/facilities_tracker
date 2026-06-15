from databricks.sdk.runtime import spark
from pyspark.sql import DataFrame

from facilities_tracker.catalog import (
    FACILITIES_TABLE,
    NFHS_DISTRICT_HEALTH_TABLE,
    PINCODE_DIRECTORY_TABLE,
    source_table_name,
)
from facilities_tracker.catalog import FACILITY_CAPABILITY_EVIDENCE_TABLE, FACILITY_CAPABILITY_TRUST_TABLE


def facilities() -> DataFrame:
    return spark.read.table(source_table_name(FACILITIES_TABLE))


def india_post_pincode_directory() -> DataFrame:
    return spark.read.table(source_table_name(PINCODE_DIRECTORY_TABLE))


def nfhs_5_district_health_indicators() -> DataFrame:
    return spark.read.table(source_table_name(NFHS_DISTRICT_HEALTH_TABLE))


def facility_capability_evidence() -> DataFrame:
    return spark.read.table(FACILITY_CAPABILITY_EVIDENCE_TABLE)


def facility_capability_trust() -> DataFrame:
    return spark.read.table(FACILITY_CAPABILITY_TRUST_TABLE)
