"""Upgrade the exact EDE alpha.1 package to a candidate in isolated Core."""

import argparse
import asyncio
import json
import shutil
import socket
import subprocess
import sys
import tempfile
import zipfile
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path
from typing import Any

from homeassistant.components.recorder.db_schema import StatisticsRuns
from homeassistant.components.recorder.history import get_significant_states
from homeassistant.components.recorder.statistics import (
    get_last_short_term_statistics,
    get_last_statistics,
    get_metadata,
)
from homeassistant.components.recorder.tasks import StatisticsTask
from homeassistant.components.recorder.util import session_scope  # type: ignore[attr-defined]
from homeassistant.const import __version__
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.recorder import get_instance

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.accept_ha import bootstrap, loopback_only, wait_for  # noqa: E402

PRIMARY = "sensor.synthetic_upgrade_primary"
BACKUP = "sensor.synthetic_upgrade_backup"
LOGICAL_INPUT = "custom.external_temprature"
EXPECTED_OUTPUT = "sensor.ede_sm_custom_dexternal_utemprature"
EXPECTED_LABEL = "EDE SM \N{EN DASH} Sandbox External Temperature"
EVIDENCE = "alpha2-upgrade-evidence.json"


def extract_distribution(archive: Path, config: Path) -> None:
    """Extract either release ZIP layout into a Home Assistant config directory."""
    with zipfile.ZipFile(archive) as package:
        members = package.namelist()
        if "manifest.json" in members and all(
            not member.startswith("custom_components/") for member in members
        ):
            target = config / "custom_components" / "ede"
        elif "custom_components/ede/manifest.json" in members and all(
            member.startswith("custom_components/ede/") for member in members
        ):
            target = config
        else:
            raise ValueError("Use an EDE distribution or recovery ZIP")
        package.extractall(target)


def remove_integration(config: Path) -> None:
    """Remove only the integration directory from the temporary fixture."""
    target = (config / "custom_components" / "ede").resolve()
    root = config.resolve()
    if target.parent != (root / "custom_components") or not target.is_relative_to(root):
        raise ValueError(f"Refusing to remove unexpected path: {target}")
    shutil.rmtree(target)


def onboarding(config: Path) -> None:
    """Mark the disposable fixture as onboarded."""
    storage = config / ".storage"
    storage.mkdir()
    (storage / "onboarding").write_text(
        json.dumps(
            {
                "version": 4,
                "minor_version": 1,
                "key": "onboarding",
                "data": {"done": ["user", "core_config", "analytics", "integration"]},
            }
        ),
        encoding="utf-8",
    )


