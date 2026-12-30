"""Isolated native owner coordinator with actual config readback and durable store."""

import asyncio
from ipaddress import IPv4Interface
from pathlib import Path
from types import SimpleNamespace
from typing import cast
from unittest.mock import Mock

import pytest
from homeassistant.core import HomeAssistant

from custom_components.ede.core.assurance import Assurance
from custom_components.ede.core.configuration import EDEConfiguration, load_configuration
from custom_components.ede.core.errors import ContractError
from custom_components.ede.core.mapped_exchange import LocalMappedOffer, MappedSnapshot
from custom_components.ede.peer_mapped_native import NativeMappedCoordinator
from custom_components.ede.peer_mapped_store import MappedPeerStore
from custom_components.ede.peer_store import PeerStore
from custom_components.ede.runtime import EDEEntry, Runtime
from tests.test_peer_mapped_store import LOGICAL, A, B, offer, receive, t
from tests.test_peer_transport import make_certificate
from tests.unit.test_mapped_exchange import empty


@pytest.fixture
def paired(tmp_path: Path) -> tuple[PeerStore, MappedPeerStore, str, str]:
    _, _, cert, pin = make_certificate(tmp_path, "publisher")
    publisher = PeerStore.create(tmp_path / "publisher.db", identity=A, isolated=True)
    receiver = PeerStore.create(tmp_path / "receiver.db", identity=B, isolated=True)
    token = publisher.pair_export(B, "127.0.0.1", frozenset())
    receiver.pair_import(A, "https://127.0.0.1:4431", token, cert, pin)
    return receiver, MappedPeerStore.provision(receiver), cert, pin


def test_preview_is_readonly_and_activation_checks_exact_runtime_config(
    paired: tuple[PeerStore, MappedPeerStore, str, str],
) -> None:
    _, store, _, pin = paired
    store.enable(A)
    sample = offer()
    receive(store, pin, 1, 0, sample)
    active = empty()
    activated: list[str] = []

    async def activate(candidate: EDEConfiguration) -> None:
        nonlocal active
        assert not coordinator.bound_reports(active, t(0))
        active = candidate
        # Config-first: even though the new config is now visible, pending never publishes.
        assert not coordinator.bound_reports(active, t(0))
        activated.append(candidate.revision)

    coordinator = NativeMappedCoordinator(
        store,
        current=lambda: active,
        activate=activate,
        candidates=lambda _: (),
        clock=lambda: t(0),
    )

    async def run() -> None:
        nonlocal active
        preview = await coordinator.preview_import(
            A, LOGICAL, sample.spec.revision, destination="mapped", maximum_age=120
        )
        status = store.status(active=active, now=t(0))
        assert (
            cast(list[dict[str, object]], status[0]["mapped_incoming"])[0]["approval"]
            == "unreviewed"
        )
        assert not activated
        active = load_configuration({"schema_version": 1, "revision": "unrelated"})
        with pytest.raises(ContractError, match="Review the current"):
            await coordinator.commit_import(
                A,
                LOGICAL,
                sample.spec.revision,
                confirmation=str(preview["confirmation"]),
                destination="mapped",
                maximum_age=120,
            )
        assert not activated
        preview = await coordinator.preview_import(
            A, LOGICAL, sample.spec.revision, destination="mapped", maximum_age=120
        )
        receipt = await coordinator.commit_import(
            A,
            LOGICAL,
            sample.spec.revision,
            confirmation=str(preview["confirmation"]),
            destination="mapped",
            maximum_age=120,
        )
        assert len(activated) == 1
        assert receipt["revision"] == active.revision == preview["revision"]
        reports = coordinator.bound_reports(active, t(1))
        assert len(reports) == 1
        assert next(iter(reports.values())).observed_at == t(0)
        # Bound readback fails closed permanently if the reviewed registration is removed.
        previous = active
        active = empty()
        assert not coordinator.bound_reports(active, t(1))
        active = previous
        assert not coordinator.bound_reports(active, t(1))

    asyncio.run(run())


@pytest.mark.parametrize("race", ["wrong_readback", "rotation", "failed_activation"])
def test_commit_failure_withholds_pending_approval(
    paired: tuple[PeerStore, MappedPeerStore, str, str], race: str
) -> None:
    base, store, cert, pin = paired
    store.enable(A)
    sample = offer()
    receive(store, pin, 1, 0, sample)
    active = empty()

    async def activate(candidate: EDEConfiguration) -> None:
        nonlocal active
        if race == "wrong_readback":
            return  # destination falsely acknowledged; no actual config update
        active = candidate
        if race == "failed_activation":
            raise ValueError("synthetic reload failure")
        token = base.pull_configuration(A)[1]
        base.pair_import(A, "https://127.0.0.1:4431", token, cert, pin)
        store.enable(A)

    coordinator = NativeMappedCoordinator(
        store,
        current=lambda: active,
        activate=activate,
        candidates=lambda _: (),
        clock=lambda: t(0),
    )

    async def run() -> None:
        preview = await coordinator.preview_import(
            A, LOGICAL, sample.spec.revision, destination="input", maximum_age=120
        )
        with pytest.raises((ContractError, ValueError, PermissionError)):
            await coordinator.commit_import(
                A,
                LOGICAL,
                sample.spec.revision,
                destination="input",
                maximum_age=120,
                confirmation=str(preview["confirmation"]),
            )
        assert not coordinator.bound_reports(active, t(1))
        assert store.report(A, LOGICAL, now=t(1)) is None

    asyncio.run(run())


