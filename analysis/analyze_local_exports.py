from pathlib import Path

import matplotlib.pyplot as plt
import pandas as pd


ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "local_exports"
FIGURE_DIR = Path(__file__).resolve().parent / "figures"


def read_exports() -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    facilities = pd.read_csv(DATA_DIR / "facilities.csv", low_memory=False)
    pincodes = pd.read_csv(DATA_DIR / "india_post_pincode_directory.csv", low_memory=False)
    nfhs = pd.read_csv(DATA_DIR / "nfhs_5_district_health_indicators.csv", low_memory=False)
    return facilities, pincodes, nfhs


def save_bar(series: pd.Series, title: str, xlabel: str, ylabel: str, path: Path, color: str) -> None:
    ax = series.plot(kind="bar", figsize=(11, 6), color=color)
    ax.set_title(title)
    ax.set_xlabel(xlabel)
    ax.set_ylabel(ylabel)
    ax.tick_params(axis="x", rotation=45)
    ax.figure.tight_layout()
    ax.figure.savefig(path, dpi=160)
    plt.close(ax.figure)


def main() -> None:
    FIGURE_DIR.mkdir(parents=True, exist_ok=True)
    facilities, pincodes, nfhs = read_exports()

    summary = pd.DataFrame(
        [
            {"dataset": "facilities", "rows": len(facilities), "columns": len(facilities.columns)},
            {"dataset": "india_post_pincode_directory", "rows": len(pincodes), "columns": len(pincodes.columns)},
            {
                "dataset": "nfhs_5_district_health_indicators",
                "rows": len(nfhs),
                "columns": len(nfhs.columns),
            },
        ]
    )
    summary.to_csv(Path(__file__).resolve().parent / "dataset_summary.csv", index=False)

    top_facility_states = facilities["address_stateOrRegion"].dropna().value_counts().head(15)
    save_bar(
        top_facility_states,
        "Facilities by State or Region",
        "State or region",
        "Facilities",
        FIGURE_DIR / "facilities_by_state.png",
        "#2f6f73",
    )

    top_facility_cities = facilities["address_city"].dropna().value_counts().head(15)
    save_bar(
        top_facility_cities,
        "Top Facility Cities",
        "City",
        "Facilities",
        FIGURE_DIR / "facilities_by_city.png",
        "#7b5e2e",
    )

    top_pincode_states = pincodes["statename"].dropna().value_counts().head(15)
    save_bar(
        top_pincode_states,
        "Pincode Directory Records by State",
        "State",
        "Records",
        FIGURE_DIR / "pincode_records_by_state.png",
        "#466a9f",
    )

    nfhs_by_state = (
        nfhs.groupby("state_ut", dropna=True)["households_surveyed"]
        .sum()
        .sort_values(ascending=False)
        .head(15)
    )
    save_bar(
        nfhs_by_state,
        "NFHS Households Surveyed by State or UT",
        "State or UT",
        "Households surveyed",
        FIGURE_DIR / "nfhs_households_by_state.png",
        "#9b4d43",
    )

    scatter = nfhs.dropna(
        subset=[
            "households_surveyed",
            "institutional_birth_5y_pct",
            "hh_improved_water_pct",
        ]
    )
    fig, ax = plt.subplots(figsize=(9, 6))
    ax.scatter(
        scatter["hh_improved_water_pct"],
        scatter["institutional_birth_5y_pct"],
        s=scatter["households_surveyed"].clip(lower=100) / 8,
        alpha=0.45,
        color="#5a6f3a",
        edgecolors="none",
    )
    ax.set_title("Institutional Births vs Improved Water Access")
    ax.set_xlabel("Households with improved water (%)")
    ax.set_ylabel("Institutional births in last 5 years (%)")
    fig.tight_layout()
    fig.savefig(FIGURE_DIR / "nfhs_water_vs_institutional_births.png", dpi=160)
    plt.close(fig)

    print(summary.to_string(index=False))
    print(f"Wrote figures to {FIGURE_DIR}")


if __name__ == "__main__":
    main()
