from datetime import date

from skyhaler_processing.validation_points import (
    INAT_SOURCE,
    distance_to_other,
    filter_points,
    from_gbif,
    from_inat,
    one_per_cell,
    point_in_aoi,
    precision_ok,
    project,
    summary,
    to_geojson,
)

SQUARE = {
    "type": "Polygon",
    "coordinates": [[[26.0, 44.4], [26.1, 44.4], [26.1, 44.5], [26.0, 44.5], [26.0, 44.4]]],
}
CRS = "EPSG:32635"
SURVEY = "ccfe7801-5c44-4df5-90e2-cdffb0d57352"  # alien_plant_ro (allow-listed, GPS survey)


def inat(id_, lat, lon, q="research", acc=10, d="2026-07-01", ob=False, u="ana"):
    return from_inat(
        {"id": id_, "q": q, "d": d, "acc": acc, "ob": ob, "loc": f"{lat},{lon}", "u": u}
    )


def gbif(key, lat, lon, dataset=SURVEY, unc=None, year=2021, who="Botanist"):
    return from_gbif(
        {
            "key": key,
            "datasetKey": dataset,
            "decimalLatitude": lat,
            "decimalLongitude": lon,
            "coordinateUncertaintyInMeters": unc,
            "eventDate": str(year),
            "year": year,
            "recordedBy": who,
        }
    )


def test_parsers():
    api = from_inat(
        {
            "id": 7,
            "location": "44.45,26.05",
            "quality_grade": "research",
            "positional_accuracy": 12,
            "observed_on": "2026-08-01",
            "user": {"login": "ion"},
        }
    )
    assert (api.source, api.lat, api.lon, api.user, api.year) == (
        INAT_SOURCE,
        44.45,
        26.05,
        "ion",
        2026,
    )
    assert api.observed_on == date(2026, 8, 1)

    point = gbif(1, 44.45, 26.05)
    assert point.source == "gbif:alien_plant_ro" and point.quality == "survey"
    assert point.observed_on is None and point.year == 2021  # year-only event date
    assert gbif(2, 44.45, 26.05, dataset="other").quality == "unlisted"


def test_precision_rule_is_the_same_for_every_source():
    survey, phone = gbif(1, 44.45, 26.05), inat(2, 44.45, 26.05, acc=None)
    assert precision_ok(survey, 50) and not precision_ok(phone, 50)
    assert precision_ok(phone, 50, allow_missing_accuracy=True)
    assert not precision_ok(survey, 50, strict_accuracy=True)
    assert not precision_ok(gbif(3, 44.45, 26.05, unc=200), 50)
    assert precision_ok(inat(4, 44.45, 26.05, acc=40), 50)


def test_point_in_aoi():
    assert point_in_aoi(26.05, 44.45, SQUARE)
    assert not point_in_aoi(26.2, 44.45, SQUARE)


def test_filter_steps_and_counts():
    raw = [
        inat(1, 44.45, 26.05),
        inat(2, 44.46, 26.06, q="needs_id"),
        inat(3, 44.47, 26.07, acc=200),
        inat(4, 44.48, 26.08, acc=None),
        inat(5, 44.44, 26.04, ob=True),
        inat(6, 44.45, 26.30),  # outside
        inat(7, 44.45001, 26.05001, acc=5),  # same 100 m cell as 1, more precise
    ]
    result = filter_points(raw, SQUARE, CRS, source=INAT_SOURCE)
    assert [s.kept for s in result.steps] == [7, 6, 4, 3, 2, 1]
    assert [p.external_id for p in result.points] == ["7"]
    assert (result.kept_without_accuracy, result.dropped_without_accuracy) == (0, 1)

    wide = filter_points(raw, SQUARE, CRS, allow_missing_accuracy=True)
    assert {p.external_id for p in wide.points} == {"4", "7"}


def test_survey_points_kept_without_accuracy_and_min_year():
    raw = [
        gbif(1, 44.45, 26.05, year=2020),
        gbif(2, 44.47, 26.07, year=2023),
        gbif(3, 44.46, 26.06, dataset="x"),
    ]
    result = filter_points(raw, SQUARE, CRS)
    assert {p.external_id for p in result.points} == {"1", "2"}
    assert result.kept_without_accuracy == 2
    assert filter_points(raw, SQUARE, CRS, strict_accuracy=True).points == []
    recent = filter_points(raw, SQUARE, CRS, min_year=2023)
    assert [p.external_id for p in recent.points] == ["2"]


def test_one_per_cell_summary_and_independence():
    a = project([inat(1, 44.45, 26.05), inat(2, 44.46, 26.05, u="bob")], CRS)
    assert len(one_per_cell(a, 100.0)) == 2
    stats = summary(a)
    assert stats["n"] == 2 and stats["users"] == 2 and stats["recent"] == 2
    assert 1000 < stats["nn_median_m"] < 1200  # 0.01° latitude ≈ 1.1 km
    b = project([gbif(9, 44.4501, 26.05)], CRS)
    assert distance_to_other(b, a)[0] < 20


def test_to_geojson_properties():
    geojson = to_geojson([inat(9, 44.45, 26.05), gbif(10, 44.46, 26.06)])
    props = [f["properties"] for f in geojson["features"]]
    assert props[0]["source"] == "inaturalist" and props[0]["external_id"] == "9"
    assert props[1]["url"] == "https://www.gbif.org/occurrence/10"
    assert geojson["features"][0]["geometry"]["coordinates"] == [26.05, 44.45]
