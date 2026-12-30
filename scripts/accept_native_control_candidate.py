"""Real loopback-only HA Core, synthetic service handlers and attestation only."""

import argparse
import asyncio
import json
import logging
import socket
import sys
import tempfile
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import MappingProxyType

from accept_ha import bootstrap, loopback_only, promote_http
from homeassistant.auth.const import GROUP_ID_ADMIN
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import __version__
from homeassistant.core import CoreState
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from custom_components.ede.core.native_control_gate import (
    Adjustment,
    Decision,
    Op,
    Policy,
    Snapshot,
    plan_complete,
)
from custom_components.ede.native_control_adapter import (
    _WRITER_SLOT,
    Binding,
    Commissioning,
    Evidence,
    Guard,
    Lease,
    NativeControlAdapter,
    OwnerBinding,
)


async def main(duration: int = 0, interval: float = 30):
    with tempfile.TemporaryDirectory(prefix="ede-native-control-mock-") as directory:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        synth = Path(directory) / "custom_components" / "synthetic_test"
        synth.mkdir(parents=True)
        (synth / "manifest.json").write_text(
            json.dumps(
                {
                    "domain": "synthetic_test",
                    "name": "Synthetic Test",
                    "version": "0.0.1",
                    "documentation": "https://example.com",
                    "codeowners": [],
                    "iot_class": "local_push",
                    "config_flow": True,
                }
            ),
            encoding="utf-8",
        )
        (synth / "__init__.py").write_text(
            "async def async_setup_entry(hass, entry): return True\n"
            "async def async_unload_entry(hass, entry): return True\n",
            encoding="utf-8",
        )
        (synth / "config_flow.py").write_text(
            "from homeassistant.config_entries import ConfigFlow\n"
            'class Flow(ConfigFlow, domain="synthetic_test"):\n    VERSION=1\n',
            encoding="utf-8",
        )
        sys.path.insert(0, directory)
        import custom_components

        custom_components.__path__.append(str(synth.parent))
        hass = await bootstrap(Path(directory), port)
        try:
            print("Isolated Core", __version__, flush=True)
            assert hass.state is CoreState.running
            owner = await hass.auth.async_create_user(
                "Isolated native test owner", group_ids=[GROUP_ID_ADMIN]
            )
            # This disposable fixture's normal access tokens expire after 30 minutes.
            # Mint a fresh access token from its own ephemeral refresh credential at each
            # heartbeat, so the entire hour asserts the real local authenticated API.
            test_refresh = await hass.auth.async_create_refresh_token(
                owner, client_id=f"http://127.0.0.1:{port}/"
            )
            test_token = hass.auth.async_create_access_token(test_refresh)
            endpoint = f"http://127.0.0.1:{port}"
            await promote_http(endpoint, test_token)
            import aiohttp

            async def core_heartbeat():
                assert hass.state is CoreState.running, hass.state
                async with aiohttp.ClientSession() as client:
                    heartbeat_token = hass.auth.async_create_access_token(test_refresh)
                    async with client.get(
                        f"{endpoint}/api/", headers={"Authorization": f"Bearer {heartbeat_token}"}
                    ) as resp:
                        assert resp.status == 200, resp.status
                        assert (await resp.json())["message"] == "API running."

            await core_heartbeat()
            print(
                "Isolated HTTP configuration promoted; Core RUNNING "
                "and local authenticated API verified",
                flush=True,
            )
            registry = er.async_get(hass)
            devices = dr.async_get(hass)
            entry = ConfigEntry(
                data={},
                options={},
                domain="synthetic_test",
                source="user",
                title="Synthetic provider",
                version=1,
                minor_version=1,
                unique_id="fake",
                discovery_keys=MappingProxyType({}),
                subentries_data=[],
            )
            await hass.config_entries.async_add(entry)
            assert entry.state.value == "loaded", entry.state
            zone_names = ("study", "media", "living", "master", "guest", "bedroom_a", "bedroom_b")

            def binding(domain, name):
                device = devices.async_get_or_create(
                    config_entry_id=entry.entry_id, identifiers={("synthetic_test", name)}
                )
                target = registry.async_get_or_create(
                    domain,
                    "synthetic_test",
                    name,
                    suggested_object_id="synthetic_" + name,
                    config_entry=entry,
                    device_id=device.id,
                )
                feedback = registry.async_get_or_create(
                    "sensor",
                    "synthetic_test",
                    "feedback_" + name,
                    suggested_object_id="synthetic_feedback_" + name,
                    config_entry=entry,
                    device_id=device.id,
                )
                return Binding(
                    target.entity_id,
                    target.id,
                    target.platform,
                    feedback.entity_id,
                    feedback.id,
                    feedback.platform,
                    device.id,
                    entry.entry_id,
                    target.unique_id,
                    device.id,
                    entry.entry_id,
                    feedback.unique_id,
                )

            climate = binding("climate", "house")
            zones = {z: binding("switch", z) for z in zone_names}
            targets = {b.entity_id: b for b in [climate, *zones.values()]}
            authority = object()
            current = None
            failure = None
            commands = []
            seq = 100
            provider = {}

            def now():
                return datetime.now(UTC)

            for b in targets.values():
                provider[b.feedback_id] = Evidence(
                    b.feedback_id,
                    b.feedback_registry_id,
                    b.feedback_platform,
                    now(),
                    seq,
                    "closed",
                    authority,
                )
                hass.states.async_set(b.feedback_id, "closed")

            async def guard():
                return current

            async def observed(b):
                return provider.get(b.feedback_id)

            adapter = None
            dispatched = asyncio.Event()
            release = asyncio.Event()

            async def service(call):
                nonlocal seq
                assert call.data["entity_id"] in targets
                b = targets[call.data["entity_id"]]
                commands.append((call.domain, call.service, dict(call.data)))
                if call.domain == "switch":
                    value = "open" if call.service == "turn_on" else "closed"
                elif call.service == "set_hvac_mode":
                    value = call.data["hvac_mode"]
                elif call.service == "set_temperature":
                    value = call.data["temperature"]
                elif call.service == "set_fan_mode":
                    value = call.data["fan_mode"]
                else:
                    raise AssertionError("unknown service")
                if failure == "timeout":
                    await asyncio.sleep(10)
                if failure == "delay":
                    dispatched.set()
                    await release.wait()
                if failure == "override":
                    adapter.owner_changed(True, True)
                if failure == "legacy":
                    adapter.owner_changed(False, False)
                if failure == "lost":
                    return
                seq += 1
                result = Evidence(
                    b.feedback_id,
                    b.feedback_registry_id,
                    b.feedback_platform,
                    now(),
                    seq,
                    value,
                    authority,
                )
                if failure == "stale":
                    result = replace(result, observed_at=now() - timedelta(minutes=1))
                if failure == "spoof":
                    result = replace(result, authority=object())
                if failure == "wrong_identity":
                    result = replace(result, registry_id="forged-id")
                if failure == "replay":
                    result = replace(
                        result, provider_sequence=provider[b.feedback_id].provider_sequence
                    )
                if failure == "contradict":
                    result = replace(result, value="contradictory")
                if failure == "state_spoof":
                    # Raw HA state write can look correct, but cannot mint provider evidence.
                    hass.states.async_set(b.feedback_id, str(value))
                    return
                provider[b.feedback_id] = result
                hass.states.async_set(b.feedback_id, str(result.value))

            for domain, services in {
                "switch": ("turn_on", "turn_off"),
                "climate": ("set_hvac_mode", "set_temperature", "set_fan_mode"),
            }.items():
                for s in services:
                    assert not hass.services.has_service(domain, s)
                    hass.services.async_register(domain, s, service)

            commission = Commissioning(
                16, 30, 0.5, frozenset({"low", "medium", "high"}), timedelta(seconds=10), 0.5, True
            )

            owner_switch = registry.async_get_or_create(
                "input_boolean",
                "synthetic_test",
                "manual_override",
                suggested_object_id="synthetic_manual_override",
                config_entry=entry,
            )
            legacy_sensor = registry.async_get_or_create(
                "binary_sensor",
                "synthetic_test",
                "legacy_quiesced",
                suggested_object_id="synthetic_legacy_quiesced",
                config_entry=entry,
            )
            override_id = owner_switch.entity_id
            legacy_id = legacy_sensor.entity_id
            owner_binding = OwnerBinding(
                owner_switch.entity_id,
                owner_switch.id,
                owner_switch.platform,
                owner_switch.unique_id,
            )
            legacy_binding = OwnerBinding(
                legacy_sensor.entity_id,
                legacy_sensor.id,
                legacy_sensor.platform,
                legacy_sensor.unique_id,
            )
            hass.states.async_set(override_id, "off")
            hass.states.async_set(legacy_id, "on")

            def make_adapter():
                a = NativeControlAdapter(
                    hass, climate, zones, commission, guard, observed, authority
                )
                a.watch_owner(owner_binding, legacy_binding)
                return a

            adapter = make_adapter()
            epoch_no = 0

            def permit(d, **kwargs):
                nonlocal current
                current = Guard(f"lease-{epoch_no}", "test-rev", now(), True, False, True, d)
                if kwargs:
                    current = replace(current, **kwargs)

            async def arm(d, **kwargs):
                nonlocal epoch_no, failure
                epoch_no += 1
                failure = None
                # reset mock provider evidence, not actual state, for independent fault tests.
                for b in targets.values():
                    provider[b.feedback_id] = Evidence(
                        b.feedback_id,
                        b.feedback_registry_id,
                        b.feedback_platform,
                        now(),
                        seq,
                        "closed",
                        authority,
                    )
                permit(d, **kwargs)
                lease = Lease(f"lease-{epoch_no}", "test-rev", now() + timedelta(seconds=60), True)
                assert await adapter.arm(lease)
                return lease

            if duration:
                # All values below are synthetic fixture values, not Actron limits.
                p = Policy(dict.fromkeys(zone_names, 1.0), 2.0, 180.0, 180.0, True)
                desired = {z: z in ("study", "media", "living") for z in zone_names}
                opened = {z: desired[z] for z in zone_names}
                position = {z: 100.0 if opened[z] else 0.0 for z in zone_names}
                baseline = Snapshot(
                    True,
                    True,
                    True,
                    False,
                    False,
                    "permit",
                    True,
                    300.0,
                    300.0,
                    desired,
                    opened,
                    position,
                    True,
                )
                adjustment = Adjustment(
                    22.5,
                    22.5,
                    "medium",
                    "medium",
                    16,
                    30,
                    0.5,
                    frozenset({"low", "medium", "high"}),
                    True,
                    True,
                )
                scenarios = [
                    (
                        "open_requested",
                        replace(
                            baseline,
                            open=dict(opened, study=False),
                            position=dict(position, study=0),
                        ),
                        Op.OPEN,
                    ),
                    ("start_permitted", replace(baseline, cooling=False), Op.START),
                    (
                        "minimum_airflow_lost",
                        replace(baseline, position=dict(position, study=0, media=0)),
                        Op.STOP,
                    ),
                    (
                        "dwell_blocks_start",
                        replace(baseline, cooling=False, since_off_s=20),
                        Op.HOLD,
                    ),
                    ("demand_blocks_start", replace(baseline, cooling=False, demand=True), Op.HOLD),
                    ("manual_override", replace(baseline, override=True), Op.HOLD),
                    ("legacy_active", replace(baseline, legacy_quiesced=False), Op.HOLD),
                    ("unknown_freshness", replace(baseline, fresh=None), Op.HOLD),
                    (
                        "close_safe_extra",
                        replace(
                            baseline,
                            open=dict(opened, guest=True),
                            position=dict(position, guest=100),
                        ),
                        Op.CLOSE,
                    ),
                    (
                        "minimum_run",
                        replace(baseline, desired=dict.fromkeys(zone_names, False), since_on_s=20),
                        Op.HOLD,
                    ),
                    (
                        "stop_no_demand",
                        replace(baseline, desired=dict.fromkeys(zone_names, False)),
                        Op.STOP,
                    ),
                    ("reserve_stop", replace(baseline, energy="stop"), Op.STOP),
                    (
                        "feedback_unknown",
                        replace(baseline, position=dict(position, study=None)),
                        Op.HOLD,
                    ),
                ]
                scenarios.extend([("setpoint", baseline, Op.SETPOINT), ("fan", baseline, Op.FAN)])
                from integrated_smart_ac_policy import IntegratedPolicy

                integrated = IntegratedPolicy(hass)
                await integrated.setup()
                integrated_confirmed = 0
                integrated_holds = 0
                start = now()
                deadline = hass.loop.time() + duration
                cycles = 0
                verified = 0
                holds = 0
                faults = 0
                print(
                    "ENDURANCE_START",
                    start.isoformat(),
                    "duration_seconds",
                    duration,
                    "deadline",
                    (start + timedelta(seconds=duration)).isoformat(),
                    flush=True,
                )
                while hass.loop.time() < deadline:
                    await core_heartbeat()
                    (
                        policy_label,
                        sim_at,
                        period,
                        target,
                        policy_d,
                        policy_snap,
                    ) = await integrated.sample(cycles)
                    adapter.disarm()
                    hass.states.async_set(override_id, "on" if policy_snap.override else "off")
                    hass.states.async_set(legacy_id, "on")
                    await hass.async_block_till_done()
                    policy_start = len(commands)
                    if policy_snap.override:
                        epoch_no += 1
                        permit(policy_d, manual_override=True)
                        assert not await adapter.arm(
                            Lease(
                                f"lease-{epoch_no}", "test-rev", now() + timedelta(seconds=60), True
                            )
                        )
                        integrated_holds += 1
                    else:
                        await arm(policy_d)
                        receipt = await adapter.execute(policy_d)
                        if policy_d.op is Op.HOLD:
                            assert receipt.status == "hold" and not receipt.attempted
                            integrated_holds += 1
                        else:
                            assert receipt.confirmed, (policy_label, receipt)
                            integrated.confirm(policy_d)
                            integrated_confirmed += 1
                    adapter.disarm()
                    assert len(commands) - policy_start == (0 if policy_d.op is Op.HOLD else 1)
                    print(
                        "INTEGRATED_POLICY",
                        cycles + 1,
                        now().isoformat(),
                        policy_label,
                        sim_at.isoformat(),
                        period,
                        target,
                        policy_d.op.value,
                        policy_d.zone,
                        policy_d.value,
                        "confirmed",
                        integrated_confirmed,
                        "holds",
                        integrated_holds,
                        flush=True,
                    )
                    label, snap, expected = scenarios[cycles % len(scenarios)]
                    adj = (
                        replace(adjustment, observed_target_c=23.0)
                        if label == "setpoint"
                        else replace(adjustment, observed_fan="low")
                        if label == "fan"
                        else None
                    )
                    d = plan_complete(snap, p, adj)
                    assert d.op is expected, (label, d, expected)
                    n = len(commands)
                    adapter.disarm()
                    hass.states.async_set(override_id, "on" if snap.override else "off")
                    hass.states.async_set(legacy_id, "on" if snap.legacy_quiesced else "off")
                    await hass.async_block_till_done()
                    if snap.override or not snap.legacy_quiesced:
                        epoch_no += 1
                        permit(
                            d, manual_override=snap.override, legacy_quiesced=snap.legacy_quiesced
                        )
                        assert not await adapter.arm(
                            Lease(
                                f"lease-{epoch_no}", "test-rev", now() + timedelta(seconds=60), True
                            )
                        )
                        holds += 1
                    else:
                        await arm(d)
                        contender = make_adapter()
                        assert not await contender.arm(
                            Lease(
                                f"lease-{epoch_no}", "test-rev", now() + timedelta(seconds=60), True
                            )
                        )
                        contender.close()
                        if expected is Op.HOLD:
                            assert (await adapter.execute(d)).status == "hold"
                            holds += 1
                        elif cycles % 17 == 0:
                            failure = "state_spoof"
                            r = await adapter.execute(d)
                            assert r.status == "feedback_unconfirmed" and r.attempted
                            faults += 1
                            adapter.close()
                            assert hass.data.get(_WRITER_SLOT) is adapter
                            contender = make_adapter()
                            assert not await contender.arm(
                                Lease(
                                    f"lease-{epoch_no}",
                                    "test-rev",
                                    now() + timedelta(seconds=60),
                                    True,
                                )
                            )
                            contender.close()
                            # Test harness simulates full independent owner reconciliation.
                            # Actual controller exposes no latch-reset route.
                            hass.data.pop(_WRITER_SLOT)
                            adapter = make_adapter()
                        else:
                            r = await adapter.execute(d)
                            assert r.confirmed, (label, r)
                            verified += 1
                        adapter.disarm()
                    assert len(commands) - n == (0 if expected is Op.HOLD else 1)
                    cycles += 1
                    print(
                        "ENDURANCE_SAMPLE",
                        cycles,
                        now().isoformat(),
                        label,
                        d.op.value,
                        "confirmed",
                        verified,
                        "holds",
                        holds,
                        "faults",
                        faults,
                        flush=True,
                    )
                    remaining = deadline - hass.loop.time()
                    if remaining > 0:
                        await asyncio.sleep(min(interval, remaining))
                await core_heartbeat()
                integrated.close()
                adapter.close()
                assert hass.data.get(_WRITER_SLOT) is None
                restarted = make_adapter()
                assert (
                    await restarted.execute(Decision(Op.START, "restart"))
                ).status == "not_armed"
                restarted.close()
                elapsed = (now() - start).total_seconds()
                assert elapsed >= duration - 0.2
                print(
                    "ENDURANCE_PASS",
                    now().isoformat(),
                    "elapsed",
                    round(elapsed, 3),
                    "cycles",
                    cycles,
                    "confirmed",
                    verified,
                    "holds",
                    holds,
                    "ambiguous_faults",
                    faults,
                    "integrated_confirmed",
                    integrated_confirmed,
                    "integrated_holds",
                    integrated_holds,
                    "restart_disarmed",
                    flush=True,
                )
                return

            first = Decision(Op.OPEN, "synthetic", "study")
            assert (await adapter.execute(first)).status == "not_armed"
            lease = await arm(first)
            contender = make_adapter()
            assert not await contender.arm(lease), "exclusive writer across adapters"
            contender.close()
            cases = [
                *(Decision(Op.OPEN, "test", z) for z in zone_names),
                Decision(Op.START, "test"),
                Decision(Op.SETPOINT, "test", value=22.5),
                Decision(Op.FAN, "test", value="medium"),
                Decision(Op.STOP, "test"),
                *(Decision(Op.CLOSE, "test", z) for z in zone_names),
            ]
            for d in cases:
                permit(d)
                receipt = await adapter.execute(d)
                assert receipt.confirmed, (d, receipt)
            assert len(commands) == 18
            adapter.disarm()
            assert not await adapter.arm(lease), "replay owner lease"
            print("18 synthetic commands acknowledged through real HA ServiceRegistry", flush=True)

            # Bad target or value: no actual service dispatch.
            for d in (
                Decision(Op.OPEN, "bad", "foreign"),
                Decision(Op.SETPOINT, "bad", value=31),
                Decision(Op.SETPOINT, "bad", value=22.3),
                Decision(Op.SETPOINT, "bad", value=float("inf")),
                Decision(Op.FAN, "bad", value="auto"),
                Decision(Op.START, "bad", value=1),
            ):
                await arm(d)
                r = await adapter.execute(d)
                assert r.status == "invalid_command" and not r.attempted
            assert len(commands) == 18

            # Full manual override or unidentified ownership/guard must never send.
            for changed in (
                {"manual_override": True},
                {"manual_override": None},
                {"legacy_quiesced": False},
                {"legacy_quiesced": None},
                {"equipment_verified": False},
                {"revision": "changed"},
                {"epoch": "foreign"},
                {"observed_at": now() - timedelta(minutes=1)},
            ):
                await arm(first)
                permit(first, **changed)
                assert not (await adapter.execute(first)).attempted
            assert len(commands) == 18
            print(
                "Rejected invalid target/value and stale/unknown/overridden ownership guard",
                flush=True,
            )

            # Every rejected feedback case has exactly one attempt and cannot retry.
            for fault in (
                "lost",
                "stale",
                "spoof",
                "wrong_identity",
                "replay",
                "contradict",
                "state_spoof",
            ):
                await arm(first)
                failure = fault
                n = len(commands)
                r = await adapter.execute(first)
                assert r.status == "feedback_unconfirmed" and r.attempted and not r.confirmed, (
                    fault,
                    r,
                )
                assert (await adapter.execute(first)).status == "not_armed"
                assert len(commands) == n + 1
                another = make_adapter()
                assert not await another.arm(
                    Lease(f"lease-{epoch_no}", "test-rev", now() + timedelta(seconds=60), True)
                ), "uncertain command reserves writer slot"
                another.close()
                adapter.close()
                assert hass.data.get(_WRITER_SLOT) is adapter
                # Dispose the isolated synthetic fixture for next independent fault.
                hass.data.pop(_WRITER_SLOT)
                adapter = make_adapter()
            print(
                "Rejected lost, stale, spoofed, mismatched, replayed and contradictory feedback",
                flush=True,
            )

            # Manual or legacy changes while service is in-flight disarm; never retry.
            for fault in ("override", "legacy"):
                await arm(first)
                failure = fault
                r = await adapter.execute(first)
                assert r.status == "disarmed_after_attempt" and r.attempted
                assert (await adapter.execute(first)).status == "not_armed"

            await arm(first)
            failure = "delay"
            task = asyncio.create_task(adapter.execute(first))
            await asyncio.wait_for(dispatched.wait(), 1)
            assert (await adapter.execute(first)).status == "in_flight"
            adapter.owner_changed(True, True)
            release.set()
            r = await task
            assert r.status == "disarmed_after_attempt"
            assert (await adapter.execute(first)).status == "not_armed"
            print("Serialized one in flight; override and legacy reactivation disarm", flush=True)

            await arm(first)
            failure = "timeout"
            n = len(commands)
            r = await adapter.execute(first)
            assert r.status == "delivery_unknown" and r.attempted and not r.confirmed
            assert (await adapter.execute(first)).status == "not_armed"
            assert len(commands) == n + 1
            # Uncertain delivery requires external reconciliation, not automatic re-arm.
            assert hass.data.get(_WRITER_SLOT) is adapter
            adapter.close()
            hass.data.pop(_WRITER_SLOT)
            adapter = make_adapter()
            # An expired permit cannot arm even with current guard.
            epoch_no += 1
            permit(first)
            assert not await adapter.arm(Lease(f"lease-{epoch_no}", "test-rev", now(), True))
            assert not await adapter.arm(
                Lease(f"lease-{epoch_no}", "test-rev", now() + timedelta(seconds=60), False)
            )
            print(
                "Transport timeout disarms without retry; expired and unauthorized leases rejected",
                flush=True,
            )

            # Native state-change lifecycle: a global override invalidates all zones.
            await arm(first)
            hass.states.async_set(override_id, "on")
            await hass.async_block_till_done()
            assert (await adapter.execute(first)).status == "not_armed"
            epoch_no += 1
            permit(first)
            assert not await adapter.arm(
                Lease(f"lease-{epoch_no}", "test-rev", now() + timedelta(seconds=60), True)
            )
            hass.states.async_set(override_id, "off")
            await hass.async_block_till_done()
            # Clearing an override must not auto-arm.
            assert (await adapter.execute(first)).status == "not_armed"
            await arm(first)
            hass.states.async_set(legacy_id, "unavailable")
            await hass.async_block_till_done()
            assert (await adapter.execute(first)).status == "not_armed"
            hass.states.async_set(legacy_id, "on")
            await hass.async_block_till_done()
            print("Native owner state listeners disarm and never auto-rearm", flush=True)

            # Spoofed or stale prior feedback blocks before any attempt.
            await arm(first)
            b = zones["study"]
            provider[b.feedback_id] = replace(provider[b.feedback_id], authority=object())
            n = len(commands)
            assert (await adapter.execute(first)).status == "feedback_unavailable"
            assert len(commands) == n
            await arm(first)
            provider[b.feedback_id] = replace(
                provider[b.feedback_id], observed_at=now() - timedelta(minutes=1)
            )
            assert (await adapter.execute(first)).status == "feedback_unavailable"
            assert len(commands) == n

            # Replacement registry identity never receives a command.
            await arm(first)
            b = zones["study"]
            registry.async_remove(b.entity_id)
            replacement = registry.async_get_or_create(
                "switch", "synthetic_test", "replacement", suggested_object_id="synthetic_study"
            )
            assert replacement.id != b.registry_id
            assert (await adapter.execute(first)).status == "binding_changed"
            adapter.close()
            restarted = make_adapter()
            assert (await restarted.execute(first)).status == "not_armed"
            print("Registry replacement rejected; new runtime always disarmed", flush=True)
            restarted.close()
            print(
                "Native synthetic acceptance PASS; no actual transport or production control",
                flush=True,
            )
        finally:
            await hass.async_stop()


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING)
    sys.addaudithook(loopback_only)
    parser = argparse.ArgumentParser()
    parser.add_argument("--seconds", type=int, default=0)
    parser.add_argument("--interval", type=float, default=30)
    args = parser.parse_args()
    assert 0 <= args.seconds <= 3600 and args.interval >= 0.1
    asyncio.run(main(args.seconds, args.interval))