def test_native_share_review_is_per_peer_and_per_exact_spec(tmp_path: Path) -> None:
    base = PeerStore.create(tmp_path / "sender.db", identity=A, isolated=True)
    store = MappedPeerStore.provision(base)
    token = base.pair_export(B, "127.0.0.1", frozenset())
    sample = offer()

    async def unused(_: EDEConfiguration) -> None:
        raise AssertionError("export must not activate config")

    def candidates(_: object) -> tuple[LocalMappedOffer, ...]:
        return (LocalMappedOffer(A, sample),)

    coordinator = NativeMappedCoordinator(
        store, current=empty, activate=unused, candidates=candidates, clock=lambda: t(0)
    )

    async def run() -> None:
        nonlocal sample, token
        preview = await coordinator.preview_share(B, (LOGICAL,))
        with pytest.raises(PermissionError):
            store.export_snapshot(
                B, "127.0.0.1", token, lambda: candidates(None), now=t(0), require_reviewed=True
            )
        sample = offer(revision="b" * 64)
        with pytest.raises(PermissionError, match="preview changed"):
            await coordinator.commit_share(B, (LOGICAL,), confirmation=str(preview["confirmation"]))
        preview = await coordinator.preview_share(B, (LOGICAL,))
        # A newly rotated exporter token invalidates the earlier owner review.
        token = base.pair_export(B, "127.0.0.1", frozenset())
        with pytest.raises(PermissionError, match="preview changed"):
            await coordinator.commit_share(B, (LOGICAL,), confirmation=str(preview["confirmation"]))
        preview = await coordinator.preview_share(B, (LOGICAL,))
        await coordinator.commit_share(B, (LOGICAL,), confirmation=str(preview["confirmation"]))
        body = store.export_snapshot(
            B, "127.0.0.1", token, lambda: candidates(None), now=t(0), require_reviewed=True
        )
        assert MappedSnapshot.decode(body, sender=A, receiver=B, now=t(0)).offers
        # New semantic/binding specification is withheld even after prior export consent.
        sample = offer(revision="c" * 64)
        body = store.export_snapshot(
            B, "127.0.0.1", token, lambda: candidates(None), now=t(0), require_reviewed=True
        )
        assert not MappedSnapshot.decode(body, sender=A, receiver=B, now=t(0)).offers

    asyncio.run(run())


def test_isolated_command_to_runtime_ingestion_and_withhold(
    paired: tuple[PeerStore, MappedPeerStore, str, str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    base, store, _, pin = paired
    active = empty()
    sample = offer()

    async def activate(candidate: EDEConfiguration) -> None:
        nonlocal active
        active = candidate

    coordinator = NativeMappedCoordinator(
        store,
        current=lambda: active,
        activate=activate,
        candidates=lambda _: (),
        clock=lambda: t(0),
    )
    hass = cast(
        HomeAssistant,
        SimpleNamespace(
            config=SimpleNamespace(
                path=lambda *_: str(tmp_path / "isolated.sqlite3"), time_zone="UTC"
            ),
            states=SimpleNamespace(get=Mock(side_effect=AssertionError("virtual HA state lookup"))),
        ),
    )
    entry = cast(EDEEntry, SimpleNamespace(entry_id="synthetic"))
    monkeypatch.setattr("custom_components.ede.runtime.er.async_get", lambda _: SimpleNamespace())
    monkeypatch.setattr("custom_components.ede.runtime.describe_configuration", lambda *_: ())

    async def run() -> None:
        await coordinator.command("mapped_enable_receive", {"peer_id": str(A)})
        receive(store, pin, 1, 0, sample)
        data = {
            "peer_id": str(A),
            "logical_id": LOGICAL,
            "revision": sample.spec.revision,
            "destination": "mapped",
            "maximum_age": 120,
        }
        with pytest.raises(ContractError):
            await coordinator.command("mapped_preview_import", {**data, "maximum_age": True})
        with pytest.raises(ContractError):
            await coordinator.command("mapped_commit_import", data)
        preview = cast(dict[str, object], await coordinator.command("mapped_preview_import", data))
        assert preview["destination"] == "mapped"
        receipt = cast(
            dict[str, object],
            await coordinator.command(
                "mapped_commit_import", {**data, "confirmation": preview["confirmation"]}
            ),
        )
        logical = str(receipt["mapped_id"])
        runtime = Runtime(hass, entry, active)
        monkeypatch.setattr(runtime, "_wake", Mock())
        runtime.connections.store = base
        runtime.connections.network = IPv4Interface("127.0.0.1/8")
        # Normal connection configuration advertises no v2 and refuses the mapped operations.
        assert not runtime.connections.bound_mapped_reports(active, t(0))
        with pytest.raises(ContractError, match="not enabled"):
            await runtime.connections.command(
                "mapped_reject_import", {"peer_id": str(A), "logical_id": LOGICAL}
            )
        runtime.connections.network = None
        runtime.connections.install_isolated_mapped(coordinator)
        runtime.connections.network = IPv4Interface("127.0.0.1/8")
        runtime.connections._mapped_link_current = True
        runtime._clock = t(0)
        runtime._next_cleanup = t(1000)
        with Assurance.open(active, tmp_path / "runtime.db", t(0)) as monitor:
            runtime._monitor = monitor
            runtime._take_snapshot((), t(1), False)
            assert monitor.result(logical).value == 20
            assert monitor.result(logical).observed_at == t(0)
            # Explicit connection-control rejection withdraws evidence, never deletes mapped config.
            await runtime.connections.command(
                "mapped_reject_import", {"peer_id": str(A), "logical_id": LOGICAL}
            )
            runtime._take_snapshot((), t(2), False)
            assert not monitor.result(logical).available
            assert runtime.document.to_dict() == active.to_dict()
        runtime._executor.shutdown(wait=True)

    asyncio.run(run())
