"""Actual portable Smart AC policy replay using a disposable native HA state fixture."""

from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from custom_components.ede.core.assurance import Assurance
from custom_components.ede.core.configuration import load_configuration
from custom_components.ede.core.domains.smart_ac import (
    SmartACMemory,
    evaluate_smart_ac,
    parse_smart_ac,
)
from custom_components.ede.core.history import SQLiteHistory
from custom_components.ede.core.native_control_gate import (
    Adjustment,
    Op,
    Policy,
    Snapshot,
    plan_complete,
    scheduled_target,
)
from custom_components.ede.core.normalization import SourceReport
from custom_components.ede.core.reliability import Evidence

ZONE = ZoneInfo("Australia/Sydney")
NAMES = ("study", "media", "living", "master", "guest", "bedroom_a", "bedroom_b")
COMMON = {
    "core_setpoint": ("number", "\u00b0C", 21),
    "core_variance": ("number", "\u00b0C", 1.5),
    "demand_active": ("boolean", None, False),
    "remaining_minutes": ("number", "min", 120),
    "battery_soc": ("number", "%", 95),
    "battery_runtime": ("number", "h", 4),
    "already_cooling": ("boolean", None, True),
    "manual_override": ("boolean", None, False),
    "period": ("text", None, "day"),
    "indoor_temperature": ("number", "\u00b0C", 24),
    "outdoor_temperature": ("number", "\u00b0C", 30),
    "door_open": ("boolean", None, False),
}
ROOM = {
    "temperature": ("number", "\u00b0C", 30),
    "occupied": ("boolean", None, True),
    "override": ("boolean", None, False),
    "offset": ("number", "\u00b0C", 0),
}
SCENARIOS = [
    ("night_before_morning", 6, 59),
    ("morning_transition", 7, 0),
    ("manual_house", 8, 0),
    ("manual_zone", 8, 1),
    ("whole_override", 8, 2),
    ("room_override", 8, 3),
    ("demand_entry", 15, 0),
    ("demand_conserve", 15, 1),
    ("demand_warm", 15, 17),
    ("demand_reserve_stop", 15, 18),
    ("demand_stop_latched", 15, 19),
    ("sunset_before", 19, 29),
    ("sunset_1930", 19, 30),
    ("sunset_2000", 20, 0),
    ("sunset_2030", 20, 30),
    ("demand_exit", 21, 0),
    ("demand_exit_target", 21, 1),
    ("sunset_2130", 21, 30),
    ("evening_transition", 22, 0),
    ("manual_after_reset", 22, 1),
]


