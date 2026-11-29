"""CLI: propose risk class breaks from the loaded ``risk_cells`` distribution.

Reads ``risk_value`` for every cell with ``ambrosia_score > 0`` across all periods,
prints p50/p75/p90/p95 and suggests the low/medium and medium/high thresholds. It only
prints the suggestion: update ``risk.thresholds`` and
``risk.thresholds_calibrated_for`` in ``config.yaml`` by hand.
"""

from __future__ import annotations

import argparse
from contextlib import closing

from skyhaler_processing.config import load_config
from skyhaler_processing.loader import RISK_FORMULA, get_database_url

PERCENTILES = (0.50, 0.75, 0.90, 0.95)
PERCENTILE_LABELS = ("p50", "p75", "p90", "p95")


def fetch_risk_percentiles(
    database_url: str | None = None,
    model_version: str | None = None,
) -> tuple[dict[str, float], int]:
    """Return percentile -> value for risk_value of cells with ambrosia, plus cell count."""
    import psycopg2

    conditions = ["ambrosia_score > 0"]
    args: list[object] = []
    if model_version is not None:
        conditions.append("model_version = %s")
        args.append(model_version)
    sql = f"""
        SELECT percentile_cont(%s::float[]) WITHIN GROUP (ORDER BY risk_value), count(*)
        FROM risk_cells
        WHERE {" AND ".join(conditions)};
    """

    with closing(psycopg2.connect(get_database_url(database_url))) as conn:
        with conn.cursor() as cur:
            cur.execute(sql, [list(PERCENTILES), *args])
            values, count = cur.fetchone()

    percentiles = {label: float(value) for label, value in zip(PERCENTILE_LABELS, values or [])}
    return percentiles, int(count or 0)


def propose_thresholds(percentiles: dict[str, float]) -> tuple[float, float]:
    """Low/medium at the median and medium/high near p90 (~50% low, ~40% medium, ~10% high)."""
    return percentiles["p50"], percentiles["p90"]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Propose risk class breaks from risk_value percentiles of cells with "
            "ambrosia_score > 0 (all periods)."
        )
    )
    parser.add_argument(
        "--model-version",
        type=str,
        default=None,
        help="Only use risk_cells from this model version (default: all versions).",
    )
    parser.add_argument(
        "--database-url",
        type=str,
        default=None,
        help="Override DATABASE_URL (defaults to env / .env).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    percentiles, count = fetch_risk_percentiles(args.database_url, args.model_version)
    if count == 0:
        print("No risk_cells with ambrosia_score > 0 found; load results first.")
        return 1

    scope = args.model_version or "all model versions"
    print(f"risk_value percentiles for {count} cells with ambrosia_score > 0 ({scope}):")
    for label in PERCENTILE_LABELS:
        print(f"  {label} = {percentiles[label]:.4f}")

    low_medium, medium_high = propose_thresholds(percentiles)

    upper = 1.0 + load_config().risk.k
    print()
    print(
        "Proposed thresholds (~50% low, ~40% medium, ~10% high): "
        f"low/medium = p50 = {low_medium:.4f}, medium/high = p90 = {medium_high:.4f}"
    )
    print("For a more conservative split use p75/p95 instead.")
    print()
    print("config.yaml:")
    print("risk:")
    print(f"  thresholds: [{low_medium:.4f}, {medium_high:.4f}]")
    print(f"  thresholds_calibrated_for: {RISK_FORMULA}")

    # risk = score * (1 + k * no2_norm) is in [0, 1 + k]; breaks must be inside that range.
    if not (0.0 < low_medium < medium_high < upper):
        print()
        print(
            f"Warning: the proposed breaks are not strictly inside (0, {upper:g}); "
            "review the distribution (constant or degenerate scores?) before using them."
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
