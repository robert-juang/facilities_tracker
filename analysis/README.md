# Local Export Analysis

This folder analyzes CSV files exported from Unity Catalog into `../local_exports`.

Run the analysis from the project root:

```bash
uv run python analysis/analyze_local_exports.py
```

Outputs:

- `dataset_summary.csv`
- `figures/facilities_by_state.png`
- `figures/facilities_by_city.png`
- `figures/pincode_records_by_state.png`
- `figures/nfhs_households_by_state.png`
- `figures/nfhs_water_vs_institutional_births.png`

You can load the CSV exports in Jupyter with:

```python
import pandas as pd

facilities = pd.read_csv("../local_exports/facilities.csv", low_memory=False)
pincodes = pd.read_csv("../local_exports/india_post_pincode_directory.csv", low_memory=False)
nfhs = pd.read_csv("../local_exports/nfhs_5_district_health_indicators.csv", low_memory=False)
```
