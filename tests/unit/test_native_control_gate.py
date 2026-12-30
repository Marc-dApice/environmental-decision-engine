import unittest
from dataclasses import replace

from custom_components.ede.core.native_control_gate import (
    Adjustment,
    Op,
    Policy,
    Snapshot,
    plan,
    plan_complete,
    scheduled_target,
)

P = Policy({"a": 1, "b": 1}, 1, 300, 300, True)
S = Snapshot(
    True,
    True,
    True,
    False,
    False,
    "permit",
    False,
    0,
    301,
    {"a": True, "b": False},
    {"a": True, "b": True},
    {"a": 100, "b": 100},
    True,
)


class TestGate(unittest.TestCase):
    def test_start(self) -> None:
        self.assertEqual(plan(S, P).op, Op.START)

    def test_manual(self) -> None:
        for x in [True, None]:
            self.assertEqual(plan(replace(S, override=x), P).op, Op.HOLD)

    def test_no_lease(self) -> None:
        self.assertEqual(
            plan(replace(S, owner_ede=False), P).reason, "exclusive_ownership_unproven"
        )

    def test_writer(self) -> None:
        self.assertEqual(plan(replace(S, legacy_quiesced=None), P).op, Op.HOLD)

    def test_stale(self) -> None:
        self.assertEqual(plan(replace(S, fresh=False), P).op, Op.HOLD)

    def test_no_mapping(self) -> None:
        self.assertEqual(plan(S, replace(P, zones_verified=False)).op, Op.HOLD)

    def test_demand(self) -> None:
        self.assertEqual(plan(replace(S, demand=True), P).op, Op.HOLD)

    def test_min_idle(self) -> None:
        self.assertEqual(plan(replace(S, since_off_s=299), P).op, Op.HOLD)

    def test_unknown(self) -> None:
        self.assertEqual(plan(replace(S, desired={"a": None, "b": False}), P).op, Op.HOLD)

    def test_open_first(self) -> None:
        self.assertEqual(plan(replace(S, open={"a": False, "b": True}), P).op, Op.OPEN)

    def test_confirmed_path(self) -> None:
        self.assertEqual(plan(replace(S, position={"a": 0, "b": 100}), P).op, Op.HOLD)

    def test_min_run(self) -> None:
        self.assertEqual(
            plan(replace(S, cooling=True, since_on_s=299, desired={"a": False, "b": False}), P).op,
            Op.HOLD,
        )

    def test_stop(self) -> None:
        self.assertEqual(
            plan(replace(S, cooling=True, since_on_s=301, desired={"a": False, "b": False}), P).op,
            Op.STOP,
        )

    def test_airflow_loss(self) -> None:
        self.assertEqual(
            plan(replace(S, cooling=True, position={"a": 10, "b": 10}), P).reason,
            "minimum_airflow_lost",
        )

    def test_reserve(self) -> None:
        self.assertEqual(plan(replace(S, cooling=True, energy="stop"), P).reason, "reserve_guard")

    def test_close_safe(self) -> None:
        self.assertEqual(plan(replace(S, cooling=True), P).op, Op.CLOSE)

    def test_close_unsafe(self) -> None:
        self.assertEqual(
            plan(replace(S, cooling=True, position={"a": 75, "b": 100}), P).op, Op.HOLD
        )

    def test_missing_feedback(self) -> None:
        self.assertEqual(plan(replace(S, position={"a": None, "b": 100}), P).op, Op.HOLD)

    def test_unknown_cooling(self) -> None:
        self.assertEqual(plan(replace(S, cooling=None), P).op, Op.HOLD)

    def test_unknown_energy(self) -> None:
        self.assertEqual(plan(replace(S, energy="withhold"), P).op, Op.HOLD)


def test_zone_override_excludes_only_overridden_zone() -> None:
    s = replace(
        S,
        cooling=True,
        desired={"a": True, "b": None},
        unmanaged_zones=frozenset({"b"}),
        open={"a": False, "b": True},
        position={"a": 0, "b": 100},
    )
    assert plan(s, P).op is Op.OPEN and plan(s, P).zone == "a"
    assert (
        plan(replace(s, open={"a": True, "b": True}, position={"a": 100, "b": 100}), P).op
        is Op.HOLD
    )


def test_override_path_cannot_be_relied_on_for_new_cooling() -> None:
    s = replace(
        S,
        desired={"a": True, "b": None},
        unmanaged_zones=frozenset({"b"}),
        position={"a": 50, "b": 100},
    )
    assert plan(s, P).op is Op.HOLD


def test_global_manual_zone_blocks_adjustment() -> None:
    s = replace(S, cooling=True, desired={"a": True, "b": None}, unmanaged_zones=frozenset({"b"}))
    a = Adjustment(22, 23, "high", "low", 16, 30, 0.5, frozenset({"low", "high"}), True, True)
    assert plan_complete(s, P, a).reason == "manual_zone_global_adjustment_withheld"


def test_schedule_boundaries_and_manual_target() -> None:
    for h, m, period, target in [
        (6, 59, "night", 21),
        (7, 0, "day", 23.5),
        (19, 29, "day", 23.5),
        (19, 30, "day", 23),
        (20, 0, "day", 22.5),
        (20, 30, "day", 22),
        (21, 0, "day", 21.5),
        (21, 30, "day", 21),
        (22, 0, "night", 21),
    ]:
        assert scheduled_target(h, m, 23.5, 21) == (period, target)
    assert scheduled_target(21, 30, 20, 22) == ("day", 20)


def test_conservation_warm_only() -> None:
    s = replace(S, cooling=True, demand=True, energy="conserve", desired={"a": True, "b": True})
    a = Adjustment(
        24, 23.5, "high", "low", 16, 30, 0.5, frozenset({"low", "high"}), True, True, True
    )
    d = plan_complete(s, P, a)
    assert d.op is Op.SETPOINT and d.value == 24
    assert plan_complete(s, P, replace(a, target_c=23)).op is Op.HOLD
    assert plan_complete(s, P, replace(a, target_c=23.5)).op is Op.HOLD
    assert plan_complete(s, P, replace(a, conservation_warm_shift=False)).op is Op.HOLD


def test_adjustment_only_after_known_stable_airflow() -> None:
    s = replace(S, cooling=True, desired={"a": True, "b": True})
    a = Adjustment(22, 23, "high", "low", 16, 30, 0.5, frozenset({"low", "high"}), True, True)
    assert plan_complete(s, P, a).op is Op.SETPOINT
    assert plan_complete(s, P, replace(a, target_c=23)).op is Op.FAN
    assert plan_complete(s, P, replace(a, verified=False)).op is Op.HOLD
    assert plan_complete(s, P, replace(a, observed_fan=None, target_c=23)).op is Op.HOLD
    assert plan_complete(s, P, replace(a, target_c=22.3)).op is Op.HOLD
    assert plan_complete(s, P, replace(a, target_c=31)).op is Op.HOLD
    assert plan_complete(s, P, replace(a, max_c=15)).op is Op.HOLD