def free_port() -> int:
    """Reserve a loopback port for the next fixture process."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


async def add_mapping(hass: Any, entry: Any, entity: str, priority: int) -> None:
    """Use the versioned alpha.1 options flow to add a source mapping."""
    options = await hass.config_entries.options.async_init(entry.entry_id)
    form = await hass.config_entries.options.async_configure(
        options["flow_id"], {"next_step_id": "mapping"}
    )
    result = await hass.config_entries.options.async_configure(
        form["flow_id"],
        {
            "logical_input": "external_temprature",
            "display_name": "Sandbox External Temperature",
            "entity": entity,
            "data_type": "number",
            "source_unit": "°C",
            "unit": "°C",
            "measurement_scope": "sandbox outdoor temperature",
            "priority": priority,
            "freshness": 120,
            "recovery": 1,
            "verified": True,
        },
    )
    assert result["type"] == "create_entry", result
    await hass.async_block_till_done()


def ede_resolved_entry(registry: Any) -> Any:
    """Find the sole configured resolved temperature registry entry."""
    matches = [
        item
        for item in registry.entities.values()
        if item.platform == "ede"
        and item.domain == "sensor"
        and item.unique_id.endswith(f":{LOGICAL_INPUT}")
    ]
    assert len(matches) == 1, matches
    return matches[0]


async def history(hass: Any, entity_id: str, start: datetime) -> list[Any]:
    """Read all state rows for one synthetic output."""
    recorder = get_instance(hass)
    await recorder.async_block_till_done()
    result = await recorder.async_add_executor_job(
        partial(
            get_significant_states,
            hass,
            start,
            datetime.now(UTC) + timedelta(seconds=1),
            [entity_id],
            significant_changes_only=False,
            include_start_time_state=False,
        )
    )
    return result.get(entity_id, [])


async def baseline(config: Path, port: int) -> None:
    """Create persistent alpha.1 config, identity and Recorder history."""
    sys.path.insert(0, str(config))
    hass = await bootstrap(config, port)
    started = datetime.now(UTC) - timedelta(seconds=1)
    try:
        flow = await hass.config_entries.flow.async_init("ede", context={"source": "user"})
        created = await hass.config_entries.flow.async_configure(
            flow["flow_id"], {"name": "EDE alpha.1 upgrade fixture"}
        )
        assert created["type"] == "create_entry", created
        entry = created["result"]
        registry = er.async_get(hass)
        first = registry.async_get_or_create(
            "sensor",
            "input_number",
            "ede_upgrade_primary",
            suggested_object_id="synthetic_upgrade_primary",
        )
        second = registry.async_get_or_create(
            "sensor",
            "input_number",
            "ede_upgrade_backup",
            suggested_object_id="synthetic_upgrade_backup",
        )
        assert (first.entity_id, second.entity_id) == (PRIMARY, BACKUP)
        await add_mapping(hass, entry, PRIMARY, 10)
        await add_mapping(hass, entry, BACKUP, 20)
        await wait_for(
            lambda: bool(
                [
                    item
                    for item in registry.entities.values()
                    if item.platform == "ede" and item.unique_id.endswith(f":{LOGICAL_INPUT}")
                ]
            ),
            "alpha.1 resolved entity registration",
        )
        resolved = ede_resolved_entry(registry)
        original_entity_id = resolved.entity_id
        assert original_entity_id == EXPECTED_OUTPUT
        assert resolved.original_name == EXPECTED_LABEL
        hass.states.async_set(
            PRIMARY,
            "20",
            {"device_class": "temperature", "unit_of_measurement": "°C"},
        )
        hass.states.async_set(
            BACKUP,
            "19",
            {"device_class": "temperature", "unit_of_measurement": "°C"},
        )
        await wait_for(
            lambda: (state := hass.states.get(original_entity_id)) is not None
            and state.state == "20.0",
            "alpha.1 resolved observation",
        )
        alpha1_state = hass.states.get(original_entity_id)
        assert alpha1_state is not None
        assert "device_class" not in alpha1_state.attributes
        assert "state_class" not in alpha1_state.attributes
        for value in ("20.5", "21", "21.5"):
            hass.states.async_set(
                PRIMARY,
                value,
                {"device_class": "temperature", "unit_of_measurement": "°C"},
                force_update=True,
            )
            await asyncio.sleep(0.12)
        rows = await history(hass, EXPECTED_OUTPUT, started)
        assert len(rows) >= 3, rows
        document = entry.options["document"]
        assert len(document["source_mappings"]) == 2
        assert all("measurement_boundary" in item for item in document["source_mappings"])
        evidence = {
            "entry_id": entry.entry_id,
            "registry_id": resolved.id,
            "unique_id": resolved.unique_id,
            "entity_id": EXPECTED_OUTPUT,
            "name": resolved.name,
            "original_name": resolved.original_name,
            "document": document,
            "history_start": started.isoformat(),
            "history_count": len(rows),
            "alpha1_original_entity_id": original_entity_id,
        }
        (config / EVIDENCE).write_text(json.dumps(evidence, indent=2), encoding="utf-8")
        module = __import__("custom_components.ede", fromlist=["__file__"])
        assert module.__file__ is not None
        assert Path(module.__file__).is_relative_to(config), module.__file__
        print(
            "Verified released alpha.1 lacks temperature statistics metadata while retaining "
            f"{len(rows)} Recorder rows",
            flush=True,
        )
    finally:
        await hass.async_stop()


async def initial_alpha2(config: Path, port: int) -> None:
    """Verify the initial alpha.2 migrates to minor v2 without fixing the legacy typo."""
    sys.path.insert(0, str(config))
    evidence = json.loads((config / EVIDENCE).read_text(encoding="utf-8"))
    hass = await bootstrap(config, port)
    try:
        entry = hass.config_entries.async_get_entry(evidence["entry_id"])
        assert entry is not None
        await wait_for(lambda: entry.state.value == "loaded", "initial alpha.2 entry loaded")
        assert entry.minor_version == 2
        logical = entry.options["document"]["logical_inputs"][0]
        assert logical["identifier"] == LOGICAL_INPUT
        assert logical.get("measurement_kind", "unspecified") == "unspecified"
        assert logical["publication"]["device_class"] is None
        assert logical["publication"]["state_class"] is None
        registry = er.async_get(hass)
        resolved = registry.async_get(evidence["registry_id"])
        assert resolved is not None
        assert resolved.entity_id == EXPECTED_OUTPUT
        assert resolved.unique_id == evidence["unique_id"]
        assert resolved.original_name == EXPECTED_LABEL
        hass.states.async_set(
            PRIMARY,
            "21.75",
            {"device_class": "temperature", "unit_of_measurement": "°C"},
        )
        hass.states.async_set(
            BACKUP,
            "19",
            {"device_class": "temperature", "unit_of_measurement": "°C"},
        )
        await wait_for(
            lambda: (state := hass.states.get(EXPECTED_OUTPUT)) is not None
            and state.state == "21.75",
            "initial alpha.2 restored observation",
        )
        state = hass.states.get(EXPECTED_OUTPUT)
        assert state is not None
        assert "device_class" not in state.attributes
        assert "state_class" not in state.attributes
        rows = await history(
            hass, EXPECTED_OUTPUT, datetime.fromisoformat(evidence["history_start"])
        )
        assert len(rows) >= evidence["history_count"]
        evidence["initial_alpha2_minor_version"] = entry.minor_version
        evidence["initial_alpha2_history_count"] = len(rows)
        (config / EVIDENCE).write_text(json.dumps(evidence, indent=2), encoding="utf-8")
        print(
            "Verified the initial alpha.2 minor-v2 gap while preserving legacy identity and "
            f"{len(rows)} Recorder rows",
            flush=True,
        )
    finally:
        await hass.async_stop()


def delete_statistics_runs(recorder: Any, start: datetime) -> None:
    """Reset only the chosen synthetic hour's run markers in the disposable database."""
    end = start + timedelta(hours=1)
    with session_scope(session=recorder.get_session()) as session:
        session.query(StatisticsRuns).filter(
            StatisticsRuns.start >= start, StatisticsRuns.start < end
        ).delete(synchronize_session=False)


