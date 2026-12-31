"""Isolated released package upgrade preserving input and output identity."""

import argparse
import asyncio
import json
import subprocess
import sys
import tempfile
from pathlib import Path

from accept_ha import bootstrap, loopback_only, wait_for
from accept_upgrade import extract_distribution, free_port, onboarding, remove_integration
from homeassistant.helpers import entity_registry as er

SOURCE = "sensor.synthetic_upgrade_temperature"
OUTPUT = "sensor.ede_sm_synthetic_upgrade"


async def phase(config: Path, kind: str, port: int) -> None:
    sys.path.insert(0, str(config))
    hass = await bootstrap(config, port)
    try:
        from custom_components.ede import EDE_VERSION

        if kind == "base":
            assert EDE_VERSION in {
                "0.1.0-alpha.8",
                "0.1.0-alpha.19",
                "0.1.0-alpha.20",
                "0.1.0-alpha.22",
                "0.1.0-alpha.23",
                "0.1.0-alpha.24",
            }
            flow = await hass.config_entries.flow.async_init("ede", context={"source": "user"})
            created = await hass.config_entries.flow.async_configure(
                flow["flow_id"], {"name": "Synthetic upgrade"}
            )
            entry = created["result"]
            doc = {
                "schema_version": 1,
                "revision": "synthetic-upgrade",
                "registered_inputs": [
                    {
                        "identifier": "ede_input.synthetic_upgrade",
                        "display_name": "Synthetic upgrade input",
                        "entity_id": SOURCE,
                        "integration_domain": "sensor",
                        "data_type": "number",
                        "source_unit": "C",
                    }
                ],
                "logical_inputs": [
                    {
                        "identifier": "custom.synthetic_upgrade",
                        "domain": "custom",
                        "display_name": "Synthetic upgrade",
                        "data_type": "number",
                        "unit": "C",
                        "measurement_semantics": "temperature",
                        "measurement_scope": "synthetic",
                        "publication": {"suggested_entity_id": OUTPUT},
                    }
                ],
                "source_mappings": [
                    {
                        "identifier": "source.synthetic_upgrade",
                        "logical_input_id": "custom.synthetic_upgrade",
                        "physical_source_id": "physical.synthetic_upgrade",
                        "registered_input_id": "ede_input.synthetic_upgrade",
                        "data_type": "number",
                        "source_unit": "C",
                        "measurement_boundary": "synthetic",
                        "semantically_verified": True,
                        "freshness_seconds": 120,
                        "recovery_observations": 1,
                    }
                ],
            }
            hass.config_entries.async_update_entry(entry, options={"document": doc})
            assert await hass.config_entries.async_reload(entry.entry_id)
            hass.states.async_set(SOURCE, "12", {"unit_of_measurement": "C"})

            def baseline_value() -> bool:
                state = hass.states.get(OUTPUT)
                return (
                    state is not None
                    and state.state not in {"unknown", "unavailable"}
                    and float(state.state) == 12
                )

            await wait_for(baseline_value, f"{EDE_VERSION} synthetic mapped value")
            registry = er.async_get(hass).async_get(OUTPUT)
            assert registry is not None
            (config / "evidence.json").write_text(
                json.dumps(
                    {
                        "entry": entry.entry_id,
                        "base_version": EDE_VERSION,
                        "doc": entry.runtime_data.document.to_dict(),
                        "unique": registry.unique_id,
                        "registry": registry.id,
                    },
                    ensure_ascii=True,
                )
            )
        else:
            assert EDE_VERSION in {
                "0.1.0-alpha.17",
                "0.1.0-alpha.19",
                "0.1.0-alpha.20",
                "0.1.0-alpha.21",
                "0.1.0-alpha.22",
                "0.1.0-alpha.23",
                "0.1.0-alpha.24",
                "0.1.0-alpha.25",
            }
            evidence = json.loads((config / "evidence.json").read_text())
            entry = hass.config_entries.async_get_entry(evidence["entry"])
            assert entry is not None and entry.state.value == "loaded"
            actual = entry.runtime_data.document.to_dict()
            # New optional defaults may be serialized, but the source/registry identity and
            # declared semantics must be unchanged.
            for key in ("registered_inputs", "source_mappings", "logical_inputs"):
                for old, new in zip(evidence["doc"][key], actual[key], strict=True):
                    for field, value in old.items():
                        assert new[field] == value, (key, field)
            reg = er.async_get(hass).async_get(OUTPUT)
            assert (
                reg is not None
                and reg.id == evidence["registry"]
                and reg.unique_id == evidence["unique"]
            )
            assert entry.runtime_data.connections.network is None
            assert not entry.runtime_data.connections.directory.exists()
            assert hass.states.is_state(OUTPUT, "unavailable")
            hass.states.async_set(SOURCE, "14", {"unit_of_measurement": "C"})

            def value() -> bool:
                state = hass.states.get(OUTPUT)
                return (
                    state is not None
                    and state.state not in {"unknown", "unavailable"}
                    and float(state.state) == 14
                )

            await wait_for(value, f"{EDE_VERSION} retained output identity and fresh source")
            print(
                f"VERIFIED {evidence['base_version']} -> {EDE_VERSION} mapping, registry identity "
                "and disabled-by-default connections",
                flush=True,
            )
    finally:
        await hass.async_stop()


def main(base: Path, candidate: Path) -> None:
    with tempfile.TemporaryDirectory(prefix="ede-alpha8-upgrade-") as temp:
        config = Path(temp)
        onboarding(config)
        extract_distribution(base, config)
        port = free_port()
        command = [
            sys.executable,
            str(Path(__file__).resolve()),
            "--config",
            str(config),
            "--port",
            str(port),
            "--phase",
        ]
        subprocess.run([*command, "base"], check=True)
        remove_integration(config)
        extract_distribution(candidate, config)
        subprocess.run([*command, "upgrade"], check=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", nargs="?", type=Path)
    parser.add_argument("candidate", nargs="?", type=Path)
    parser.add_argument("--phase", choices=("base", "upgrade"))
    parser.add_argument("--config", type=Path)
    parser.add_argument("--port", type=int)
    args = parser.parse_args()
    if args.phase:
        sys.addaudithook(loopback_only)
        asyncio.run(phase(args.config, args.phase, args.port))
    else:
        main(args.base.resolve(), args.candidate.resolve())
