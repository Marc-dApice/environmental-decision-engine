"""Exercise marked normal sandbox store activation on a disposable actual HA entry."""

import argparse
import asyncio
import sys
import tempfile
from pathlib import Path

from accept_ha import bootstrap, loopback_only
from accept_upgrade import extract_distribution, free_port, onboarding


async def main(package: Path) -> None:
    with tempfile.TemporaryDirectory(prefix="ede-normal-pilot-") as temp:
        config = Path(temp)
        onboarding(config)
        extract_distribution(package, config)
        sys.path.insert(0, str(config))
        hass = await bootstrap(config, free_port())
        try:
            from custom_components.ede.core.errors import ContractError
            from custom_components.ede.peer_mapped_migrate import migrate, rollback_unactivated
            from custom_components.ede.peer_store import PeerStore
            from custom_components.ede.runtime import runtime_for

            flow = await hass.config_entries.flow.async_init("ede", context={"source": "user"})
            created = await hass.config_entries.flow.async_configure(
                flow["flow_id"], {"name": "Synthetic normal receiver"}
            )
            assert created["type"] == "create_entry"
            entry = created["result"]
            runtime = runtime_for(entry)
            original = runtime.document.to_dict()
            conn = runtime.connections
            await conn.prepare()
            base = conn.store
            assert base is not None and not base.isolated
            assert (await conn.status()).get("mapped_protocol") is None
            assert not (await conn.status())["active"]
            assert await hass.config_entries.async_unload(entry.entry_id)
            backup = config / "synthetic-backup.sqlite3"
            await asyncio.to_thread(migrate, base, expected_identity=base.identity, backup=backup)
            assert await hass.config_entries.async_setup(entry.entry_id)
            runtime = runtime_for(entry)
            conn = runtime.connections
            status = await conn.status()
            assert status["mapped_protocol"] == 2 and status["mapped_controls"] is True
            assert status["identity"] == str(base.identity) and not status["active"]
            assert status["local_mapped"] == [] and status["mapped_peers"] == []
            assert runtime.document.to_dict() == original
            try:
                await conn.start("192.168.7.6", 8446)
            except ContractError as exc:
                assert "receive-only" in str(exc)
            else:
                raise AssertionError("normal mapped pilot unexpectedly enabled listener")
            assert conn.listener is None and conn.network is None
            # A new runtime sees the same explicit marker; neither reload nor cold
            # activation starts transport or advertises unreviewed mappings.
            assert await hass.config_entries.async_reload(entry.entry_id)
            status = await runtime_for(entry).connections.status()
            assert status["mapped_protocol"] == 2 and not status["active"]
            assert await hass.config_entries.async_unload(entry.entry_id)
            # Exact restored backup has no pilot marker, configuration unchanged.
            from custom_components.ede.peer_mapped_store import MappedPeerStore

            restored = PeerStore(backup, identity=base.identity)
            assert MappedPeerStore.open_pilot(restored) is None
            await asyncio.to_thread(
                rollback_unactivated, base, expected_identity=base.identity, backup=backup
            )
            assert await hass.config_entries.async_setup(entry.entry_id)
            status = await runtime_for(entry).connections.status()
            assert status.get("mapped_protocol") is None and not status["active"]
            assert runtime_for(entry).document.to_dict() == original
            print(
                "VERIFIED normal synthetic migration, native marker load, reload; "
                "no listener or config mutation; raw-only rollback backup",
                flush=True,
            )
        finally:
            await hass.async_stop(force=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("package", type=Path)
    args = parser.parse_args()
    sys.addaudithook(loopback_only)
    asyncio.run(main(args.package.resolve()))
