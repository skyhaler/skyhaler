from __future__ import annotations

import sys

from skyhaler_processing.config import Config
from skyhaler_processing.export_cli import Layer, run
from skyhaler_processing.sentinel5p import (
    NORMALISED_BAND,
    OUTPUT_BANDS,
    QA_APPLIED_AT_INGESTION,
    build_composite,
    grid_label,
    margin_m,
    native_grid,
    planned_exports,
)

SOURCE_CREDIT = (
    "Sursa datelor: Copernicus Sentinel-5P (ESA/KNMI), prin Google Earth Engine. "
    "Conține date Copernicus Sentinel modificate."
)


def _details(config: Config) -> list[str]:
    s5p = config.sentinel5p
    low, high = s5p.normalise_percentiles
    if config.inputs.source == "assets":
        origin = (
            "Sursa: asset-urile echipei S5P_NO2_Bucuresti_<an> (imaginile D1–D9 și sezon, "
            "bandă NO2 în mol/m2)."
        )
    else:
        origin = (
            f"Filtru calitate: qa_value >= {QA_APPLIED_AT_INGESTION:g} (aplicat la încărcarea "
            "colecției L3, nu există bandă qa_value)."
        )
    return [
        origin,
        f"Benzi: {', '.join(OUTPUT_BANDS)}; {NORMALISED_BAND} = percentilele {low:g}–{high:g} "
        "ale mediei sezoniere, aceleași pentru toate ferestrele.",
        f"Margine în jurul zonei de studiu: {s5p.buffer_m:g} m (în plus față de aoi.buffer_m).",
    ]


LAYER = Layer(
    description="Exportă stratul NO2 Sentinel-5P (media sezonieră și mediile pe decade).",
    credit=SOURCE_CREDIT,
    plan=planned_exports,
    build=build_composite,
    details=_details,
    margin_m=margin_m,
    grid=native_grid,
    grid_label=grid_label,
)


def main(argv: list[str] | None = None) -> int:
    return run(LAYER, argv)


if __name__ == "__main__":
    sys.exit(main())
