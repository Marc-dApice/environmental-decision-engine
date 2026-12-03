"""Independent acceptance for slots, evidence labels and calendar coverage."""

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from custom_components.ede.core.history import SQLiteHistory, from_us, utc_us
from custom_components.ede.core.reliability import (
    Cadence,
    Confidence,
    DeliveryReport,
    Evidence,
    Period,
    PollScope,
    ReliabilityMonitor,
    period_start,
)

START = datetime(2026, 12, 3, tzinfo=UTC)
SOURCE = "synthetic-temperature"


def time(seconds: float) -> datetime:
    return START + timedelta(seconds=seconds)


def provide(
    monitor: ReliabilityMonitor,
    second: float,
    *,
    observed: float | None = None,
    valid: bool = True,
    cached: bool = False,
    evidence: Evidence = Evidence.PROVIDER,
    report_id: str | None = None,
) -> bool:
    return monitor.observe(
        SOURCE,
        DeliveryReport(
            time(second),
            evidence,
            valid,
            time(observed) if observed is not None else None,
            cached,
            report_id,
        ),
    )


def test_one_of_three_expected_observations_is_not_request_success() -> None:
    store = SQLiteHistory(":memory:")
    monitor = ReliabilityMonitor(store)
    monitor.start(SOURCE, START, Cadence(timedelta(seconds=30), timedelta(seconds=2)), "a")
    for second in (90, 180, 270):
        assert provide(monitor, second, observed=second)
        assert not provide(monitor, second + 1, observed=second)
        assert monitor.poll(
            SOURCE, time(second), str(second), success=True, channel=PollScope.TELEMETRY
        )
        assert not monitor.poll(
            SOURCE, time(second + 1), str(second), success=True, channel=PollScope.TELEMETRY
        )
    monitor.poll(SOURCE, time(200), "mixed", success=False, channel=PollScope.MIXED)
    monitor.advance(SOURCE, time(272))
    summary = monitor.summary(SOURCE, Period.TODAY, time(272))
    assert (summary.timely, summary.delivery.denominator) == (3, 9)
    assert summary.delivery.percent == pytest.approx(100 / 3)
    assert summary.delivery.confidence is Confidence.MEASURED
    assert summary.request_success.percent == 100 and summary.other_requests == 1
    assert summary.successful_requests == 3 and summary.failed_requests == 0
    assert summary.coverage.percent == 100
    assert summary.provider_timestamps == 3
    store.close()


def test_jitter_invalid_late_cached_and_multiple_reports_share_one_slot() -> None:
    store = SQLiteHistory(":memory:")
    monitor = ReliabilityMonitor(store)
    monitor.start(SOURCE, START, Cadence(timedelta(seconds=30), timedelta(seconds=3)), "jitter")
    assert provide(monitor, 29, evidence=Evidence.ENTITY_REPORT)
    assert provide(monitor, 31, observed=30)
    assert not provide(monitor, 36, observed=30, report_id="duplicate-retry")
    assert provide(monitor, 37, observed=31, report_id="late")
    assert provide(monitor, 61, valid=False, evidence=Evidence.DIRECT_POLL)
    assert provide(monitor, 89, cached=True)
    assert provide(monitor, 123, observed=120)
    assert provide(monitor, 124, evidence=Evidence.INSUFFICIENT)
    monitor.advance(SOURCE, time(125))
    result = monitor.summary(SOURCE, Period.TODAY, time(125))
    assert result.delivery.percent == 50
    assert result.delivery.confidence is Confidence.ESTIMATED
    assert (result.late, result.invalid, result.ignored_or_insufficient) == (1, 1, 2)
    assert (result.valid_observations, result.entity_reports) == (4, 1)
    with pytest.raises(ValueError, match="follows"):
        provide(monitor, 125, observed=130)
    with pytest.raises(ValueError, match="backwards"):
        monitor.advance(SOURCE, time(90))
    store.close()


def test_planned_cadence_changes_are_weighted_and_failure_backoff_does_not_shrink_slots() -> None:
    store = SQLiteHistory(":memory:")
    monitor = ReliabilityMonitor(store)
    monitor.start(SOURCE, START, Cadence(timedelta(seconds=30)), "initial")
    provide(monitor, 30)
    monitor.scheduled_poll(SOURCE, time(60), "one", backoff=True)
    monitor.scheduled_poll(SOURCE, time(90), "one", backoff=True)
    monitor.poll(SOURCE, time(60), "failure", success=False, channel=PollScope.TELEMETRY)
    monitor.start(SOURCE, time(120), Cadence(timedelta(seconds=60)), "planned")
    provide(monitor, 180)
    provide(monitor, 240)
    monitor.pause(SOURCE, time(240))
    assert not provide(monitor, 270)
    monitor.start(SOURCE, time(300), Cadence(timedelta(seconds=60)), "planned")
    monitor.start(SOURCE, time(300), Cadence(timedelta(seconds=60)), "planned")
    provide(monitor, 360)
    result = monitor.summary(SOURCE, Period.TODAY, time(360))
    assert (result.timely, result.delivery.denominator) == (4, 7)
    assert result.delivery.percent == pytest.approx(100 * 4 / 7)
    assert result.request_success.percent == 0 and result.scheduled_requests == 1
    assert result.backoff_opportunities == 1
    assert result.coverage.percent == pytest.approx(100 * 300 / 360)
    epochs = store.read("epoch", SOURCE)
    assert [row.data["revision"] for row in epochs] == ["initial", "planned", "planned"]
    store.close()


