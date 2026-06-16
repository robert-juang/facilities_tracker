from pyspark import pipelines as dp
from pyspark.sql import SparkSession
from pyspark.sql.functions import col, countDistinct, lower, regexp_replace, trim

from facilities_tracker.catalog import (
    FACILITIES_TABLE,
    FACILITY_CAPABILITY_EVIDENCE_TABLE,
    FACILITY_CAPABILITY_TRUST_TABLE,
    NFHS_DISTRICT_HEALTH_TABLE,
    PINCODE_DIRECTORY_TABLE,
    source_table_name,
)
from facilities_tracker.trust_tables import (
    build_facility_capability_evidence,
    build_facility_capability_trust,
    filter_valid_facility_names,
)


def _spark() -> SparkSession:
    active_session = SparkSession.getActiveSession()
    if active_session is None:
        return SparkSession.builder.getOrCreate()
    return active_session


def _normalized_text(column_name: str):
    return lower(regexp_replace(trim(col(column_name)), r"[^a-z0-9]+", ""))


@dp.table(name="facilities")
def facilities():
    return filter_valid_facility_names(_spark().read.table(source_table_name(FACILITIES_TABLE)))


@dp.table(name="india_post_pincode_directory")
def india_post_pincode_directory():
    return _spark().read.table(source_table_name(PINCODE_DIRECTORY_TABLE))


@dp.table(name="nfhs_5_district_health_indicators")
def nfhs_5_district_health_indicators():
    return _spark().read.table(source_table_name(NFHS_DISTRICT_HEALTH_TABLE))


@dp.table(name="facilities_with_pincode_directory")
def facilities_with_pincode_directory():
    facilities_df = _spark().read.table("facilities").alias("facilities")
    pincodes_df = _spark().read.table("india_post_pincode_directory").alias("pincodes")

    return facilities_df.join(
        pincodes_df,
        trim(col("facilities.address_zipOrPostcode")).cast("string") == col("pincodes.pincode").cast("string"),
        "left",
    ).select(
        col("facilities.unique_id"),
        col("facilities.name"),
        col("facilities.organization_type"),
        col("facilities.address_city"),
        col("facilities.address_stateOrRegion"),
        col("facilities.address_zipOrPostcode"),
        col("facilities.latitude").alias("facility_latitude"),
        col("facilities.longitude").alias("facility_longitude"),
        col("pincodes.district").alias("post_district"),
        col("pincodes.statename").alias("post_state"),
        col("pincodes.regionname").alias("post_region"),
        col("pincodes.divisionname").alias("post_division"),
    )


@dp.table(name="district_health_facility_summary")
def district_health_facility_summary():
    facility_counts = (
        _spark()
        .read.table("facilities_with_pincode_directory")
        .where(col("post_district").isNotNull() & col("post_state").isNotNull())
        .withColumn("join_district", _normalized_text("post_district"))
        .withColumn("join_state", _normalized_text("post_state"))
        .groupBy("join_district", "join_state", "post_district", "post_state")
        .agg(countDistinct("unique_id").alias("facility_count"))
    )

    health_indicators = (
        _spark()
        .read.table("nfhs_5_district_health_indicators")
        .withColumn("join_district", _normalized_text("district_name"))
        .withColumn("join_state", _normalized_text("state_ut"))
    )

    return health_indicators.join(facility_counts, ["join_district", "join_state"], "left").select(
        col("district_name"),
        col("state_ut"),
        col("facility_count"),
        col("households_surveyed"),
        col("hh_electricity_pct"),
        col("hh_improved_water_pct"),
        col("hh_use_improved_sanitation_pct"),
        col("women_age_15_49_who_are_literate_pct"),
        col("child_u5_who_are_stunted_height_for_age_18_pct"),
        col("all_w15_49_who_are_anaemic_pct"),
    )


@dp.table(name=FACILITY_CAPABILITY_EVIDENCE_TABLE)
def facility_capability_evidence():
    return build_facility_capability_evidence(_spark().read.table("facilities"), _spark())


@dp.table(name=FACILITY_CAPABILITY_TRUST_TABLE)
def facility_capability_trust():
    return build_facility_capability_trust(
        _spark().read.table("facilities"),
        _spark().read.table(FACILITY_CAPABILITY_EVIDENCE_TABLE),
        _spark(),
    )
