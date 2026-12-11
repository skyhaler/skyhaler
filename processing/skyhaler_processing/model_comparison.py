from __future__ import annotations

from typing import Any

import numpy as np

LOW, MEDIUM, HIGH = 0, 1, 2
SAME_LOW, SAME_MEDIUM, SAME_HIGH, B_HIGHER, A_HIGHER = 1, 2, 3, 4, 5


def risk_classes(
    score: np.ndarray, valid: np.ndarray, low_pct: float = 50.0, high_pct: float = 90.0
) -> np.ndarray:
    """Class 0/1/2 (low/medium/high) from the percentiles of the valid cells; -1 elsewhere."""
    classes = np.full(score.shape, -1, dtype=np.int8)
    if not valid.any():
        raise ValueError("no valid cells to classify")
    edges = np.percentile(score[valid], [low_pct, high_pct])
    # right=True: a value equal to a threshold goes to the lower class. Many cells have score 0
    # (water, buildings), so the p50 threshold can be 0 and these must stay in the low class.
    classes[valid] = np.digitize(score[valid], edges, right=True)
    return classes


def agreement_codes(a_classes: np.ndarray, b_classes: np.ndarray) -> np.ndarray:
    codes = np.zeros(a_classes.shape, dtype=np.uint8)
    both = (a_classes >= 0) & (b_classes >= 0)
    same = both & (a_classes == b_classes)
    codes[same] = a_classes[same] + 1
    codes[both & (b_classes > a_classes)] = B_HIGHER
    codes[both & (b_classes < a_classes)] = A_HIGHER
    return codes


def agreement_stats(
    a_score: np.ndarray, b_score: np.ndarray, a_classes: np.ndarray, b_classes: np.ndarray
) -> dict[str, Any]:
    """Rank correlation, class agreement, Cohen's kappa and overlap of the high class."""
    from scipy.stats import spearmanr  # comes with scikit-learn (the "rf" extra)

    both = (a_classes >= 0) & (b_classes >= 0)
    n = int(both.sum())
    matrix = np.zeros((3, 3), dtype=np.int64)
    np.add.at(matrix, (a_classes[both].astype(int), b_classes[both].astype(int)), 1)
    observed = np.trace(matrix) / n
    expected = float((matrix.sum(axis=1) * matrix.sum(axis=0)).sum()) / n**2
    kappa = 1.0 if expected == 1.0 else (observed - expected) / (1.0 - expected)
    high_union = matrix[HIGH, :].sum() + matrix[:, HIGH].sum() - matrix[HIGH, HIGH]
    return {
        "n_cells": n,
        "spearman": round(float(spearmanr(a_score[both], b_score[both])[0]), 3),
        "agreement": round(float(observed), 3),
        "kappa": round(float(kappa), 3),
        "high_overlap": round(float(matrix[HIGH, HIGH] / high_union), 3) if high_union else 0.0,
        "matrix_a_rows_b_cols": matrix.tolist(),
    }
