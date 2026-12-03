from __future__ import annotations

import csv
import html
import math
from dataclasses import dataclass
from datetime import date
from pathlib import Path

REQUIRED_COLUMNS = ("station", "lat", "lon", "window", "no2_ugm3")
SEASON_WINDOW = "season"

SATELLITE_CREDIT = "Copernicus Sentinel-5P (ESA/KNMI), prin Google Earth Engine"
STATION_CREDIT = "Rețeaua Națională de Monitorizare a Calității Aerului (calitateaer.ro)"


@dataclass(frozen=True)
class StationValue:
    station: str
    lat: float
    lon: float
    window: str  # "season" or the start date of a window, YYYY-MM-DD
    no2_ugm3: float


@dataclass(frozen=True)
class Pair:
    station: str
    window: str
    satellite: float  # S5P tropospheric column, mol/m2
    ground: float  # station concentration, ug/m3


@dataclass(frozen=True)
class Summary:
    n: int
    pearson: float | None
    spearman: float | None


def _number(row: dict[str, str], column: str, line: int) -> float:
    try:
        value = float(row[column].strip().replace(",", "."))
    except (ValueError, AttributeError) as exc:
        raise ValueError(f"Linia {line}: «{column}» nu este un număr: {row[column]!r}") from exc
    if not math.isfinite(value):
        raise ValueError(f"Linia {line}: «{column}» nu este finit.")
    return value


def read_station_csv(path: Path) -> list[StationValue]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        missing = [name for name in REQUIRED_COLUMNS if name not in (reader.fieldnames or [])]
        if missing:
            raise ValueError(
                f"Lipsesc coloane în {path.name}: {', '.join(missing)}. "
                f"Coloane necesare: {', '.join(REQUIRED_COLUMNS)}."
            )
        records: list[StationValue] = []
        seen: set[tuple[str, str]] = set()
        for line, row in enumerate(reader, start=2):
            station = (row["station"] or "").strip()
            window = (row["window"] or "").strip()
            if not station:
                raise ValueError(f"Linia {line}: «station» este gol.")
            lat, lon = _number(row, "lat", line), _number(row, "lon", line)
            if not (-90 <= lat <= 90 and -180 <= lon <= 180):
                raise ValueError(f"Linia {line}: coordonate în afara intervalului ({lat}, {lon}).")
            if window != SEASON_WINDOW:
                try:
                    date.fromisoformat(window)
                except ValueError as exc:
                    raise ValueError(
                        f"Linia {line}: «window» trebuie să fie «{SEASON_WINDOW}» sau o dată "
                        f"YYYY-MM-DD (începutul ferestrei), nu {window!r}."
                    ) from exc
            no2 = _number(row, "no2_ugm3", line)
            if no2 < 0:
                raise ValueError(f"Linia {line}: «no2_ugm3» nu poate fi negativ ({no2}).")
            if (station, window) in seen:
                raise ValueError(f"Linia {line}: {station} apare de două ori pentru {window}.")
            seen.add((station, window))
            records.append(StationValue(station, lat, lon, window, no2))
    if not records:
        raise ValueError(f"{path.name} nu conține nicio linie de date.")
    return records


def pearson(xs: list[float], ys: list[float]) -> float | None:
    if len(xs) != len(ys):
        raise ValueError("Seriile trebuie să aibă aceeași lungime.")
    n = len(xs)
    if n < 3:
        return None
    mean_x, mean_y = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mean_x) ** 2 for x in xs)
    syy = sum((y - mean_y) ** 2 for y in ys)
    if sxx == 0 or syy == 0:
        return None
    sxy = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys))
    return sxy / math.sqrt(sxx * syy)


def _ranks(values: list[float]) -> list[float]:
    order = sorted(range(len(values)), key=lambda i: values[i])
    ranks = [0.0] * len(values)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        for k in range(i, j + 1):
            ranks[order[k]] = (i + j) / 2 + 1
        i = j + 1
    return ranks


def spearman(xs: list[float], ys: list[float]) -> float | None:
    if len(xs) != len(ys):
        raise ValueError("Seriile trebuie să aibă aceeași lungime.")
    return pearson(_ranks(xs), _ranks(ys))


def summarise(pairs: list[Pair]) -> Summary:
    satellite = [pair.satellite for pair in pairs]
    ground = [pair.ground for pair in pairs]
    return Summary(len(pairs), pearson(satellite, ground), spearman(satellite, ground))


def _format(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.2f}"


