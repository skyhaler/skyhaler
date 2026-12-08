import numpy as np
import pytest

from skyhaler_processing.model_comparison import (
    A_HIGHER,
    B_HIGHER,
    agreement_codes,
    agreement_stats,
    risk_classes,
)


def _classes(score: np.ndarray) -> np.ndarray:
    return risk_classes(score, np.ones(score.shape, dtype=bool))


def test_identical_maps_agree_fully() -> None:
    pytest.importorskip("scipy")
    score = np.linspace(0, 1, 100).reshape(10, 10)
    classes = _classes(score)
    stats = agreement_stats(score, score, classes, classes)
    assert stats["agreement"] == 1.0
    assert stats["kappa"] == 1.0
    assert stats["spearman"] == 1.0
    assert set(np.unique(agreement_codes(classes, classes))) <= {1, 2, 3}


def test_reversed_maps_disagree() -> None:
    pytest.importorskip("scipy")
    score = np.linspace(0, 1, 100)
    a, b = _classes(score), _classes(score[::-1])
    stats = agreement_stats(score, score[::-1], a, b)
    assert stats["spearman"] == -1.0
    assert stats["agreement"] < 0.1
    codes = agreement_codes(a, b)
    assert (codes == B_HIGHER).any()
    assert (codes == A_HIGHER).any()


def test_cells_outside_the_valid_mask_stay_zero() -> None:
    score = np.linspace(0, 1, 16).reshape(4, 4)
    valid = np.ones(score.shape, dtype=bool)
    valid[0, 0] = False
    classes = risk_classes(score, valid)
    assert classes[0, 0] == -1
    assert agreement_codes(classes, classes)[0, 0] == 0


def test_cells_tied_at_the_threshold_stay_in_the_low_class() -> None:
    score = np.concatenate([np.zeros(60), np.linspace(0.1, 1, 40)])
    classes = _classes(score)
    assert (classes[:60] == 0).all()
    assert classes[-1] == 2
