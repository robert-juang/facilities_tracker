# TrustLens Health

This Databricks Asset Bundle imports the Virtue Foundation facilities data from Unity Catalog and builds
derived tables for pincode and district health analysis.

Source tables:

* `databricks_virtue_foundation_dataset_dais_2026.virtue_foundation_dataset.facilities`
* `databricks_virtue_foundation_dataset_dais_2026.virtue_foundation_dataset.india_post_pincode_directory`
* `databricks_virtue_foundation_dataset_dais_2026.virtue_foundation_dataset.nfhs_5_district_health_indicators`

Pipeline output tables:

* `facilities`
* `india_post_pincode_directory`
* `nfhs_5_district_health_indicators`
* `facilities_with_pincode_directory`
* `district_health_facility_summary`
* `facility_capability_evidence`
* `facility_capability_trust`

Databricks App:

* `facility-trust-desk-${bundle.target}`: TrustLens Health FastAPI + React app for filtering facility capability trust signals.

* `src/`: Python source code for this project.
  * `src/facilities_tracker/`: Shared Python code that can be used by jobs and pipelines.
* `script/`: Notebooks used for Databricks jobs and exploratory work.
* `analysis/`: Local CSV analysis scripts, notebook, and generated figures using `local_exports`.
* `resources/`:  Resource configurations (jobs, pipelines, etc.)
* `tests/`: Unit tests for the shared Python code.
* `fixtures/`: Fixtures for data sets (primarily used for testing).


## Getting started

Choose how you want to work on this project:

(a) Directly in your Databricks workspace, see
    https://docs.databricks.com/dev-tools/bundles/workspace.

(b) Locally with an IDE like Cursor or VS Code, see
    https://docs.databricks.com/dev-tools/vscode-ext.html.

(c) With command line tools, see https://docs.databricks.com/dev-tools/cli/databricks-cli.html

If you're developing with an IDE, dependencies for this project should be installed using uv:

*  Make sure you have the UV package manager installed.
   It's an alternative to tools like pip: https://docs.astral.sh/uv/getting-started/installation/.
*  Run `uv sync --dev` to install the project's dependencies.


# Using this project using the CLI

The Databricks workspace and IDE extensions provide a graphical interface for working
with this project. It's also possible to interact with it directly using the CLI:

1. Authenticate to your Databricks workspace, if you have not done so already:
    ```
    $ databricks configure
    ```

2. To deploy a development copy of this project, type:
    ```
    $ databricks bundle deploy --target dev
    ```
    (Note that "dev" is the default target, so the `--target` parameter
    is optional here.)

    This deploys everything that's defined for this project.
    For example, the default template would deploy a pipeline called
    `[dev yourname] facilities_tracker_etl` to your workspace.
    You can find that resource by opening your workpace and clicking on **Jobs & Pipelines**.

3. Similarly, to deploy a production copy, type:
   ```
   $ databricks bundle deploy --target prod
   ```
   Note the default template has a includes a job that runs the pipeline every day
   (defined in resources/sample_job.job.yml). The schedule
   is paused when deploying in development mode (see
   https://docs.databricks.com/dev-tools/bundles/deployment-modes.html).

4. To run a job or pipeline, use the "run" command:
   ```
   $ databricks bundle run
   ```

5. Finally, to run tests locally, use `pytest`:
   ```
   $ uv run pytest
   ```

## Deploying the TrustLens Health app

Use the local deployment helper to validate the bundle, build the React frontend, and deploy the TrustLens Health Databricks App:

```
$ databricks auth login --host https://<workspace-host>
$ scripts/deploy_app.sh --target dev --warehouse-id <sql-warehouse-id>
```

The deployed app reads Unity Catalog through the Databricks SQL warehouse identified by `--warehouse-id`.
Local CSV preview data is only used when SQL/authentication is not configured.
The bundle excludes `local_exports/*.csv` from workspace sync, so those local preview files are not uploaded during deployment.

Useful variants:

```
$ scripts/deploy_app.sh --check-only
$ scripts/deploy_app.sh --target prod --profile prod --auto-approve
$ scripts/deploy_app.sh --target dev --warehouse-id <sql-warehouse-id> --run
```

By default, the script deploys only `apps.facility_trust_desk`. Pass `--all-resources` to deploy every resource in the bundle.

The app source path is `app/`, so the deployment includes both:

* Backend: `app/server.py`, `app/requirements.txt`, and the bundled fallback package in `app/facilities_tracker/`.
* Frontend: the built Vite assets in `app/frontend/dist/`.
* Entry point: `app/app.yml` runs `app/start.sh`, which builds the frontend with npm if needed and starts the backend with `python -m uvicorn server:app`.
* App-folder commands: `app/package.json` exposes `npm run build` for the frontend build and `npm run start` for the Python server command.

For the `dev` target, bundle files sync under:

```
/Workspace/Users/zdjiang20001225@gmail.com/.bundle/facilities_tracker/dev/files
```