def render_summary(
    overall: Summary, by_window: dict[str, Summary], year: int, skipped: list[str]
) -> str:
    """Plain-text report in Romanian."""
    lines = [
        f"Comparație NO₂ Sentinel-5P cu stațiile calitateaer.ro, {year}",
        "",
        f"Perechi în corelația generală (stație, decadă; fără rândul «season»): {overall.n}",
        f"Corelație Pearson: {_format(overall.pearson)}",
        f"Corelație Spearman (rang): {_format(overall.spearman)}",
        "",
        "Pe ferestre (corelația între stații, n = numărul de stații):",
    ]
    for window, summary in sorted(by_window.items()):
        lines.append(
            f"  {window}: n={summary.n}, Pearson {_format(summary.pearson)}, "
            f"Spearman {_format(summary.spearman)}"
        )
    if skipped:
        lines += [
            "",
            "Perechi fără valoare satelitară (pixel fără observații): " + ", ".join(skipped),
        ]
    lines += [
        "",
        "Atenție: satelitul măsoară coloana troposferică (mol/m²) pe ~1 km, stațiile măsoară "
        "concentrația la sol (µg/m³) într-un punct, deci doar ordinea și tendința sunt "
        "comparabile, nu valorile. Cu puține stații, corelația este orientativă, nu o validare.",
        f"Surse: {SATELLITE_CREDIT}; {STATION_CREDIT}.",
    ]
    return "\n".join(lines) + "\n"


def _nice_range(values: list[float]) -> tuple[float, float]:
    low, high = min(values), max(values)
    pad = (high - low) * 0.1 or abs(high) * 0.1 or 1.0
    return low - pad, high + pad


def render_scatter_svg(pairs: list[Pair], summary: Summary, year: int) -> str:
    width, height, left, right, top, bottom = 640, 480, 80, 20, 50, 70
    xs = [pair.satellite * 1e6 for pair in pairs]  # umol/m2
    ys = [pair.ground for pair in pairs]
    x_low, x_high = _nice_range(xs)
    y_low, y_high = _nice_range(ys)

    def px(x: float) -> float:
        return left + (x - x_low) / (x_high - x_low) * (width - left - right)

    def py(y: float) -> float:
        return height - bottom - (y - y_low) / (y_high - y_low) * (height - top - bottom)

    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" font-family="sans-serif" font-size="12">',
        f'<rect width="{width}" height="{height}" fill="white"/>',
        f'<text x="{width / 2}" y="24" text-anchor="middle" font-size="15">'
        f"NO₂ satelit vs. stații, {year} (Pearson {_format(summary.pearson)}, "
        f"Spearman {_format(summary.spearman)}, n={summary.n})</text>",
        f'<line x1="{left}" y1="{height - bottom}" x2="{width - right}" y2="{height - bottom}" '
        'stroke="black"/>',
        f'<line x1="{left}" y1="{top}" x2="{left}" y2="{height - bottom}" stroke="black"/>',
        f'<text x="{(left + width - right) / 2}" y="{height - 38}" text-anchor="middle">'
        "NO₂ troposferic Sentinel-5P (µmol/m²)</text>",
        f'<text transform="translate(22 {(top + height - bottom) / 2}) rotate(-90)" '
        'text-anchor="middle">NO₂ la stație (µg/m³)</text>',
        f'<text x="{left}" y="{height - bottom + 16}" text-anchor="middle">{x_low:.0f}</text>',
        f'<text x="{width - right}" y="{height - bottom + 16}" text-anchor="middle">'
        f"{x_high:.0f}</text>",
        f'<text x="{left - 6}" y="{height - bottom}" text-anchor="end">{y_low:.0f}</text>',
        f'<text x="{left - 6}" y="{top + 4}" text-anchor="end">{y_high:.0f}</text>',
    ]
    for pair, x, y in zip(pairs, xs, ys):
        parts.append(f'<circle cx="{px(x):.1f}" cy="{py(y):.1f}" r="4" fill="#2c7bb6"/>')
        parts.append(
            f'<text x="{px(x) + 6:.1f}" y="{py(y) - 5:.1f}" font-size="10">'
            f"{html.escape(pair.station)}</text>"
        )
    parts.append(
        f'<text x="{width / 2}" y="{height - 8}" text-anchor="middle" font-size="10">'
        f"{html.escape(SATELLITE_CREDIT)}; {html.escape(STATION_CREDIT)}</text>"
    )
    parts.append("</svg>")
    return "\n".join(parts) + "\n"
