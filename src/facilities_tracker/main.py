import argparse
from databricks.sdk.runtime import spark
from facilities_tracker import datasets


def main():
    # Process command-line arguments
    parser = argparse.ArgumentParser(
        description="Databricks job with catalog and schema parameters",
    )
    parser.add_argument("--catalog", required=True)
    parser.add_argument("--schema", required=True)
    args = parser.parse_args()

    # Set the default catalog and schema
    spark.sql(f"USE CATALOG {args.catalog}")
    spark.sql(f"USE SCHEMA {args.schema}")

    datasets.facilities().select("unique_id", "name", "address_city", "address_stateOrRegion").show(5)
    datasets.india_post_pincode_directory().select("pincode", "district", "statename").show(5)
    datasets.nfhs_5_district_health_indicators().select("district_name", "state_ut", "households_surveyed").show(5)


if __name__ == "__main__":
    main()