class IntegratedPolicy:
    def __init__(self, hass):
        self.hass = hass
        self.store = SQLiteHistory(":memory:")
        self.mem = SmartACMemory()
        self.fields = dict(COMMON)
        for z in NAMES:
            for k, v in ROOM.items():
                self.fields[f"{z}_{k}"] = v
        common = {k: f"custom.{k}" for k in COMMON}
        document = {
            "schema_version": 1,
            "revision": "synthetic-native-control",
            "logical_inputs": [
                {
                    "identifier": f"custom.{k}",
                    "display_name": k,
                    "domain": "custom",
                    "data_type": typ,
                    "unit": unit,
                    "measurement_semantics": k,
                    "measurement_scope": "synthetic",
                    "freshness_seconds": 120,
                    "publication": {"enabled": False},
                }
                for k, (typ, unit, _) in self.fields.items()
            ],
            "source_mappings": [
                {
                    "identifier": f"mapping.{k}",
                    "logical_input_id": f"custom.{k}",
                    "physical_source_id": f"synthetic.{k}",
                    "integration_domain": "synthetic",
                    "entity_id": f"sensor.synthetic_policy_{k}",
                    "data_type": typ,
                    "source_unit": unit,
                    "measurement_boundary": "synthetic",
                    "freshness_seconds": 120,
                    "semantically_verified": True,
                }
                for k, (typ, unit, _) in self.fields.items()
            ],
            "domains": [
                {
                    "identifier": "smart_ac",
                    "enabled": True,
                    "settings": {
                        "inputs": common,
                        "zones": [
                            {
                                "id": z,
                                "group": "living"
                                if z in ("study", "media", "living")
                                else "bedroom",
                                "day_rank": 0 if z in ("study", "media", "living") else 5,
                                "night_rank": 5 if z in ("study", "media", "living") else 0,
                                "inputs": {k: f"custom.{z}_{k}" for k in ROOM},
                            }
                            for z in NAMES
                        ],
                    },
                }
            ],
        }
        cfg = load_configuration(document)
        self.cfg = cfg
        self.smart = parse_smart_ac(document["domains"][0]["settings"], cfg.logical_inputs)
        self.start = datetime(2026, 1, 1, 0, 0, tzinfo=ZONE)
        self.monitor = Assurance(cfg, self.store, self.start)
        self.period = "night"
        self.day_target = 24.0
        self.night_target = 21.0
        self.actual_target = 21.0
        self.actual_fan = "medium"
        self.actual_cooling = True
        self.opened = dict.fromkeys(NAMES, True)
        self.policy = Policy(dict.fromkeys(NAMES, 1.0), 2.0, 180.0, 180.0, True)

    async def setup(self):
        # Real native HA input_number helper service, disposable Core only.
        cfg = Path(self.hass.config.path("configuration.yaml"))
        cfg.write_text(
            "input_number:\n"
            "  synthetic_owner_day:\n"
            "    name: Synthetic Owner Day\n"
            "    min: 16\n"
            "    max: 30\n"
            "    step: 0.5\n"
            "  synthetic_owner_night:\n"
            "    name: Synthetic Owner Night\n"
            "    min: 16\n"
            "    max: 30\n"
            "    step: 0.5\n"
            "  synthetic_owner_study_offset:\n"
            "    name: Synthetic Owner Study Offset\n"
            "    min: -2\n"
            "    max: 2\n"
            "    step: 0.5\n",
            encoding="utf-8",
        )
        await self.hass.services.async_call("input_number", "reload", {}, blocking=True)
        await self.hass.async_block_till_done()
        assert all(
            self.hass.states.get(f"input_number.synthetic_owner_{k}") is not None
            for k in ("day", "night", "study_offset")
        )

    async def set_owner(self, k, v):
        eid = f"input_number.synthetic_owner_{k}"
        await self.hass.services.async_call(
            "input_number", "set_value", {"entity_id": eid, "value": v}, blocking=True
        )
        assert float(self.hass.states.get(eid).state) == v

    def get_owner(self, k):
        return float(self.hass.states.get(f"input_number.synthetic_owner_{k}").state)

    def close(self):
        self.store.close()

    def set_native(self, k, v):
        eid = f"sensor.synthetic_policy_{k}"
        self.hass.states.async_set(eid, str(v).lower() if type(v) is bool else str(v))

    def get_native(self, k, typ):
        state = self.hass.states.get(f"sensor.synthetic_policy_{k}")
        assert state is not None
        return (
            float(state.state)
            if typ == "number"
            else (state.state == "true")
            if typ == "boolean"
            else state.state
        )

    async def sample(self, cycle):
        ix = cycle % len(SCENARIOS)
        label, h, m = SCENARIOS[ix]
        at = self.start + timedelta(days=cycle // len(SCENARIOS), hours=h, minutes=m)
        values = {k: v[2] for k, v in self.fields.items()}
        if ix == 0:
            await self.set_owner("day", 24.0)
            await self.set_owner("night", 21.0)
            await self.set_owner("study_offset", 0.0)
            self.actual_target = 21.0
            self.actual_fan = "medium"
            self.actual_cooling = True
            self.opened = dict.fromkeys(NAMES, True)
        if label == "manual_house":
            await self.set_owner("day", 23.5)
            self.opened["study"] = False
            values["study_temperature"] = 23.5
        if label == "manual_zone":
            await self.set_owner("study_offset", -1.0)
            values["study_temperature"] = 24.5
        if label == "manual_after_reset":
            await self.set_owner("study_offset", -0.5)
        day = self.get_owner("day")
        night = self.get_owner("night")
        period, target = scheduled_target(h, m, day, night)
        values["period"] = period
        values["core_setpoint"] = target
        values["study_offset"] = self.get_owner("study_offset")
        values["manual_override"] = label == "whole_override"
        values["guest_override"] = label == "room_override"
        values["demand_active"] = 15 <= h < 21
        if label == "demand_entry":
            self.actual_cooling = False
        if label == "demand_conserve":
            self.actual_cooling = True  # separately simulated existing-running branch at entry
        values["already_cooling"] = self.actual_cooling
        if label in ("demand_conserve", "demand_warm"):
            values["battery_runtime"] = 1
        if label == "demand_reserve_stop":
            values["battery_soc"] = 12
        if values["demand_active"]:
            values["remaining_minutes"] = 21 * 60 - h * 60 - m
        for k, v in values.items():
            self.set_native(k, v)
            typ, unit, _ = self.fields[k]
            actual = self.get_native(k, typ)
            assert self.monitor.report(
                f"mapping.{k}", SourceReport(actual, unit, at, at), evidence=Evidence.PROVIDER
            )
        self.monitor.advance(at)
        r = evaluate_smart_ac(
            self.smart, self.monitor.result, at, self.cfg.revision, ZONE, self.mem
        )
        rows = {z["zone_id"]: z for z in r["zones"]}
        demand = r["demand"]
        stage = demand["stage"]
        assert r["action_sent"] is False and len(rows) == 7
        assert period == (
            "night"
            if label in ("night_before_morning", "evening_transition", "manual_after_reset")
            else "day"
        )
        expected_target = {
            "night_before_morning": 21,
            "morning_transition": 24,
            "manual_house": 23.5,
            "manual_zone": 23.5,
            "sunset_before": 23.5,
            "sunset_1930": 23,
            "sunset_2000": 22.5,
            "sunset_2030": 22,
            "demand_exit": 21.5,
            "demand_exit_target": 21.5,
            "sunset_2130": 21,
            "evening_transition": 21,
            "manual_after_reset": 21,
        }.get(label)
        if expected_target is not None:
            assert target == expected_target, (label, target, expected_target)
        if label == "manual_zone":
            assert rows["study"]["target"] == 22.5 and rows["study"]["effective_offset"] == -1
        if label == "whole_override":
            assert demand["arbitration"]["outcome"] == "withhold"
        if label == "room_override":
            assert rows["guest"]["call"] is None and rows["guest"]["reason"] == "manual_override"
        if label == "demand_entry":
            assert demand["arbitration"]["outcome"] == "decline"
        if label == "demand_conserve":
            assert stage == "widen_variance"
        if label == "demand_warm":
            assert stage == "ease_setpoint" and demand["effective_setpoint"] == 24
        if label in ("demand_reserve_stop", "demand_stop_latched"):
            assert stage == "stop_before_reserve"
        if label == "demand_exit":
            assert stage == "normal"
        if label == "evening_transition":
            assert rows["study"]["effective_offset"] == 0 and rows["study"]["reset_requested"]
            await self.set_owner("study_offset", 0.0)
            assert self.get_owner("study_offset") == 0.0
        if label == "manual_after_reset":
            assert (
                rows["study"]["effective_offset"] == -0.5 and not rows["study"]["reset_requested"]
            )
        desired = {z: rows[z]["call"] for z in NAMES}
        unmanaged = frozenset(z for z in NAMES if values[f"{z}_override"] is True)
        if label == "room_override":
            self.opened["study"] = False
        opened = dict(self.opened)
        position = {z: 100.0 if opened[z] else 0.0 for z in NAMES}
        # Outside demand, valid comfort policy; active demand prohibits starts
        # and setpoint/fan commands.
        energy = (
            "stop"
            if stage == "stop_before_reserve"
            else "conserve"
            if values["demand_active"]
            else "permit"
        )
        if demand["arbitration"]["outcome"] == "withhold":
            energy = "unknown"
        snap = Snapshot(
            True,
            True,
            True,
            values["manual_override"],
            values["demand_active"],
            energy,
            values["already_cooling"],
            300.0,
            300.0,
            desired,
            opened,
            position,
            True,
            unmanaged,
        )
        adjustment_target = demand["effective_setpoint"] if stage == "ease_setpoint" else target
        adj = Adjustment(
            adjustment_target,
            self.actual_target,
            "medium",
            self.actual_fan,
            16,
            30,
            0.5,
            frozenset({"low", "medium", "high"}),
            True,
            True,
            stage == "ease_setpoint",
        )
        decision = plan_complete(snap, self.policy, adj)
        if label == "whole_override":
            assert decision.op is Op.HOLD
        if label == "room_override":
            assert decision.op is Op.OPEN and decision.zone == "study"
        if label == "demand_entry":
            assert decision.op is Op.HOLD
        if label == "demand_warm":
            assert decision.op is Op.SETPOINT and decision.value == 24
        if label == "demand_reserve_stop":
            assert decision.op is Op.STOP
        if label in (
            "demand_stop_latched",
            "sunset_before",
            "sunset_1930",
            "sunset_2000",
            "sunset_2030",
        ):
            assert decision.op is Op.HOLD
        if label == "morning_transition":
            assert decision.op is Op.SETPOINT and decision.value == 24
        if label == "manual_house":
            assert decision.op is Op.SETPOINT and decision.value == 23.5
        if label == "manual_zone":
            assert decision.op is Op.OPEN and decision.zone == "study"
        if label == "demand_exit":
            assert decision.op is Op.START
        if label in ("demand_exit_target", "sunset_2130"):
            assert decision.op is Op.SETPOINT, (label, decision, self.actual_target, target)
        return label, at, period, target, decision, snap

    def confirm(self, d):
        if d.op is Op.SETPOINT:
            self.actual_target = d.value
        if d.op is Op.FAN:
            self.actual_fan = d.value
        if d.op is Op.START:
            self.actual_cooling = True
        if d.op is Op.STOP:
            self.actual_cooling = False
        if d.op is Op.OPEN:
            self.opened[d.zone] = True
        if d.op is Op.CLOSE:
            self.opened[d.zone] = False
