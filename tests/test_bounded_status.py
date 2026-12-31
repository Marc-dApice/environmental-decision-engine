import asyncio
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from threading import Event
from typing import cast
from unittest.mock import Mock

import pytest

from custom_components.ede.core.history import HistoryError, HistoryRecord, SQLiteHistory
from custom_components.ede.runtime import Reports, Runtime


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
        runtime._reports = deque()
        runtime._gap = False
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


def test_observation_batches_release_lock_and_pending_consumer_is_withheld(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Continuous synthetic reports may not monopolise current-status reads."""
    import time
    from datetime import timedelta
    from types import SimpleNamespace

    async def test() -> None:
        loop = asyncio.get_running_loop()
        runtime = object.__new__(Runtime)
        runtime.hass = Mock(loop=loop)
        runtime.entry = Mock()
        runtime.entry.async_create_background_task.side_effect = (
            lambda hass, coro, name: loop.create_task(coro)
        )
        runtime._closed = False
        runtime.error = None
        runtime._executor = ThreadPoolExecutor(max_workers=1)
        runtime._lock = asyncio.Lock()
        runtime._registry = Mock()
        runtime.descriptors = ()
        runtime.states = {}
        runtime._mappings = {}
        runtime._reports = deque([("0", None, datetime.now(UTC), None)])
        runtime._gap = False
        runtime._native_snapshot = ()
        runtime._timer = None
        runtime._task = None
        runtime._poll_interval = timedelta(seconds=5)
        runtime._monitor = Mock()
        runtime.document = Mock(
            revision="synthetic", logical_inputs=(SimpleNamespace(identifier="input.synthetic"),)
        )
        runtime._clock = datetime.now(UTC)
        entered = asyncio.Event()
        processed: list[str] = []
        connections = Mock()
        runtime.connections = connections
        monkeypatch.setattr(runtime, "_policy_samples", Mock(return_value=()))
        monkeypatch.setattr(runtime, "_notify_entities", Mock())
        monkeypatch.setattr(
            runtime,
            "_status_snapshot",
            Mock(
                return_value=(
                    {"through": runtime._clock.isoformat(), "sources": [], "inputs": []},
                    {},
                )
            ),
        )
        snapshot = Mock()
        consumer = Mock(return_value=snapshot)
        monkeypatch.setattr(runtime, "_consumer_snapshot", consumer)

        def timer(hass: object, delay: float, callback: object) -> object:
            handle = loop.call_later(delay, callback)  # type: ignore[arg-type]
            return handle.cancel

        monkeypatch.setattr("custom_components.ede.runtime.async_call_later", timer)

        def take(
            reports: Reports, *args: object
        ) -> tuple[dict[str, object], None, tuple[()], tuple[()]]:
            processed.extend(report[0] for report in reports)
            loop.call_soon_threadsafe(entered.set)
            time.sleep(0.05)
            if len(processed) < 20:
                loop.call_soon_threadsafe(
                    runtime._reports.append, (str(len(processed)), None, datetime.now(UTC), None)
                )
            return {}, None, (), ()

        monkeypatch.setattr(runtime, "_take_snapshot", take)

        def current_task() -> asyncio.Task[None] | None:
            return runtime._task

        try:
            runtime._wake()
            await entered.wait()
            status = await asyncio.wait_for(runtime.status(include_history=False), 0.25)
            assert status["observation_pending"] is True
            assert len(processed) < 20
            with pytest.raises(ValueError, match="snapshot unavailable"):
                await asyncio.wait_for(
                    runtime.consumer_snapshot("synthetic", ("input.synthetic",)), 0.25
                )
            assert not consumer.called

            async def drained() -> None:
                while len(processed) < 20 or (task := current_task()) is None or not task.done():
                    await asyncio.sleep(0.01)

            await asyncio.wait_for(drained(), 5)
            assert processed == [str(i) for i in range(20)]
            assert not runtime._reports
            status = await runtime.status(include_history=False)
            assert status["observation_pending"] is False
            assert await runtime.consumer_snapshot("synthetic", ("input.synthetic",)) is snapshot
            assert connections.clear_mapped_local.call_count == 19
            assert connections.refresh_mapped_local.call_count == 1
        finally:
            runtime._closed = True
            runtime._cancel_timer()
            if task := current_task():
                await task
            runtime._executor.shutdown(wait=True)

    asyncio.run(test())


def test_prunable_index_is_additive_and_preserves_exact_capacity_ties(tmp_path: Path) -> None:
    import sqlite3
    from datetime import timedelta

    from custom_components.ede.core.history import utc_us

    path = tmp_path / "existing.sqlite3"
    now = datetime.now(UTC)
    instant = utc_us(now)
    store = SQLiteHistory(path, retention=timedelta(hours=1), max_records=3)
    store.write(
        (
            HistoryRecord("delivery", "s", "first", instant - 10, instant - 10, {}),
            HistoryRecord("delivery", "s", "tie1", instant - 5, instant - 5, {}),
            HistoryRecord("delivery", "s", "tie2", instant - 5, instant - 5, {}),
            HistoryRecord("delivery", "s", "tie3", instant - 5, instant - 5, {}),
            HistoryRecord("delivery", "s", "last", instant, instant, {}),
            HistoryRecord("incident_active", "s", "retained", 1, 1, {}),
        )
    )
    store.close()
    # Simulate exact prior-store schema (without additive index), not a modified live database.
    with sqlite3.connect(path) as prior:
        schema_before = prior.execute("PRAGMA user_version").fetchone()
        prior.execute("DROP INDEX history_retained_time")
    prior.close()
    with sqlite3.connect(path) as old:
        assert not old.execute(
            "SELECT name FROM sqlite_master WHERE name='history_retained_time'"
        ).fetchone()
    old.close()
    store = SQLiteHistory(path, retention=timedelta(hours=1), max_records=3)
    try:
        # Tied timestamps are removed together, exactly as in the old implementation.
        store.prune(now)
        assert tuple(r.key for r in store.read("delivery")) == ("last",)
        assert store.get("incident_active", "s", "retained") is not None
        assert store.floor == instant - 4
        store.prune(now + timedelta(hours=2))
        assert not store.read("delivery")
        assert store.get("incident_active", "s", "retained") is not None
        assert store.floor == instant + 3600 * 1_000_000
    finally:
        store.close()
    with sqlite3.connect(path) as check:
        assert check.execute("PRAGMA user_version").fetchone() == schema_before
        q = (
            "SELECT end FROM history WHERE kind NOT IN ('incident_active','diagnostic_key',"
            "'monitoring_pause','cadence_override') ORDER BY end DESC LIMIT 1 OFFSET ?"
        )
        assert "history_retained_time" in str(
            check.execute("EXPLAIN QUERY PLAN " + q, (3,)).fetchall()
        )
    check.close()


def test_prune_error_rolls_back_floor_and_rows(tmp_path: Path) -> None:
    import sqlite3
    from datetime import timedelta

    from custom_components.ede.core.history import utc_us

    path = tmp_path / "failure.sqlite3"
    now = datetime.now(UTC)
    instant = utc_us(now)
    store = SQLiteHistory(path, retention=timedelta(hours=1), max_records=2)
    original = HistoryRecord(
        "delivery", "s", "old", instant - 7200 * 1_000_000, instant - 7200 * 1_000_000, {}
    )
    store.write((original,))
    store.close()
    with sqlite3.connect(path) as fixture:
        fixture.execute(
            "CREATE TRIGGER reject_prune BEFORE DELETE ON history "
            "BEGIN SELECT RAISE(ABORT, 'fixture rejection'); END"
        )
    fixture.close()
    store = SQLiteHistory(path, retention=timedelta(hours=1), max_records=2)
    try:
        with pytest.raises(HistoryError):
            store.prune(now)
        assert store.floor is None
        assert store.read("delivery") == (original,)
    finally:
        store.close()
