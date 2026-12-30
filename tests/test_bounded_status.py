import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from threading import Event
from typing import cast
from unittest.mock import Mock

import pytest

from custom_components.ede.core.history import HistoryError, HistoryRecord, SQLiteHistory
from custom_components.ede.runtime import Runtime


def test_online_snapshot_is_consistent_and_read_only(tmp_path: Path) -> None:
    path = tmp_path / "history.sqlite3"
    live = SQLiteHistory(path)
    original = HistoryRecord("delivery", "synthetic", "first", 1, 1, {"value": 1})
    live.write((original,))
    with SQLiteHistory.read_snapshot(path) as snapshot:
        live.write((HistoryRecord("delivery", "synthetic", "second", 2, 2, {"value": 2}),))
        assert snapshot.read("delivery") == (original,)
        with pytest.raises(HistoryError):
            snapshot.write((original,))
    assert len(live.read("delivery")) == 2
    assert not list(tmp_path.glob("ede-read-*"))
    with (
        pytest.raises(HistoryError, match="budget"),
        SQLiteHistory.read_snapshot(path, timeout=0),
    ):
        pytest.fail("expired snapshot should not be opened")
    assert not list(tmp_path.glob("ede-read-*"))
    live.close()


def test_live_status_and_worker_do_not_wait_for_history() -> None:
    async def test() -> None:
        runtime = object.__new__(Runtime)
        runtime.hass = cast(object, Mock(loop=asyncio.get_running_loop()))  # type: ignore[assignment]
        runtime._closed = False
        runtime.error = None
        runtime._executor = ThreadPoolExecutor(max_workers=1)
        runtime._reader = ThreadPoolExecutor(max_workers=1)
        runtime._history_job = None
        runtime._lock = asyncio.Lock()
        runtime._registry = Mock()
        runtime.descriptors = ()
        runtime.states = {}
        runtime._mappings = {}
        entered = Event()
        release = Event()

        def current() -> tuple[dict[str, object], dict[str, str]]:
            return {"through": datetime.now(UTC).isoformat(), "sources": [], "inputs": []}, {}

        def history(
            scopes: dict[str, str], logical: tuple[str, ...], at: datetime
        ) -> dict[str, object]:
            entered.set()
            if not release.wait(3):
                raise AssertionError("history test timed out")
            return {"sources": {}, "inputs": {}}

        runtime._status_snapshot = current  # type: ignore[method-assign]
        runtime._historical_status = history  # type: ignore[method-assign]
        try:
            task = asyncio.create_task(runtime.status())
            assert await asyncio.to_thread(entered.wait, 1)
            status = await asyncio.wait_for(runtime.status(include_history=False), 0.5)
            assert "history_error" not in status
            assert (
                await asyncio.wait_for(runtime._job(lambda: "live reports"), 0.5) == "live reports"
            )
            assert "busy" in str((await runtime.status())["history_error"])
            release.set()
            assert "history_error" not in await task
        finally:
            release.set()
            runtime._reader.shutdown(wait=True)
            runtime._executor.shutdown(wait=True)

    asyncio.run(test())


def test_historical_summary_preserves_existing_metrics(tmp_path: Path) -> None:
    from dataclasses import asdict
    from zoneinfo import ZoneInfo

    from custom_components.ede.core.health import HealthMonitor
    from custom_components.ede.core.reliability import Period, ReliabilityMonitor

    path = tmp_path / "history.sqlite3"
    live = SQLiteHistory(path)
    now = datetime.now(UTC)
    logical = ("custom.synthetic",)
    scopes = {"mapping.synthetic": "synthetic-scope"}
    runtime = object.__new__(Runtime)
    runtime.path = path
    runtime.zone = ZoneInfo("UTC")
    try:
        expected_sources = {
            key: {
                period.value: asdict(ReliabilityMonitor(live).summary(scope, period, now))
                for period in Period
            }
            for key, scope in scopes.items()
        }
        expected_inputs = {
            key: {
                period.value: asdict(HealthMonitor(live).summary(key, "publication", period, now))
                for period in Period
            }
            for key in logical
        }
        assert runtime._historical_status(scopes, logical, now) == {
            "sources": expected_sources,
            "inputs": expected_inputs,
        }
    finally:
        live.close()
