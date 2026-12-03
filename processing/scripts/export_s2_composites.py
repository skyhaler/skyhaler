from __future__ import annotations

import sys

from skyhaler_processing.config import Config
from skyhaler_processing.export_cli import Layer, run, select_plan  # noqa: F401
from skyhaler_processing.sentinel2 import build_composite, planned_exports

SOURCE_CREDIT = "Sursa datelor: Copernicus Sentinel-2 (ESA), prin Google Earth Engine."
CLOUD_SCORE_CREDIT = "Mască de nori: Cloud Score+ (Google)."


def _credit(config: Config) -> str:
    if config.inputs.source == "assets":
        return SOURCE_CREDIT
    return f"{SOURCE_CREDIT} {CLOUD_SCORE_CREDIT}"


def _details(config: Config) -> list[str]:
    s2 = config.sentinel2
    if config.inputs.source == "assets":
        mask = "Sursa: asset-urile echipei S2_Bucuresti_<lună>_<an> (mozaicuri zilnice, fără nori)."
    else:
        mask = f"Mască de nori: {s2.cloud_score_band} >= {s2.cloud_score_threshold} (Cloud Score+)."
    return [mask, f"Indici: {', '.join(s2.indices)}."]


LAYER = Layer(
    description="Exportă compozitele Sentinel-2 fără nori.",
    credit=_credit,
    plan=planned_exports,
    build=build_composite,
    details=_details,
)


def main(argv: list[str] | None = None) -> int:
    return run(LAYER, argv)


if __name__ == "__main__":
    sys.exit(main())
