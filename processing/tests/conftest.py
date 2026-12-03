from typing import Any

import pytest
import yaml

from skyhaler_processing import config as config_module


def config_raw(source: str = "gee") -> dict[str, Any]:
    raw = yaml.safe_load(config_module.DEFAULT_CONFIG_PATH.read_text(encoding="utf-8"))
    raw["inputs"] = {"source": source}
    return raw


@pytest.fixture(autouse=True)
def _gee_source_by_default(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
):
    path = tmp_path_factory.mktemp("config") / "config.yaml"
    path.write_text(yaml.safe_dump(config_raw("gee")), encoding="utf-8")
    monkeypatch.setattr(config_module, "DEFAULT_CONFIG_PATH", path)
