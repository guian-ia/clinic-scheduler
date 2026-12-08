from __future__ import annotations

import os
from collections.abc import Iterator

import pytest

from app.config.settings import clear_settings_cache

os.environ.setdefault("ENV", "test")


@pytest.fixture(autouse=True)
def _reset_settings_cache() -> Iterator[None]:
    clear_settings_cache()
    yield
    clear_settings_cache()
