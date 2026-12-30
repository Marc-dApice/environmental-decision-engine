"""Independent delivery, telemetry request and monitoring coverage measurements."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, tzinfo
from enum import StrEnum
from hashlib import sha256
from typing import cast

from .history import HistoryRecord, HistoryStore, duration_us, utc_us


class Period(StrEnum):
    TODAY = "today"
    DAYS_30 = "30d"
    DAYS_90 = "90d"


def period_start(period: Period, at: datetime, local_zone: tzinfo) -> int:
    utc_us(at)
    if period is Period.TODAY:
        local_now = at.astimezone(local_zone)
        return utc_us(datetime.combine(local_now.date(), datetime.min.time(), local_zone))
    days = 30 if period is Period.DAYS_30 else 90
    return utc_us(at.astimezone(UTC) - timedelta(days=days))


def scope_key(*parts: str) -> str:
    """Unambiguous, fixed-size identity from stable scope parts."""
    return sha256("".join(f"{len(part)}:{part}" for part in parts).encode()).hexdigest()


class Evidence(StrEnum):
    DIRECT_POLL = "direct_poll"
    PROVIDER = "provider_observation"
    ENTITY_REPORT = "entity_report"
    OWNER_POLICY_SNAPSHOT = "owner_policy_snapshot"
    AVAILABILITY_EVENT = "availability_event"
    INSUFFICIENT = "insufficient"


class Confidence(StrEnum):
    MEASURED = "measured"
    ESTIMATED = "estimated"
    UNAVAILABLE = "unavailable"


class PollScope(StrEnum):
    TELEMETRY = "telemetry"
    MIXED = "mixed"
    OTHER = "other"


@dataclass(frozen=True, slots=True)
class Metric:
    numerator: int
    denominator: int
    confidence: Confidence

    @property
    def percent(self) -> float | None:
        if not self.denominator or self.confidence is Confidence.UNAVAILABLE:
            return None
        return 100 * self.numerator / self.denominator


@dataclass(frozen=True, slots=True)
class Cadence:
    """A nominal observation contract independent of the actual poll schedule."""

    interval: timedelta | None
    jitter: timedelta = timedelta(0)
    evidence: Evidence = Evidence.PROVIDER

    def __post_init__(self) -> None:
        if self.jitter < timedelta(0) or (
            self.interval is not None
            and (self.interval <= timedelta(0) or self.jitter * 2 >= self.interval)
        ):
            raise ValueError("cadence requires a positive interval and jitter below half a slot")


@dataclass(frozen=True, slots=True)
class DeliveryReport:
    received_at: datetime
    evidence: Evidence
    valid: bool
    observed_at: datetime | None = None
    cached: bool = False
    report_id: str | None = None


@dataclass(frozen=True, slots=True)
class ReliabilitySummary:
    delivery: Metric
    request_success: Metric
    coverage: Metric
    timely: int
    late: int
    invalid: int
    valid_observations: int
    entity_reports: int
    provider_timestamps: int
    ignored_or_insufficient: int
    scheduled_requests: int
    backoff_opportunities: int
    failed_requests: int
    successful_requests: int
    other_requests: int
    counter_resets: int


@dataclass(slots=True)
class _Epoch:
    start: int
    through: int
    cadence: Cadence
    revision: str


def _record(kind: str, scope: str, key: str, at: int, **data: object) -> HistoryRecord:
    return HistoryRecord(kind, scope, key, at, at, data)


class ReliabilityMonitor:
    """Record only caller-confirmed coverage and separately counted evidence."""

    def __init__(
        self, store: HistoryStore, *, maximum_gap: timedelta = timedelta(minutes=5)
    ) -> None:
        self.store = store
        self._gap = duration_us(maximum_gap)
        if self._gap < 1:
            raise ValueError("maximum monitoring gap must be positive")
        self._open: dict[str, _Epoch] = {}

    def start(self, scope: str, at: datetime, cadence: Cadence, revision: str) -> None:
        now = utc_us(at)
        if (epoch := self._open.get(scope)) is not None:
            self.advance(scope, at)
            if (epoch.cadence, epoch.revision) == (cadence, revision):
                return
        latest = self.store.read("epoch", scope)
        if latest and now < latest[-1].end:
            raise ValueError("coverage cannot overlap stored monitoring epochs")
        self._open[scope] = _Epoch(now, now, cadence, revision)
        self._save(scope)

    def _save(self, scope: str) -> None:
        epoch = self._open[scope]
        interval = epoch.cadence.interval
        self.store.write(
            (
                HistoryRecord(
                    "epoch",
                    scope,
                    str(epoch.start),
                    epoch.start,
                    epoch.through,
                    {
                        "interval": duration_us(interval) if interval is not None else None,
                        "jitter": duration_us(epoch.cadence.jitter),
                        "evidence": epoch.cadence.evidence.value,
                        "revision": epoch.revision,
                    },
                ),
            )
        )

    def advance(self, scope: str, at: datetime) -> None:
        """Extend confirmed monitoring. An excessive gap starts a new epoch."""
        now = utc_us(at)
        epoch = self._open.get(scope)
        if epoch is None:
            return
        if now < epoch.through:
            raise ValueError("monitoring clock cannot go backwards")
        if now == epoch.through:
            return
        if now - epoch.through > self._gap:
            self._open[scope] = _Epoch(now, now, epoch.cadence, epoch.revision)
        else:
            epoch.through = now
        self._save(scope)

    def pause(self, scope: str, at: datetime) -> None:
        self.advance(scope, at)
        self._open.pop(scope, None)

    def observe(self, scope: str, report: DeliveryReport) -> bool:
        """Record a distinct observation and its possible nominal delivery slot."""
        now = utc_us(report.received_at)
        observed = utc_us(report.observed_at) if report.observed_at is not None else now
        if observed > now:
            raise ValueError("provider timestamp follows receipt")
        self.advance(scope, report.received_at)
        epoch = self._open.get(scope)
        if epoch is None:
            return False
        identity = str(observed) if report.observed_at is not None else report.report_id or str(now)
        key = scope_key(report.evidence.value, identity)
        if self.store.get("delivery", scope, key) is not None:
            return False
        tracked = report.evidence in (
            Evidence.DIRECT_POLL,
            Evidence.PROVIDER,
            Evidence.ENTITY_REPORT,
        )
        usable = report.valid and tracked and not report.cached
        due: int | None = None
        timely = False
        if usable and epoch.cadence.interval is not None:
            interval = duration_us(epoch.cadence.interval)
            jitter = duration_us(epoch.cadence.jitter)
            slot = (observed - epoch.start + interval // 2) // interval
            if slot > 0:
                due = epoch.start + slot * interval
                timely = abs(observed - due) <= jitter and now <= due + jitter
        self.store.write(
            (
                _record(
                    "delivery",
                    scope,
                    key,
                    now,
                    epoch=epoch.start,
                    due=due,
                    timely=timely,
                    usable=usable,
                    invalid=tracked and not report.cached and not report.valid,
                    evidence=report.evidence.value,
                    provider_time=report.observed_at is not None,
                ),
            )
        )
        return True

    def poll(
        self,
        scope: str,
        at: datetime,
        request_id: str,
        *,
        success: bool,
        channel: PollScope,
    ) -> bool:
        """Record direct telemetry, keeping mixed and unrelated requests separate."""
        key = scope_key("poll", request_id)
        if self.store.get("poll", scope, key) is not None:
            return False
        self.store.write(
            (_record("poll", scope, key, utc_us(at), channel=channel.value, success=success),)
        )
        return True

    def scheduled_poll(self, scope: str, at: datetime, schedule_id: str, *, backoff: bool) -> None:
        key = scope_key("schedule", schedule_id)
        if self.store.get("scheduled", scope, key) is None:
            self.store.write((_record("scheduled", scope, key, utc_us(at), backoff=backoff),))

    def poll_counters(
        self,
        scope: str,
        at: datetime,
        *,
        successes: int,
        failures: int,
        channel: PollScope,
    ) -> None:
        """Use monotonic deltas from one separately identified telemetry counter stream."""
        instant = utc_us(at)
        if min(successes, failures) < 0:
            raise ValueError("poll counters must be non-negative")
        previous = self.store.get("counter", scope, channel.value)
        if previous is not None and instant <= previous.end:
            return
        self.advance(scope, at)
        good = bad = 0
        reset = False
        epoch = self._open.get(scope)
        contiguous = previous is not None and epoch is not None and previous.end >= epoch.start
        if contiguous and previous is not None:
            good = successes - cast(int, previous.data["successes"])
            bad = failures - cast(int, previous.data["failures"])
            reset = min(good, bad) < 0
        records = [
            _record(
                "counter", scope, channel.value, instant, successes=successes, failures=failures
            )
        ]
        if contiguous and previous is not None:
            records.append(
                HistoryRecord(
                    "counter_delta",
                    scope,
                    f"{channel}:{instant}",
                    previous.end,
                    instant,
                    {
                        "channel": channel.value,
                        "successes": 0 if reset else good,
                        "failures": 0 if reset else bad,
                        "reset": reset,
                    },
                )
            )
        self.store.write(records)

    def summary(
        self, scope: str, period: Period, at: datetime, local_zone: tzinfo = UTC
    ) -> ReliabilitySummary:
        first = period_start(period, at, local_zone)
        last = utc_us(at)
        floor = self.store.floor
        low = max(first, floor) if floor is not None else first
        epochs = self.store.read("epoch", scope, since=low, until=last)
        expected = covered = 0
        windows = {}
        estimated = False
        for epoch in epochs:
            start, end = max(low, epoch.start), min(last, epoch.end)
            covered += max(0, end - start)
            interval = cast(int | None, epoch.data["interval"])
            basis = Evidence(cast(str, epoch.data["evidence"]))
            if not interval or basis in (Evidence.INSUFFICIENT, Evidence.AVAILABILITY_EVENT):
                continue
            jitter = cast(int, epoch.data["jitter"])
            first_due = (
                epoch.start + ((start - epoch.start + interval - 1) // interval + 1) * interval
            )
            last_due = end - jitter
            if last_due < first_due:
                continue
            expected += 1 + (last_due - first_due) // interval
            windows[epoch.start] = first_due, last_due
            estimated |= basis is Evidence.ENTITY_REPORT

        reports = self.store.read("delivery", scope, since=low, until=last)
        slots: set[tuple[int, int]] = set()
        late = 0
        for record in reports:
            epoch_id = cast(int, record.data["epoch"])
            due = cast(int | None, record.data["due"])
            if due is None or epoch_id not in windows:
                continue
            first_due, last_due = windows[epoch_id]
            if first_due <= due <= last_due:
                if record.data["timely"]:
                    slots.add((epoch_id, due))
                    estimated |= record.data["evidence"] == Evidence.ENTITY_REPORT
                elif record.data["usable"]:
                    late += 1
        attempts = self.store.read("poll", scope, since=low, until=last)
        direct = [item for item in attempts if item.data["channel"] == PollScope.TELEMETRY]
        success = sum(item.data["success"] is True for item in direct)
        failures = len(direct) - success
        other = len(attempts) - len(direct)
        resets = 0
        for delta in self.store.read("counter_delta", scope, since=low, until=last):
            if delta.start < low or delta.end > last:
                continue
            resets += delta.data["reset"] is True
            good, bad = cast(int, delta.data["successes"]), cast(int, delta.data["failures"])
            if delta.data["channel"] == PollScope.TELEMETRY and not direct:
                success += good
                failures += bad
            elif delta.data["channel"] != PollScope.TELEMETRY:
                other += good + bad
        scheduled = self.store.read("scheduled", scope, since=low, until=last)
        return ReliabilitySummary(
            Metric(len(slots), expected, _confidence(expected, estimated)),
            Metric(success, success + failures, _confidence(success + failures)),
            Metric(covered, last - first, _confidence(last - first)),
            len(slots),
            late,
            sum(item.data["invalid"] is True for item in reports),
            sum(item.data["usable"] is True for item in reports),
            sum(item.data["evidence"] == Evidence.ENTITY_REPORT for item in reports),
            sum(item.data["provider_time"] is True for item in reports),
            sum(not item.data["usable"] and not item.data["invalid"] for item in reports),
            len(scheduled),
            sum(item.data["backoff"] is True for item in scheduled),
            failures,
            success,
            other,
            resets,
        )


def _confidence(denominator: int, estimated: bool = False) -> Confidence:
    if not denominator:
        return Confidence.UNAVAILABLE
    return Confidence.ESTIMATED if estimated else Confidence.MEASURED
