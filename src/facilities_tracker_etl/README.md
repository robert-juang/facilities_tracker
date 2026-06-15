# facilities_tracker

This folder defines all source code for the facilities_tracker pipeline:

- `transformations/`: All dataset definitions and transformations.
- `utilities/` (optional): Utility functions and Python modules used in this pipeline.
- `data_sources/` (optional): View definitions describing the source data for this pipeline.

Ad-hoc notebooks live in `../../script`.

## Getting Started

To get started, go to the `transformations` folder -- most of the relevant source code lives there:

* By convention, every dataset under `transformations` is in a separate file.
* Take a look at the sample called "sample_trips_facilities_tracker.py" to get familiar with the syntax.
  Read more about the syntax at https://docs.databricks.com/dlt/python-ref.html.
* If you're using the workspace UI, use `Run file` to run and preview a single transformation.
* If you're using the CLI, use `databricks bundle run facilities_tracker_etl --select sample_trips_facilities_tracker` to run a single transformation.

For more tutorials and reference material, see https://docs.databricks.com/dlt.
