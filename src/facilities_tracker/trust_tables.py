from __future__ import annotations

from pyspark.sql import DataFrame, SparkSession
from pyspark.sql.functions import (
    coalesce,
    col,
    collect_set,
    concat,
    count,
    countDistinct,
    expr,
    length,
    lit,
    lower,
    regexp_replace,
    substring,
    sum as spark_sum,
    trim,
    when,
)

from facilities_tracker.capabilities import (
    CAPABILITIES,
    EVIDENCE_FIELDS,
    HIGH_CONFIDENCE_FIELDS,
    MAX_FACILITY_NAME_LENGTH,
    MAX_SCORE,
    MEDIUM_CONFIDENCE_FIELDS,
    capability_rule_rows,
)


FACILITY_ID_COLUMN = "unique_id"

FACILITY_CONTEXT_COLUMNS = (
    "unique_id",
    "name",
    "organization_type",
    "facilityTypeId",
    "address_city",
    "address_stateOrRegion",
    "address_zipOrPostcode",
    "latitude",
    "longitude",
)


def _column_or_null(df: DataFrame, column_name: str):
    if column_name in df.columns:
        return col(column_name)
    return lit(None).alias(column_name)


def filter_valid_facility_names(df: DataFrame) -> DataFrame:
    if "name" not in df.columns:
        return df
    normalized_name = trim(col("name").cast("string"))
    return df.where(col("name").isNull() | (length(normalized_name) <= MAX_FACILITY_NAME_LENGTH))


def _facility_context(df: DataFrame) -> DataFrame:
    df = filter_valid_facility_names(df)
    return df.select(*[_column_or_null(df, column_name).alias(column_name) for column_name in FACILITY_CONTEXT_COLUMNS]).dropDuplicates(
        [FACILITY_ID_COLUMN]
    )


def _source_text_frames(df: DataFrame) -> list[DataFrame]:
    df = filter_valid_facility_names(df)
    context = _facility_context(df)
    frames = []
    for field_name in EVIDENCE_FIELDS:
        if field_name not in df.columns:
            continue
        field_confidence = "high" if field_name in HIGH_CONFIDENCE_FIELDS else "medium" if field_name in MEDIUM_CONFIDENCE_FIELDS else "low"
        frames.append(
            df.select(
                col(FACILITY_ID_COLUMN),
                lit(field_name).alias("source_field"),
                col(field_name).cast("string").alias("source_text"),
                lit(field_confidence).alias("field_confidence"),
            )
            .join(context.select(FACILITY_ID_COLUMN), FACILITY_ID_COLUMN, "inner")
            .where(col("source_text").isNotNull() & (trim(col("source_text")) != ""))
        )
    return frames


def _rules_df(spark: SparkSession) -> DataFrame:
    return spark.createDataFrame(capability_rule_rows())


def _capabilities_df(spark: SparkSession) -> DataFrame:
    return spark.createDataFrame([(capability,) for capability in CAPABILITIES], ["capability"])


def build_facility_capability_evidence(facilities_df: DataFrame, spark: SparkSession) -> DataFrame:
    frames = _source_text_frames(facilities_df)
    if not frames:
        return spark.createDataFrame(
            [],
            "unique_id string, name string, organization_type string, facilityTypeId string, address_city string, "
            "address_stateOrRegion string, address_zipOrPostcode string, latitude double, longitude double, "
            "capability string, source_field string, matched_text string, match_strength string, evidence_reason string, score int",
        )

    source_text = frames[0]
    for frame in frames[1:]:
        source_text = source_text.unionByName(frame, allowMissingColumns=True)

    normalized_source = source_text.withColumn(
        "source_text_norm",
        lower(
            regexp_replace(
                regexp_replace(col("source_text"), r"([a-z])([A-Z])", "$1 $2"),
                r"[_\-/]+",
                " ",
            )
        ),
    )

    matched = normalized_source.crossJoin(_rules_df(spark)).where(expr("source_text_norm RLIKE pattern"))

    evidence = (
        matched.withColumn(
            "match_strength",
            when(col("rule_strength") == "suspicious", lit("suspicious"))
            .when((col("rule_strength") == "strong") & col("field_confidence").isin("high", "medium"), lit("strong"))
            .otherwise(lit("weak")),
        )
        .withColumn(
            "score",
            when(col("match_strength") == "strong", lit(3)).when(col("match_strength") == "weak", lit(1)).otherwise(lit(0)),
        )
        .withColumn("matched_text", substring(col("source_text"), 1, 500))
        .withColumn("evidence_reason", concat(col("reason"), lit(" in "), col("source_field")))
        .select(
            FACILITY_ID_COLUMN,
            "capability",
            "source_field",
            "matched_text",
            "match_strength",
            "evidence_reason",
            "score",
        )
        .dropDuplicates([FACILITY_ID_COLUMN, "capability", "source_field", "evidence_reason"])
    )

    return _facility_context(facilities_df).join(evidence, FACILITY_ID_COLUMN, "inner")


def build_facility_capability_trust(facilities_df: DataFrame, evidence_df: DataFrame, spark: SparkSession) -> DataFrame:
    facility_capabilities = _facility_context(facilities_df).crossJoin(_capabilities_df(spark))

    evidence_summary = evidence_df.groupBy(FACILITY_ID_COLUMN, "capability").agg(
        count("*").alias("evidence_count"),
        spark_sum(when(col("match_strength") == "strong", 1).otherwise(0)).alias("strong_evidence_count"),
        spark_sum(when(col("match_strength") == "weak", 1).otherwise(0)).alias("weak_evidence_count"),
        spark_sum(when(col("match_strength") == "suspicious", 1).otherwise(0)).alias("suspicious_evidence_count"),
        expr(f"least({MAX_SCORE}, sum(score))").alias("score"),
        countDistinct(when(col("match_strength") == "strong", col("source_field"))).alias("strong_source_field_count"),
        collect_set("source_field").alias("evidence_fields"),
        collect_set("evidence_reason").alias("evidence_reasons"),
    )

    scored = facility_capabilities.join(evidence_summary, [FACILITY_ID_COLUMN, "capability"], "left")
    for column_name in (
        "evidence_count",
        "strong_evidence_count",
        "weak_evidence_count",
        "suspicious_evidence_count",
        "score",
        "strong_source_field_count",
    ):
        scored = scored.withColumn(column_name, coalesce(col(column_name), lit(0)))

    return scored.withColumn(
        "trust_signal",
        when(col("evidence_count") == 0, lit("no claim"))
        .when(col("strong_source_field_count") >= 2, lit("strong evidence"))
        .when((col("strong_evidence_count") >= 1) | (col("score") >= 2), lit("partial evidence"))
        .otherwise(lit("weak evidence")),
    ).withColumn(
        "trust_explanation",
        when(col("evidence_count") == 0, concat(lit("No internal evidence found for "), col("capability"), lit("."))).otherwise(
            concat(
                lit("Found "),
                col("evidence_count").cast("string"),
                lit(" internal evidence match(es), including "),
                col("strong_evidence_count").cast("string"),
                lit(" strong match(es)."),
            )
        ),
    )
