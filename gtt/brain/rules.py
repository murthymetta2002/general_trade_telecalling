"""Loads config/business_rules.yaml once."""
from __future__ import annotations

from functools import lru_cache

import yaml

from gtt import config


@lru_cache(maxsize=1)
def rules() -> dict:
    with open(config.CONFIG_DIR / "business_rules.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f)
