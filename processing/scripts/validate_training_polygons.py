#!/usr/bin/env python
"""Read-only quality and D002 target report for loaded training polygons."""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from contextlib import closing
from typing import Any

import psycopg2

from skyhaler_processing.loader import get_database_url
from skyhaler_processing.training import (
    ALLOWED_LABELS,
    CLASS_GROUPS,
    NEGATIVE_CLASS_MINIMUMS,
    NEGATIVE_TARGET,
    RUDERAL_TARGET,
)

NEGATIVE_LABELS = tuple(label for label, group in CLASS_GROUPS.items() if group == "negative")
CLASS_GROUP_SQL = f"""
    CASE
        WHEN label = 'ruderal' THEN 'positive'
        WHEN label IN ({", ".join(repr(label) for label in NEGATIVE_LABELS)}) THEN 'negative'
        ELSE 'unknown'
    END
"""


def _rows(cur: Any, query: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
    cur.execute(query, params)
    names = [column.name for column in cur.description]
    return [dict(zip(names, row)) for row in cur.fetchall()]


def _where(conditions: list[str], alias: str | None = None) -> str:
    if not conditions:
        return ""
    prefix = f"{alias}." if alias else ""
    return "WHERE " + " AND ".join(f"{prefix}{condition}" for condition in conditions)


def build_report(
    conn: Any,
    *,
    source_dataset: str | None = None,
    waived_sectors: tuple[str, ...] = (),
) -> dict[str, Any]:
    conditions = ["source_dataset = %s"] if source_dataset is not None else []
    params: tuple[Any, ...] = (source_dataset,) if source_dataset is not None else ()
    where = _where(conditions)
    tp_where = _where(conditions, "tp")
    join_filter = "AND tp.source_dataset = %s" if source_dataset is not None else ""
    both_conditions = (
        ["a.source_dataset = %s", "b.source_dataset = %s"] if source_dataset is not None else []
    )
    both_where = _where(both_conditions)
    both_params = (source_dataset, source_dataset) if source_dataset is not None else ()
    invalid_where = _where(
        [
            *conditions,
            "(NOT ST_IsValid(geom) OR ST_IsEmpty(geom) OR GeometryType(geom) <> 'POLYGON')",
        ]
    )
    wrong_srid_where = _where([*conditions, "ST_SRID(geom) <> 4326"])
    unknown_labels_where = _where([*conditions, "NOT (label = ANY(%s))"])
    null_splits_where = _where([*conditions, "split IS NULL"])
    outside_sector_conditions = [
        *(["tp.source_dataset = %s"] if source_dataset is not None else []),
        "NOT EXISTS (SELECT 1 FROM sectors s WHERE ST_Intersects(tp.geom, s.geom))",
    ]
    outside_sectors_where = _where(outside_sector_conditions)

    with conn.cursor() as cur:
        totals = _rows(
            cur,
            f"""
            SELECT count(*) AS polygons, count(DISTINCT block_id) AS blocks
            FROM training_polygons {where}
            """,
            params,
        )[0]
        labels = _rows(
            cur,
            f"""
            SELECT label, count(*) AS count FROM training_polygons
            {where} GROUP BY label ORDER BY label
            """,
            params,
        )
        splits = _rows(
            cur,
            f"""
            SELECT split, count(*) AS count FROM training_polygons
            {where} GROUP BY split ORDER BY split
            """,
            params,
        )
        label_splits = _rows(
            cur,
            f"""
            SELECT label, split, count(*) AS count FROM training_polygons
            {where} GROUP BY label, split ORDER BY label, split
            """,
            params,
        )
        sources = _rows(
            cur,
            f"""
            SELECT source_image, count(*) AS count FROM training_polygons
            {where} GROUP BY source_image ORDER BY source_image
            """,
            params,
        )
        authors = _rows(
            cur,
            f"""
            SELECT labelled_by, count(*) AS count FROM training_polygons
            {where} GROUP BY labelled_by ORDER BY labelled_by
            """,
            params,
        )
        sectors = _rows(
            cur,
            f"""
            SELECT s.name, count(tp.id) AS count
            FROM sectors s
            LEFT JOIN training_polygons tp
              ON ST_Intersects(tp.geom, s.geom) {join_filter}
            GROUP BY s.id, s.name ORDER BY s.name
            """,
            params,
        )
        sector_groups = _rows(
            cur,
            f"""
            SELECT s.name AS sector, {CLASS_GROUP_SQL} AS class_group, count(tp.id) AS count
            FROM sectors s
            LEFT JOIN training_polygons tp
              ON ST_Intersects(tp.geom, s.geom) {join_filter}
            GROUP BY s.id, s.name, class_group
            HAVING count(tp.id) > 0
            ORDER BY s.name, class_group
            """,
            params,
        )
        outside_sectors = _rows(
            cur,
            f"""
            SELECT tp.id, tp.label FROM training_polygons tp
            {outside_sectors_where}
            ORDER BY tp.id
            """,
            params,
        )
        multiple_sectors = _rows(
            cur,
            f"""
            SELECT tp.id, tp.label, array_agg(s.name ORDER BY s.name) AS sectors
            FROM training_polygons tp
            JOIN sectors s ON ST_Intersects(tp.geom, s.geom)
            {tp_where}
            GROUP BY tp.id, tp.label HAVING count(s.id) > 1 ORDER BY tp.id
            """,
            params,
        )

        invalid = _rows(
            cur,
            f"""
            SELECT id, label, GeometryType(geom) AS geometry_type,
                   ST_IsEmpty(geom) AS empty, ST_IsValidReason(geom) AS reason
            FROM training_polygons
            {invalid_where}
            ORDER BY id
            """,
            params,
        )
        wrong_srid = _rows(
            cur,
            f"""
            SELECT id, label, ST_SRID(geom) AS srid FROM training_polygons
            {wrong_srid_where}
            ORDER BY id
            """,
            params,
        )
        unknown_labels = _rows(
            cur,
            f"""
            SELECT id, label FROM training_polygons
            {unknown_labels_where}
            ORDER BY id
            """,
            (*params, list(ALLOWED_LABELS)),
        )
        null_splits = _rows(
            cur,
            f"""
            SELECT id, label FROM training_polygons
            {null_splits_where}
            ORDER BY id
            """,
            params,
        )
        duplicates = _rows(
            cur,
            f"""
            SELECT source_dataset, source_feature_id, count(*) AS count
            FROM training_polygons {where}
            GROUP BY source_dataset, source_feature_id HAVING count(*) > 1
            ORDER BY source_dataset, source_feature_id
            """,
            params,
        )
        block_leaks = _rows(
            cur,
            f"""
            SELECT block_id, array_agg(DISTINCT split ORDER BY split) AS splits, count(*) AS count
            FROM training_polygons {where}
            GROUP BY block_id HAVING count(DISTINCT split) > 1 ORDER BY block_id
            """,
            params,
        )
        missing_splits = _rows(
            cur,
            f"""
            SELECT label,
                   bool_or(split = 'train') AS has_train,
                   bool_or(split = 'test') AS has_test
            FROM training_polygons {where}
            GROUP BY label HAVING count(DISTINCT split) < 2 ORDER BY label
            """,
            params,
        )

        overlap_from = f"""
            FROM training_polygons a
            JOIN training_polygons b
              ON a.id < b.id AND a.geom && b.geom AND ST_Intersects(a.geom, b.geom)
            {both_where}
        """
        positive_negative_overlaps = _rows(
            cur,
            f"""
            SELECT CASE WHEN a.label = 'ruderal' THEN a.id ELSE b.id END AS positive_id,
                   CASE WHEN a.label = 'ruderal' THEN b.id ELSE a.id END AS negative_id,
                   round(ST_Area(ST_Transform(ST_Intersection(a.geom, b.geom), 32635))::numeric, 3)
                       AS area_m2
            {overlap_from}
            {"AND" if both_where else "WHERE"}
              ((a.label = 'ruderal' AND
                b.label IN ({", ".join(repr(label) for label in NEGATIVE_LABELS)})) OR
               (b.label = 'ruderal' AND
                a.label IN ({", ".join(repr(label) for label in NEGATIVE_LABELS)})))
              AND ST_Area(ST_Transform(ST_Intersection(a.geom, b.geom), 32635)) > 1.0
            ORDER BY positive_id, negative_id
            """,
            both_params,
        )
        same_group_overlaps = _rows(
            cur,
            f"""
            SELECT a.id AS first_id, b.id AS second_id, a.label AS first_label,
                   b.label AS second_label,
                   round(ST_Area(ST_Transform(ST_Intersection(a.geom, b.geom), 32635))::numeric, 3)
                       AS area_m2
            {overlap_from}
            {"AND" if both_where else "WHERE"}
              (CASE WHEN a.label = 'ruderal' THEN 'positive' ELSE 'negative' END) =
              (CASE WHEN b.label = 'ruderal' THEN 'positive' ELSE 'negative' END)
              AND ST_Area(ST_Transform(ST_Intersection(a.geom, b.geom), 32635)) > 1.0
            ORDER BY a.id, b.id
            """,
            both_params,
        )

    label_counts = Counter({row["label"]: row["count"] for row in labels})
    group_counts = {
        group: sum(
            count for label, count in label_counts.items() if CLASS_GROUPS.get(label) == group
        )
        for group in ("positive", "negative")
    }
    shortfalls = []
    for label, target in [("ruderal", RUDERAL_TARGET), *NEGATIVE_CLASS_MINIMUMS.items()]:
        actual = label_counts[label]
        if actual < target:
            shortfalls.append({"kind": "label", "name": label, "actual": actual, "target": target})
    if group_counts["negative"] < NEGATIVE_TARGET:
        shortfalls.append(
            {
                "kind": "class_group",
                "name": "negative",
                "actual": group_counts["negative"],
                "target": NEGATIVE_TARGET,
            }
        )

    zero_sectors = [row["name"] for row in sectors if not row["count"]]
    unwaived_zero_sectors = [name for name in zero_sectors if name not in waived_sectors]
    checks = {
        "invalid_geometry": invalid,
        "wrong_srid": wrong_srid,
        "unknown_labels": unknown_labels,
        "null_splits": null_splits,
        "duplicate_source_features": duplicates,
        "block_split_leaks": block_leaks,
        "labels_missing_split": missing_splits,
        "positive_negative_overlaps": positive_negative_overlaps,
    }
    return {
        "source_dataset": source_dataset,
        "total_polygons": totals["polygons"],
        "distinct_blocks": totals["blocks"],
        "by_label": labels,
        "by_class_group": [
            {"class_group": group, "count": count} for group, count in group_counts.items()
        ],
        "by_split": splits,
        "by_label_split": label_splits,
        "by_sector": [{**row, "waived": row["name"] in waived_sectors} for row in sectors],
        "by_sector_class_group": sector_groups,
        "by_source_image": sources,
        "by_labelled_by": authors,
        "outside_sectors": outside_sectors,
        "multiple_sectors": multiple_sectors,
        "target_shortfalls": shortfalls,
        "zero_sectors": zero_sectors,
        "checks": checks,
        "warnings": {
            "same_class_overlaps": same_group_overlaps,
            "unwaived_zero_sectors": unwaived_zero_sectors,
        },
        "failed": any(checks.values()),
        "strict_targets_failed": bool(shortfalls or unwaived_zero_sectors),
    }


def _print_counts(title: str, rows: list[dict[str, Any]], key: str) -> None:
    print(f"\n{title}")
    if not rows:
        print("  (niciun rezultat)")
    for row in rows:
        print(f"  {row[key]}: {row['count']}")


def render_text(report: dict[str, Any]) -> str:
    lines = [
        f"Poligoane totale: {report['total_polygons']}",
        f"Blocuri distincte: {report['distinct_blocks']}",
    ]
    for title, key in [
        ("Pe clasă", "by_label"),
        ("Pe grup de clasă", "by_class_group"),
        ("Împărțire train/test", "by_split"),
        ("Clasă × împărțire", "by_label_split"),
        ("Pe sector", "by_sector"),
        ("Sector × grup de clasă", "by_sector_class_group"),
        ("Pe imagine sursă", "by_source_image"),
        ("Pe etichetator", "by_labelled_by"),
    ]:
        names = {
            "by_class_group": "class_group",
            "by_label_split": "label",
            "by_sector": "name",
            "by_sector_class_group": "sector",
            "by_source_image": "source_image",
            "by_labelled_by": "labelled_by",
        }
        rows = report[key]
        lines.append(f"\n{title}")
        if not rows:
            lines.append("  (niciun rezultat)")
        for row in rows:
            details = []
            if key == "by_label_split":
                details.append(str(row["split"]))
            if key == "by_sector_class_group":
                details.append(str(row["class_group"]))
            if key == "by_sector" and row["waived"]:
                details.append("scutit explicit")
            suffix = f" ({', '.join(details)})" if details else ""
            lines.append(f"  {row[names.get(key, key[3:])]}{suffix}: {row['count']}")

    lines.append("\nSectoare și acoperire")
    lines.append(f"  Poligoane în afara sectoarelor: {len(report['outside_sectors'])}")
    lines.append(f"  Poligoane în mai multe sectoare: {len(report['multiple_sectors'])}")
    lines.append("\nȚinte D002")
    if report["target_shortfalls"]:
        for row in report["target_shortfalls"]:
            lines.append(f"  Lipsă {row['name']}: {row['actual']}/{row['target']}")
    else:
        lines.append("  Toate țintele minime sunt îndeplinite")
    for name in report["warnings"]["unwaived_zero_sectors"]:
        lines.append(f"  Sector fără poligoane: {name}")

    lines.append("\nProbleme")
    problem_names = {
        "invalid_geometry": "geometrii invalide/goale/non-poligon",
        "wrong_srid": "SRID greșit",
        "unknown_labels": "etichete necunoscute",
        "null_splits": "împărțire NULL",
        "duplicate_source_features": "identificatori duplicați",
        "block_split_leaks": "blocuri prezente în train și test",
        "labels_missing_split": "clase absente din train sau test",
        "positive_negative_overlaps": "suprapuneri pozitiv–negativ peste 1 m²",
    }
    for key, title in problem_names.items():
        rows = report["checks"][key]
        lines.append(f"  {title}: {len(rows)}")
        for row in rows:
            lines.append(f"    {json.dumps(row, ensure_ascii=False, default=str)}")
    same_class = report["warnings"]["same_class_overlaps"]
    lines.append(f"  Avertisment — suprapuneri în același grup: {len(same_class)}")
    for row in same_class:
        lines.append(f"    {json.dumps(row, ensure_ascii=False, default=str)}")
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-dataset")
    parser.add_argument("--format", choices=("text", "json"), default="text")
    parser.add_argument("--strict-targets", action="store_true")
    parser.add_argument("--waive-sector", action="append", default=[])
    parser.add_argument("--database-url")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        with closing(psycopg2.connect(get_database_url(args.database_url))) as conn:
            conn.set_session(readonly=True, autocommit=True)
            report = build_report(
                conn,
                source_dataset=args.source_dataset,
                waived_sectors=tuple(args.waive_sector),
            )
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    if args.format == "json":
        print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    else:
        print(render_text(report))
    if report["failed"] or (args.strict_targets and report["strict_targets_failed"]):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
