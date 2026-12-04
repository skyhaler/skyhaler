from typing import Any

import pytest
import yaml

from skyhaler_processing import config as config_module

# The tests check names, windows and labels, not the analysis year chosen in config.yaml, and are
# written for 2025 dates. Pinning the year here keeps them valid whatever season.year is; the real
# value is checked in test_config.py against processing/config.yaml.
TEST_SEASON_YEAR = 2025


def config_raw(source: str = "gee") -> dict[str, Any]:
    raw = yaml.safe_load(config_module.DEFAULT_CONFIG_PATH.read_text(encoding="utf-8"))
    raw["inputs"] = {"source": source}
    raw["season"]["year"] = TEST_SEASON_YEAR
    return raw


@pytest.fixture(autouse=True)
def _gee_source_by_default(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
):
    path = tmp_path_factory.mktemp("config") / "config.yaml"
    path.write_text(yaml.safe_dump(config_raw("gee")), encoding="utf-8")
    monkeypatch.setattr(config_module, "DEFAULT_CONFIG_PATH", path)