@pytest.mark.parametrize(
    "basis", [Evidence.PROVIDER, Evidence.INSUFFICIENT, Evidence.AVAILABILITY_EVENT]
)
def test_unscheduled_sources_and_zero_denominators(basis: Evidence) -> None:
    store = SQLiteHistory(":memory:")
    monitor = ReliabilityMonitor(store)
    interval = None if basis is Evidence.PROVIDER else timedelta(seconds=30)
    monitor.start(SOURCE, START, Cadence(interval, evidence=basis), "push")
    provide(monitor, 30, evidence=basis)
    result = monitor.summary(SOURCE, Period.TODAY, time(30))
    assert result.delivery.percent is None and result.delivery.confidence is Confidence.UNAVAILABLE
    assert result.request_success.percent is None and result.coverage.percent == 100
    assert monitor.summary(SOURCE, Period.TODAY, START).coverage.percent is None
    store.close()


def test_unexpected_monitoring_gap_and_restart_exclude_unobserved_time() -> None:
    store = SQLiteHistory(":memory:")
    monitor = ReliabilityMonitor(store, maximum_gap=timedelta(seconds=40))
    cadence = Cadence(timedelta(seconds=30))
    monitor.start(SOURCE, START, cadence, "initial")
    provide(monitor, 30)
    provide(monitor, 180, observed=60)  # Last observation arrived after a gap.
    provide(monitor, 210)
    reconstructed = ReliabilityMonitor(store, maximum_gap=timedelta(seconds=40))
    reconstructed.start(SOURCE, time(240), cadence, "restart")
    provide(reconstructed, 270)
    result = reconstructed.summary(SOURCE, Period.TODAY, time(270))
    assert (result.timely, result.delivery.denominator) == (3, 3)
    assert result.coverage.percent == pytest.approx(100 / 3)
    with pytest.raises(ValueError, match="overlap"):
        ReliabilityMonitor(store).start(SOURCE, time(100), cadence, "overlap")
    store.close()


def test_counter_resets_mixed_traffic_and_restarts_do_not_create_telemetry_counts() -> None:
    store = SQLiteHistory(":memory:")
    monitor = ReliabilityMonitor(store)
    monitor.start(SOURCE, START, Cadence(None), "counters")
    points = [(0, 100, 10), (10, 103, 11), (20, 5, 2), (30, 7, 3)]
    for second, successes, failures in points:
        monitor.poll_counters(
            SOURCE,
            time(second),
            successes=successes,
            failures=failures,
            channel=PollScope.TELEMETRY,
        )
        monitor.poll_counters(
            SOURCE, time(second), successes=successes, failures=failures, channel=PollScope.MIXED
        )
    monitor.poll_counters(SOURCE, time(30), successes=70, failures=50, channel=PollScope.TELEMETRY)
    new = ReliabilityMonitor(store)
    new.start(SOURCE, time(40), Cadence(None), "restarted")
    new.poll_counters(SOURCE, time(40), successes=30, failures=5, channel=PollScope.TELEMETRY)
    result = new.summary(SOURCE, Period.TODAY, time(40))
    assert result.request_success.percent == pytest.approx(100 * 5 / 7)
    assert result.other_requests == 7 and result.counter_resets == 2
    with pytest.raises(ValueError, match="non-negative"):
        new.poll_counters(SOURCE, time(41), successes=-1, failures=2, channel=PollScope.TELEMETRY)
    store.close()


@pytest.mark.parametrize(("day", "hours"), [(4, 25), (3, 23)])
def test_dst_civil_day_and_rolling_windows(day: int, hours: int) -> None:
    zone = ZoneInfo("Australia/Sydney")
    # DST ends 5 April 2026 and starts 4 October in this zone.
    end_of_day = datetime(2026, 4 if hours == 25 else 10, day + 1, 23, 59, 59, tzinfo=zone)
    local_start = from_us(period_start(Period.TODAY, end_of_day, zone))
    elapsed = end_of_day.astimezone(UTC) - local_start
    assert elapsed == timedelta(hours=hours, seconds=-1)
    for period, days in ((Period.DAYS_30, 30), (Period.DAYS_90, 90)):
        start = from_us(period_start(period, end_of_day, zone))
        assert end_of_day.astimezone(UTC) - start == timedelta(days=days)


def test_underlying_counts_in_rolling_windows_and_incomplete_history() -> None:
    store = SQLiteHistory(":memory:")
    monitor = ReliabilityMonitor(store)
    for days_ago, successes in ((80, 1), (28, 2), (0, 3)):
        start = START - timedelta(days=days_ago)
        monitor.start(SOURCE, start, Cadence(timedelta(seconds=30)), str(days_ago))
        for index in range(successes):
            at = start + timedelta(seconds=30 * (index + 1))
            monitor.observe(SOURCE, DeliveryReport(at, Evidence.PROVIDER, True))
        monitor.pause(SOURCE, start + timedelta(seconds=90))
    end = time(90)
    today = monitor.summary(SOURCE, Period.TODAY, end)
    month = monitor.summary(SOURCE, Period.DAYS_30, end)
    quarter = monitor.summary(SOURCE, Period.DAYS_90, end)
    assert (today.timely, today.delivery.denominator) == (3, 3)
    assert (month.timely, month.delivery.denominator) == (5, 6)
    assert (quarter.timely, quarter.delivery.denominator) == (6, 9)
    assert quarter.coverage.numerator == utc_us(time(270)) - utc_us(START)
    assert quarter.coverage.percent is not None and quarter.coverage.percent < 0.01
    store.close()


@pytest.mark.parametrize(("interval", "jitter"), [(0, 0), (1, 1), (30, -1)])
def test_invalid_cadence(interval: int, jitter: int) -> None:
    with pytest.raises(ValueError, match="interval"):
        Cadence(timedelta(seconds=interval), timedelta(seconds=jitter))