async def produce_statistics(hass: Any, entity_id: str) -> tuple[int, int]:
    """Run Recorder's real 5-minute and hourly compiler for synthetic EDE states."""
    recorder = get_instance(hass)
    hour = (datetime.now(UTC) - timedelta(hours=2)).replace(minute=0, second=0, microsecond=0)
    attributes = {
        "device_class": "temperature",
        "state_class": "measurement",
        "unit_of_measurement": "°C",
        "friendly_name": "Synthetic resolved temperature",
    }
    for index, minute in enumerate(range(0, 60, 5)):
        hass.states.async_set(
            entity_id,
            str(18 + index / 10),
            attributes,
            force_update=True,
            timestamp=(hour + timedelta(minutes=minute, seconds=30)).timestamp(),
        )
    await recorder.async_block_till_done()
    await recorder.async_add_executor_job(delete_statistics_runs, recorder, hour)
    for minute in range(0, 60, 5):
        recorder.queue_task(StatisticsTask(hour + timedelta(minutes=minute), fire_events=False))
    await recorder.async_block_till_done()
    metadata = await recorder.async_add_executor_job(
        partial(get_metadata, hass, statistic_ids={entity_id})
    )
    short = await recorder.async_add_executor_job(
        partial(
            get_last_short_term_statistics,
            hass,
            20,
            entity_id,
            False,
            {"mean", "min", "max"},
        )
    )
    hourly = await recorder.async_add_executor_job(
        partial(
            get_last_statistics,
            hass,
            5,
            entity_id,
            False,
            {"mean", "min", "max"},
        )
    )
    assert entity_id in metadata, metadata
    assert len(short.get(entity_id, [])) >= 12, short
    assert hourly.get(entity_id), hourly
    return len(short[entity_id]), len(hourly[entity_id])


