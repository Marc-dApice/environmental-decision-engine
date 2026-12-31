"""Exact released Alpha24 -> Alpha25 -> cold restart -> rollback -> re-upgrade; loopback only."""

import argparse
import asyncio
import json
import subprocess
import sys
import tempfile
from ipaddress import IPv4Interface
from pathlib import Path
from typing import Any
from unittest.mock import patch
from uuid import UUID, uuid4

from accept_ha import bootstrap, loopback_only, wait_for
from accept_upgrade import extract_distribution, free_port, onboarding, remove_integration
from homeassistant.helpers import entity_registry as er

LEGACY = "ha.input_" + "a" * 64
ALIAS = "ede_input.synthetic_legacy_alias"
CANON = "ede_input.synthetic_canonical"
SOURCE = "sensor.synthetic_legacy_fixture"
OUTPUT = "sensor.ede_sm_synthetic_persisted_alias"


async def phase(config: Path, kind: str, port: int) -> None:
    sys.path.insert(0, str(config))
    hass = await bootstrap(config, port)
    try:
        from custom_components.ede import EDE_VERSION, connections, peer_lan
        from custom_components.ede.core.errors import ContractError
        from custom_components.ede.peer_store import PeerStore

        def open_isolated(directory: Path) -> PeerStore:
            if not directory.exists():
                directory.mkdir(parents=True)
                identity = uuid4()
                (directory / "identity").write_text(str(identity))
                return PeerStore.create(
                    directory / "peers.sqlite3", identity=identity, isolated=True
                )
            return PeerStore(
                directory / "peers.sqlite3",
                identity=UUID((directory / "identity").read_text()),
                isolated=True,
            )

        async def adapters(_hass: Any) -> list[dict[str, Any]]:
            return [{"enabled": True, "ipv4": [{"address": "127.0.0.1", "network_prefix": 8}]}]

        def interface(address: str, _adapters: Any) -> IPv4Interface:
            assert address == "127.0.0.1"
            return IPv4Interface("127.0.0.1/8")

        def peer_address(net: IPv4Interface, address: str) -> str:
            assert net.ip.is_loopback and address == "127.0.0.1"
            return address

        with (
            patch.object(connections, "open_store", open_isolated),
            patch.object(connections, "async_get_adapters", adapters),
            patch.object(connections, "local_network", interface),
            patch.object(connections, "check_peer_address", peer_address),
            patch.object(peer_lan, "check_peer_address", peer_address),
        ):
            evidence_file = config / "alias-evidence.json"
            if kind == "base":
                assert EDE_VERSION == "0.1.0-alpha.24"
                flow = await hass.config_entries.flow.async_init("ede", context={"source": "user"})
                result = await hass.config_entries.flow.async_configure(
                    flow["flow_id"], {"name": "Synthetic persisted source"}
                )
                entry = result["result"]
                native = er.async_get(hass).async_get_or_create(
                    "sensor",
                    "sensor",
                    "synthetic-legacy-registration",
                    suggested_object_id="synthetic_legacy_fixture",
                )
                assert native.entity_id == SOURCE
                doc = {
                    "schema_version": 1,
                    "revision": "synthetic-legacy-revision",
                    "registered_inputs": [
                        {
                            "identifier": LEGACY,
                            "entity_id": SOURCE,
                            "registry_id": native.id,
                            "integration_domain": "sensor",
                            "data_type": "number",
                            "source_unit": "C",
                        },
                        {
                            "identifier": CANON,
                            "entity_id": "sensor.synthetic_canonical",
                            "integration_domain": "sensor",
                            "data_type": "number",
                            "source_unit": "C",
                        },
                    ],
                    "logical_inputs": [
                        {
                            "identifier": "custom.synthetic_legacy",
                            "domain": "custom",
                            "display_name": "Synthetic retained logical",
                            "data_type": "number",
                            "unit": "C",
                            "measurement_semantics": "temperature",
                            "measurement_scope": "synthetic",
                            "publication": {"suggested_entity_id": OUTPUT},
                        }
                    ],
                    "source_mappings": [
                        {
                            "identifier": "source.synthetic_legacy",
                            "logical_input_id": "custom.synthetic_legacy",
                            "physical_source_id": "physical.synthetic_legacy",
                            "registered_input_id": LEGACY,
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
                hass.states.async_set(SOURCE, "22", {"unit_of_measurement": "C"})
                hass.states.async_set(
                    "sensor.synthetic_canonical", "21", {"unit_of_measurement": "C"}
                )
                await wait_for(
                    lambda: hass.states.get(OUTPUT) is not None
                    and hass.states.get(OUTPUT).state not in {"unknown", "unavailable"}
                    and float(hass.states.get(OUTPUT).state) == 22,
                    "baseline retained mapped output",
                )
                output = er.async_get(hass).async_get(OUTPUT)
                assert output
                con = entry.runtime_data.connections
                await con.command("enable", {"address": "127.0.0.1", "port": free_port()})
                peer = uuid4()
                await con.command(
                    "pair_export",
                    {
                        "peer_id": str(peer),
                        "peer_address": "127.0.0.1",
                        "name": "Synthetic receiver",
                        "share_ids": [CANON],
                    },
                )
                evidence = {
                    "entry_id": entry.entry_id,
                    "document": entry.runtime_data.document.to_dict(),
                    "registry": output.id,
                    "unique": output.unique_id,
                    "source_registry": native.id,
                    "peer": str(peer),
                    "sender": str(con.store.identity),
                    "pin": con.fingerprint,
                }
                evidence_file.write_text(json.dumps(evidence), encoding="utf-8")
                await con.command("disable", {})
                return
            evidence = json.loads(evidence_file.read_text(encoding="utf-8"))
            entry = hass.config_entries.async_get_entry(evidence["entry_id"])
            assert entry is not None and entry.state.value == "loaded"
            assert entry.runtime_data.document.to_dict() == evidence["document"]
            native = er.async_get(hass).async_get(SOURCE)
            output = er.async_get(hass).async_get(OUTPUT)
            assert (
                native
                and native.id == evidence["source_registry"]
                and output
                and output.id == evidence["registry"]
                and output.unique_id == evidence["unique"]
            )
            assert hass.states.is_state(OUTPUT, "unavailable")
            hass.states.async_set(SOURCE, "24", {"unit_of_measurement": "C"})
            hass.states.async_set("sensor.synthetic_canonical", "21", {"unit_of_measurement": "C"})
            await wait_for(
                lambda: hass.states.get(OUTPUT).state not in {"unknown", "unavailable"}
                and float(hass.states.get(OUTPUT).state) == 24,
                f"{kind} original logical still uses same immutable source",
            )
            con = entry.runtime_data.connections
            # Cold restart must not recreate listener or grant.
            assert con.network is None and con.listener is None
            await con.command("enable", {"address": "127.0.0.1", "port": free_port()})
            assert (
                str(con.store.identity) == evidence["sender"] and con.fingerprint == evidence["pin"]
            )
            status = await con.command("status", {})
            assert status["peers"][0]["peer_id"] == evidence["peer"]
            peer = UUID(evidence["peer"])
            draft = {"source_id": LEGACY, "input_id": ALIAS, "peer_id": str(peer)}
            if kind == "upgrade":
                assert EDE_VERSION == "0.1.0-alpha.25" and status["peers"][0][
                    "shared_input_ids"
                ] == [CANON]
                review = await con.command("alias_preview", draft)
                await con.command("alias_commit", {**draft, "confirmation": review["confirmation"]})
                assert (await con.command("status", {}))["peers"][0]["shared_input_ids"] == [CANON]
                await con.command("share", {"peer_id": str(peer), "share_ids": [CANON, ALIAS]})
                evidence["alias"] = entry.options["legacy_export_aliases"]
                evidence_file.write_text(json.dumps(evidence), encoding="utf-8")
                assert ALIAS in {r.reading.spec.input_id for r in con._raw_for_peer(peer)}
            elif kind == "restart":
                assert (
                    EDE_VERSION == "0.1.0-alpha.25"
                    and entry.options["legacy_export_aliases"] == evidence["alias"]
                )
                assert set(status["peers"][0]["shared_input_ids"]) == {CANON, ALIAS}
                assert ALIAS in {r.reading.spec.input_id for r in con._raw_for_peer(peer)}
                try:
                    await con.command("alias_preview", draft)
                except ContractError:
                    pass
                else:
                    raise AssertionError("Persisted alias identity reused")
                review = await con.command("alias_disable_preview", {"input_id": ALIAS})
                await con.command(
                    "alias_disable_commit",
                    {"input_id": ALIAS, "confirmation": review["confirmation"]},
                )
                evidence["tombstone"] = entry.options["legacy_export_aliases"]
                evidence_file.write_text(json.dumps(evidence), encoding="utf-8")
                assert evidence["tombstone"][0]["disabled"] is True
                assert ALIAS not in {r.reading.spec.input_id for r in con._raw_for_peer(peer)}
            elif kind == "rollback":
                assert (
                    EDE_VERSION == "0.1.0-alpha.24"
                    and entry.options["legacy_export_aliases"] == evidence["tombstone"]
                )
                assert ALIAS not in {r["input_id"] for r in status["local_inputs"]}
            elif kind == "reupgrade":
                assert (
                    EDE_VERSION == "0.1.0-alpha.25"
                    and entry.options["legacy_export_aliases"] == evidence["tombstone"]
                )
                assert ALIAS not in {r["input_id"] for r in status["local_inputs"]}
                try:
                    await con.command("alias_preview", draft)
                except ContractError:
                    pass
                else:
                    raise AssertionError("Disabled alias reused after rollback")
            assert entry.runtime_data.document.to_dict() == evidence["document"]
            assert CANON in {
                r["input_id"] for r in (await con.command("status", {}))["local_inputs"]
            }
            await con.command("disable", {})
            print(
                f"VERIFIED {kind}: native peer identity/pin, canonical raw grant, "
                "registered/mapped source unchanged, alias persisted/withheld appropriately",
                flush=True,
            )
    finally:
        await hass.async_stop()


def main(base: Path, candidate: Path) -> None:
    with tempfile.TemporaryDirectory(prefix="ede-legacy-alias-restart-") as temp:
        config = Path(temp)
        onboarding(config)
        port = free_port()
        current = None
        for kind, archive in (
            ("base", base),
            ("upgrade", candidate),
            ("restart", candidate),
            ("rollback", base),
            ("reupgrade", candidate),
        ):
            if archive != current:
                if current is not None:
                    remove_integration(config)
                extract_distribution(archive, config)
                current = archive
            subprocess.run(
                [
                    sys.executable,
                    str(Path(__file__).resolve()),
                    "--config",
                    str(config),
                    "--port",
                    str(port),
                    "--phase",
                    kind,
                ],
                check=True,
            )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", nargs="?", type=Path)
    parser.add_argument("candidate", nargs="?", type=Path)
    parser.add_argument("--phase", choices=("base", "upgrade", "restart", "rollback", "reupgrade"))
    parser.add_argument("--config", type=Path)
    parser.add_argument("--port", type=int)
    args = parser.parse_args()
    if args.phase:
        sys.addaudithook(loopback_only)
        asyncio.run(phase(args.config, args.phase, args.port))
    else:
        main(args.base.resolve(), args.candidate.resolve())
