import importlib.util
import math
from pathlib import Path
from typing import Any

import pytest

from skyhaler_processing import stations
from skyhaler_processing.config import Config, load_config
from skyhaler_processing.stations import Pair, Summary

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
HEADER = "station,lat,lon,window,no2_ugm3\n"


def _write(tmp_path: Path, body: str, header: str = HEADER) -> Path:
    path = tmp_path / "stations.csv"
    path.write_text(header + body, encoding="utf-8")
    return path


@pytest.fixture(scope="module")
def script() -> Any:
    spec = importlib.util.spec_from_file_location(
        "compare_no2_stations", SCRIPTS / "compare_no2_stations.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def config() -> Config:
    return load_config(dotenv_path=None)


# --------------------------------------------------------------------------------- CSV


def test_reads_stations_with_decimal_comma_and_bom(tmp_path: Path) -> None:
    path = tmp_path / "stations.csv"
    path.write_text(
        "﻿" + HEADER + 'A,44.4,26.1,2025-07-01,"31,5"\nA,44.4,26.1,season,28\n',
        encoding="utf-8",
    )
    records = stations.read_station_csv(path)
    assert [r.no2_ugm3 for r in records] == [31.5, 28.0]
    assert records[1].window == "season"


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ("A,44.4,26.1,2025-07-01,abc\n", "nu este un număr"),
        ("A,95,26.1,2025-07-01,30\n", "în afara intervalului"),
        ("A,44.4,26.1,iulie,30\n", "«window» trebuie"),
        ("A,44.4,26.1,2025-07-01,-3\n", "nu poate fi negativ"),
        (",44.4,26.1,2025-07-01,30\n", "«station» este gol"),
        ("A,44.4,26.1,2025-07-01,30\nA,44.4,26.1,2025-07-01,31\n", "de două ori"),
        ("A,44.4,26.1,2025-07-01,nan\n", "nu este finit"),
    ],
)
def test_bad_rows_are_rejected_with_the_line_number(
    tmp_path: Path, body: str, message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        stations.read_station_csv(_write(tmp_path, body))


def test_missing_columns_and_empty_file(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="Lipsesc coloane.*no2_ugm3"):
        stations.read_station_csv(
            _write(tmp_path, "A,44.4,26.1,season\n", "station,lat,lon,window\n")
        )
    with pytest.raises(ValueError, match="nicio linie de date"):
        stations.read_station_csv(_write(tmp_path, ""))


# ---------------------------------------------------------------------------- statistics


def test_pearson_matches_a_known_value_and_perfect_lines() -> None:
    assert stations.pearson([1, 2, 3, 4], [2, 4, 6, 8]) == pytest.approx(1.0)
    assert stations.pearson([1, 2, 3, 4], [8, 6, 4, 2]) == pytest.approx(-1.0)
    xs, ys = [1.0, 2.0, 3.0, 4.0, 5.0], [2.0, 1.0, 4.0, 3.0, 5.0]
    assert stations.pearson(xs, ys) == pytest.approx(0.8)


def test_spearman_ignores_the_scale_and_handles_ties() -> None:
    assert stations.spearman([1, 2, 3, 4], [1, 10, 100, 1000]) == pytest.approx(1.0)
    ranks = stations._ranks([10.0, 20.0, 20.0, 30.0])
    assert ranks == [1.0, 2.5, 2.5, 4.0]
    assert stations.spearman([1, 2, 2, 3], [1, 2, 2, 3]) == pytest.approx(1.0)


def test_correlation_is_undefined_for_few_or_constant_points() -> None:
    assert stations.pearson([1, 2], [1, 2]) is None
    assert stations.pearson([1, 1, 1], [1, 2, 3]) is None
    assert stations.spearman([1, 2, 3], [5, 5, 5]) is None
    with pytest.raises(ValueError, match="aceeași lungime"):
        stations.pearson([1, 2, 3], [1, 2])


def test_summarise_counts_pairs() -> None:
    pairs = [Pair("A", "season", 1e-4 * (i + 1), 10.0 * (i + 1)) for i in range(4)]
    summary = stations.summarise(pairs)
    assert summary.n == 4
    assert summary.pearson == pytest.approx(1.0)
    assert summary.spearman == pytest.approx(1.0)


# -------------------------------------------------------------------------------- output


def test_summary_is_romanian_states_the_limits_and_credits_sources() -> None:
    text = stations.render_summary(
        Summary(8, 0.62, None), {"2025-07-01": Summary(4, None, None)}, 2025, ["B (season)"]
    )
    assert "Corelație Pearson: 0.62" in text
    assert "Corelație Spearman (rang): n/a" in text
    assert "2025-07-01: n=4" in text
    assert "B (season)" in text
    assert "doar ordinea și tendința" in text
    assert "Copernicus Sentinel-5P" in text and "calitateaer.ro" in text


def test_scatter_svg_has_labels_points_and_escapes_station_names() -> None:
    pairs = [Pair("A<b>", "season", 1.0e-4, 30.0), Pair("C", "season", 1.4e-4, 45.0)]
    svg = stations.render_scatter_svg(pairs, Summary(2, None, None), 2025)
    assert svg.startswith("<svg") and svg.rstrip().endswith("</svg>")
    assert svg.count("<circle") == 2
    assert "A&lt;b&gt;" in svg and "A<b>" not in svg
    assert "µmol/m²" in svg and "µg/m³" in svg and "calitateaer.ro" in svg
    assert "nan" not in svg


def test_scatter_svg_copes_with_identical_values() -> None:
    pairs = [Pair("A", "season", 1.0e-4, 30.0), Pair("B", "season", 1.0e-4, 30.0)]
    svg = stations.render_scatter_svg(pairs, Summary(2, None, None), 2025)
    assert "nan" not in svg and "inf" not in svg
    assert math.isfinite(stations._nice_range([30.0, 30.0])[0])


# ------------------------------------------------------------------------------- script


def test_windows_map_to_asset_names(script: Any, config: Config) -> None:
    names = script.asset_names_by_window(config)
    assert names["season"] == "s5p_2025_season_0701_0930"
    assert names["2025-07-01"] == "s5p_2025_dekad_0701_0710"
    assert names["2025-09-21"] == "s5p_2025_dekad_0921_0930"
    assert len(names) == 10


def test_unknown_window_lists_the_valid_ones(script: Any, config: Config) -> None:
    records = [stations.StationValue("A", 44.4, 26.1, "2025-07-02", 30.0)]
    with pytest.raises(ValueError, match="Ferestre necunoscute: 2025-07-02.*2025-07-01"):
        script.group_by_window(records, script.asset_names_by_window(config))


def test_extract_values_handles_masked_pixels() -> None:
    from skyhaler_processing.sentinel5p import VALUE_BAND

    script = _load()
    info = {
        "features": [
            {"properties": {"station": "A", "first": 1.2e-4}},
            {"properties": {"station": "B", "first": None}},
            {"properties": {"station": "C", VALUE_BAND: 9e-5}},
        ]
    }
    assert script.extract_values(info) == {"A": 1.2e-4, "B": None, "C": 9e-5}


def _load() -> Any:
    spec = importlib.util.spec_from_file_location(
        "compare_no2_stations_b", SCRIPTS / "compare_no2_stations.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_check_validates_the_csv_without_earth_engine(
    script: Any, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = _write(tmp_path, "A,44.4,26.1,2025-07-01,30\nA,44.4,26.1,season,28\n")
    assert script.main([str(path), "--check"]) == 0
    out = capsys.readouterr().out
    assert "2 valori de la 1 stații, 2 ferestre" in out
    assert "--check" in out


def test_check_reports_a_bad_window_with_exit_code_1(
    script: Any, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = _write(tmp_path, "A,44.4,26.1,2025-07-02,30\n")
    assert script.main([str(path), "--check"]) == 1
    assert "Ferestre necunoscute" in capsys.readouterr().err


def test_check_reports_a_missing_file(
    script: Any, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert script.main([str(tmp_path / "nope.csv"), "--check"]) == 1
    assert "EROARE" in capsys.readouterr().err


def test_overall_figures_leave_out_the_season_rows(script: Any, tmp_path: Path) -> None:
    pairs = [
        Pair("A", "2025-07-01", 1.0e-4, 30.0),
        Pair("B", "2025-07-01", 1.3e-4, 41.0),
        Pair("C", "2025-07-01", 9e-5, 25.0),
        Pair("A", "season", 1.0e-4, 30.0),
        Pair("B", "season", 1.3e-4, 41.0),
        Pair("C", "season", 9e-5, 25.0),
    ]
    script.write_results(tmp_path / "out", pairs, [], 2025)
    summary = (tmp_path / "out" / "summary.txt").read_text(encoding="utf-8")
    assert "fără rândul «season»): 3" in summary  # three dekad pairs, not six
    assert "  season: n=3" in summary  # the season row is still reported on its own


def test_write_results_creates_the_three_files(script: Any, tmp_path: Path) -> None:
    pairs = [
        Pair("A", "season", 1.0e-4, 30.0),
        Pair("B", "season", 1.3e-4, 41.0),
        Pair("C", "season", 9e-5, 25.0),
    ]
    script.write_results(tmp_path / "out", pairs, [], 2025)
    out = tmp_path / "out"
    assert (out / "pairs.csv").read_text(encoding="utf-8").splitlines()[0] == (
        "station,window,no2_s5p_mol_m2,no2_station_ugm3"
    )
    assert "Corelație Pearson" in (out / "summary.txt").read_text(encoding="utf-8")
    assert (out / "scatter.svg").read_text(encoding="utf-8").startswith("<svg")