async def upgraded(config: Path, port: int) -> None:
    """Verify candidate migration, identity, history and statistics."""
    sys.path.insert(0, str(config))
    evidence = json.loads((config / EVIDENCE).read_text(encoding="utf-8"))
    hass = await bootstrap(config, port)
    try:
        entry = hass.config_entries.async_get_entry(evidence["entry_id"])
        assert entry is not None
        await wait_for(lambda: entry.state.value == "loaded", "alpha.2 upgraded entry loaded")
        assert entry.minor_version == 3
        document = entry.options["document"]
        assert len(document["logical_inputs"]) == 1
        logical = document["logical_inputs"][0]
        assert logical["identifier"] == LOGICAL_INPUT
        assert logical["measurement_semantics"] == LOGICAL_INPUT
        assert logical["measurement_kind"] == "instantaneous"
        assert logical["publication"]["device_class"] == "temperature"
        assert logical["publication"]["state_class"] == "measurement"
        assert len(document["source_mappings"]) == 2
        assert all("measurement_boundary" in item for item in document["source_mappings"])
        registry = er.async_get(hass)
        resolved = registry.async_get(evidence["registry_id"])
        assert resolved is not None
        assert resolved.entity_id == evidence["entity_id"]
        assert resolved.unique_id == evidence["unique_id"]
        assert resolved.name == evidence["name"]
        assert resolved.original_name == evidence["original_name"]
        hass.states.async_set(
            PRIMARY,
            "22",
            {"device_class": "temperature", "unit_of_measurement": "°C"},
        )
        hass.states.async_set(
            BACKUP,
            "19",
            {"device_class": "temperature", "unit_of_measurement": "°C"},
        )
        await wait_for(
            lambda: (state := hass.states.get(EXPECTED_OUTPUT)) is not None
            and state.state == "22.0",
            "alpha.2 restored resolved observation",
        )
        upgraded_state = hass.states.get(EXPECTED_OUTPUT)
        assert upgraded_state is not None
        assert upgraded_state.attributes["device_class"] == "temperature"
        assert upgraded_state.attributes["state_class"] == "measurement"
        assert upgraded_state.attributes["unit_of_measurement"] == "°C"
        rows = await history(
            hass, EXPECTED_OUTPUT, datetime.fromisoformat(evidence["history_start"])
        )
        assert len(rows) >= evidence["history_count"], (len(rows), evidence["history_count"])
        short_count, hourly_count = await produce_statistics(hass, EXPECTED_OUTPUT)
        hass.states.async_set(
            PRIMARY,
            "22.5",
            {"device_class": "temperature", "unit_of_measurement": "°C"},
            force_update=True,
        )
        module = __import__("custom_components.ede", fromlist=["__file__"])
        assert module.__file__ is not None
        assert Path(module.__file__).is_relative_to(config), module.__file__
        print(
            "Verified alpha.1 to alpha.2 config, custom entity identity and Recorder history; "
            f"Recorder produced {short_count} short-term and {hourly_count} hourly statistics rows",
            flush=True,
        )
    finally:
        await hass.async_stop()


def run_scenario(
    baseline_package: Path,
    candidate_package: Path,
    intermediate_package: Path | None,
) -> None:
    """Run one persistent upgrade path in separate interpreters."""
    with tempfile.TemporaryDirectory(prefix="ede-upgrade-") as temp:
        config = Path(temp)
        onboarding(config)
        extract_distribution(baseline_package, config)
        port = free_port()
        command = [
            sys.executable,
            str(Path(__file__).resolve()),
            "--phase",
            "baseline",
            "--config",
            str(config),
            "--port",
            str(port),
        ]
        subprocess.run(command, check=True)
        remove_integration(config)
        if intermediate_package is not None:
            extract_distribution(intermediate_package, config)
            subprocess.run(
                [
                    sys.executable,
                    str(Path(__file__).resolve()),
                    "--phase",
                    "intermediate",
                    "--config",
                    str(config),
                    "--port",
                    str(port),
                ],
                check=True,
            )
            remove_integration(config)
        extract_distribution(candidate_package, config)
        subprocess.run(
            [
                sys.executable,
                str(Path(__file__).resolve()),
                "--phase",
                "upgrade",
                "--config",
                str(config),
                "--port",
                str(port),
            ],
            check=True,
        )


def orchestrate(
    baseline_package: Path,
    candidate_package: Path,
    unpatched_alpha2_package: Path | None,
) -> None:
    """Verify direct alpha.1 and, when supplied, initial-alpha.2 upgrade paths."""
    print(f"Home Assistant Core {__version__}", flush=True)
    run_scenario(baseline_package, candidate_package, None)
    if unpatched_alpha2_package is not None:
        run_scenario(baseline_package, candidate_package, unpatched_alpha2_package)


async def run_phase(phase: str, config: Path, port: int) -> None:
    """Run one isolated interpreter phase."""
    sys.addaudithook(loopback_only)
    if phase == "baseline":
        await baseline(config, port)
    elif phase == "intermediate":
        await initial_alpha2(config, port)
    else:
        await upgraded(config, port)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline_package", nargs="?", type=Path)
    parser.add_argument("candidate_package", nargs="?", type=Path)
    parser.add_argument("--unpatched-alpha2-package", type=Path)
    parser.add_argument("--phase", choices=("baseline", "intermediate", "upgrade"))
    parser.add_argument("--config", type=Path)
    parser.add_argument("--port", type=int)
    arguments = parser.parse_args()
    if arguments.phase:
        assert arguments.config is not None and arguments.port is not None
        asyncio.run(run_phase(arguments.phase, arguments.config, arguments.port))
    else:
        assert arguments.baseline_package is not None
        assert arguments.candidate_package is not None
        orchestrate(
            arguments.baseline_package.resolve(),
            arguments.candidate_package.resolve(),
            arguments.unpatched_alpha2_package.resolve()
            if arguments.unpatched_alpha2_package is not None
            else None,
        )
