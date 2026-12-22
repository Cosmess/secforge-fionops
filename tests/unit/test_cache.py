from __future__ import annotations

import stat
from datetime import timedelta
from pathlib import Path

from secforge_finops.cache.store import CacheStore, cache_key
from tests.conftest import FakeClock


def test_key_is_canonical_and_scoped() -> None:
    a = cache_key("GetCostAndUsage", {"b": 1, "a": 2}, "111122223333")
    b = cache_key("GetCostAndUsage", {"a": 2, "b": 1}, "111122223333")
    other_account = cache_key("GetCostAndUsage", {"a": 2, "b": 1}, "444455556666")
    other_api = cache_key("GetTags", {"a": 2, "b": 1}, "111122223333")
    assert a == b
    assert len({a, other_account, other_api}) == 3


def test_round_trip_keeps_amounts_as_text(cache: CacheStore) -> None:
    payload = [{"Total": {"UnblendedCost": {"Amount": "0.1000000001", "Unit": "USD"}}}]
    cache.put("k", "GetCostAndUsage", payload, timedelta(hours=1))
    assert cache.get("k") == payload


def test_expiry(cache: CacheStore, clock: FakeClock) -> None:
    cache.put("k", "api", {"x": 1}, timedelta(hours=1))
    clock.now += timedelta(minutes=59)
    assert cache.get("k") == {"x": 1}
    clock.now += timedelta(minutes=1)
    assert cache.get("k") is None
    assert cache.purge_expired() == 1


def test_missing_key(cache: CacheStore) -> None:
    assert cache.get("nao-existe") is None


def test_file_and_dir_are_private(tmp_path: Path, clock: FakeClock) -> None:
    path = tmp_path / "estado" / "cache.db"
    CacheStore(path, clock=clock).close()
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
