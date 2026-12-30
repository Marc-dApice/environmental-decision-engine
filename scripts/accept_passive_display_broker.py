"""Real loopback AMQTT broker and production HA MQTT component, synthetic topics only."""

import argparse
import asyncio
import json
import logging
import os
import socket
import subprocess
import sys
import tempfile
from datetime import UTC, datetime, timedelta
from ipaddress import IPv4Interface
from pathlib import Path
from threading import Event
from uuid import uuid4

import aiohttp
from accept_ha import bootstrap, loopback_only, wait_for
from accept_upgrade import extract_distribution, free_port, onboarding
from homeassistant.components import mqtt
from homeassistant.helpers import entity_registry as er
from paho.mqtt.client import CallbackAPIVersion, Client, MQTTv311

BROKER_RUNNER = Path(__file__).with_name("accept_passive_broker_service.py").resolve()
TOPIC = "synthetic/zone3"
DISCOVERY = "homeassistant/switch/synthetic_fixture/config"


async def main(archive, broker_dependencies):
    logging.basicConfig(level=logging.WARNING)
    logging.getLogger("homeassistant.components.mqtt").setLevel(logging.INFO)
    logging.getLogger("homeassistant.config_entries").setLevel(logging.WARNING)
    logging.getLogger("homeassistant.components.mqtt.config_flow").setLevel(logging.WARNING)
    broker_port = free_port()
    original_socket_connect = socket.create_connection

    def loopback_client(address, timeout=socket._GLOBAL_DEFAULT_TIMEOUT, source_address=None, **kw):
        # Paho's default outbound ephemeral bind is wildcard. Restrict that
        # exact synthetic broker connection to loopback BEFORE the audit guard.
        if address == ("127.0.0.1", broker_port) and source_address == ("", 0):
            source_address = ("127.0.0.1", 0)
        return original_socket_connect(address, timeout, source_address, **kw)

    socket.create_connection = loopback_client
    broker = None
    publisher = None
    birth_seen = Event()

    async def launch():
        nonlocal broker
        env = {**os.environ, "PYTHONPATH": str(broker_dependencies)}
        broker = subprocess.Popen(
            [sys.executable, str(BROKER_RUNNER), str(broker_port)],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        async with asyncio.timeout(15):
            while True:
                line = await asyncio.to_thread(broker.stdout.readline)
                if "BROKER READY" in line:
                    break
                if not line and broker.poll() is not None:
                    raise RuntimeError("broker failed")

    async def stop():
        nonlocal broker
        if broker:
            broker.terminate()
            await asyncio.to_thread(broker.wait, 10)
            broker = None

    async def connect():
        nonlocal publisher
        birth_seen.clear()
        publisher = Client(
            CallbackAPIVersion.VERSION2, client_id="synthetic-publisher", protocol=MQTTv311
        )

        def on_message(client, userdata, msg):
            if msg.topic == "homeassistant/status" and msg.payload == b"online":
                birth_seen.set()

        publisher.on_message = on_message
        await asyncio.to_thread(publisher.connect, "127.0.0.1", broker_port, 30)
        publisher.loop_start()
        async with asyncio.timeout(8):
            while not publisher.is_connected():
                await asyncio.sleep(0.1)
        publisher.subscribe("homeassistant/status")

    async def emit(topic, value, retain=False):
        info = publisher.publish(topic, value, qos=1, retain=retain)
        await asyncio.to_thread(info.wait_for_publish, 5)
        assert info.is_published()

    with tempfile.TemporaryDirectory(prefix="ede-native-mqtt-broker-") as tmp:
        config = Path(tmp)
        onboarding(config)
        (config / "configuration.yaml").write_text("{}", encoding="utf-8")
        extract_distribution(archive, config)
        sys.path.insert(0, str(config))
        await launch()
        hass = await bootstrap(config, free_port())
        try:
            # Actual isolated owner config flow.
            flow = await hass.config_entries.flow.async_init("mqtt", context={"source": "user"})
            assert flow["step_id"] == "broker", flow["step_id"]
            result = await hass.config_entries.flow.async_configure(
                flow["flow_id"],
                {
                    "broker": "127.0.0.1",
                    "port": broker_port,
                    "protocol": "3.1.1",
                    "other_settings": {
                        "set_client_cert": False,
                        "set_ca_cert": "off",
                        "transport": "tcp",
                    },
                },
            )
            assert result["type"] == "create_entry", result.get("errors")
            await wait_for(
                lambda: "mqtt" in hass.data and mqtt.is_connected(hass), "real MQTT connected"
            )
            await connect()
            await emit(
                DISCOVERY,
                json.dumps(
                    {
                        "name": "Synthetic zone",
                        "unique_id": "synthetic-zone-receipt",
                        "state_topic": TOPIC,
                        "command_topic": "synthetic/zone3/set",
                        "payload_on": "ON",
                        "payload_off": "OFF",
                    }
                ),
                retain=True,
            )
            await wait_for(
                lambda: er.async_get(hass).async_get_entity_id(
                    "switch", "mqtt", "synthetic-zone-receipt"
                )
                is not None,
                "native MQTT entity created",
            )
            entity_id = er.async_get(hass).async_get_entity_id(
                "switch", "mqtt", "synthetic-zone-receipt"
            )
            entry = er.async_get(hass).async_get(entity_id)
            assert entry and entry.platform == "mqtt"
            await emit(TOPIC, "ON", retain=True)
            await wait_for(lambda: hass.states.is_state(entity_id, "on"), "native retained state")
            from unittest.mock import patch

            from custom_components.ede import peer_lan
            from custom_components.ede.core.connections import (
                InputSpec,
                LocalReading,
                SharedReading,
            )
            from custom_components.ede.core.contracts import DataType, ExpectedUpdateBehavior
            from custom_components.ede.core.observation import (
                ObservationProvenance,
                ObservationStatus,
                QualityClassification,
            )
            from custom_components.ede.passive_mqtt_display import PassiveMQTTDisplay
            from custom_components.ede.peer_identity import server_certificate
            from custom_components.ede.peer_lan import LANListener, pull_peer
            from custom_components.ede.peer_store import PeerStore

            sender = PeerStore.create(config / "sender.sqlite3", identity=uuid4(), isolated=True)
            receiver = PeerStore.create(
                config / "receiver.sqlite3", identity=uuid4(), isolated=True
            )
            spec = InputSpec(
                "ede_input.synthetic_zone",
                "Synthetic zone",
                DataType.TEXT,
                None,
                (),
                ExpectedUpdateBehavior.ON_DEMAND,
                None,
                120,
            )

            def source():
                return LocalReading(
                    sender.identity,
                    SharedReading(
                        spec,
                        datetime.now(UTC) - timedelta(seconds=300),
                        ObservationStatus.UNAVAILABLE,
                        None,
                        QualityClassification.STALE,
                        ObservationProvenance.SYNTHETIC,
                        "ha_state_report",
                        0.0,
                    ),
                )

            adapter = PassiveMQTTDisplay(hass)
            binding = {
                "input_id": spec.input_id,
                "registry_id": entry.id,
                "spec_revision": spec.revision,
                "topic": TOPIC,
                "kind": "zone",
            }
            await adapter.start([binding], (source(),), {spec.input_id: entry.id})
            await asyncio.sleep(1)
            assert not adapter.snapshot(), "retained replay became fresh"
            original = hass.states.get(entity_id).last_reported
            await emit(TOPIC, "ON", retain=False)
            await wait_for(lambda: bool(adapter.snapshot()), "new non-retained report received")
            first = adapter.snapshot()[0]
            assert first.value == "ON" and first.connected
            await asyncio.sleep(0.1)
            await emit(TOPIC, "ON")
            await wait_for(
                lambda: adapter.snapshot()[0].mqtt_received_at > first.mqtt_received_at,
                "same-value real MQTT receipt advanced",
            )
            assert hass.states.get(entity_id).last_reported == original, (
                "native state report unexpectedly changed"
            )
            assert not adapter.snapshot()[0].present(datetime.now(UTC))["decision_eligible"]
            context, pem, pin = server_certificate(config, "127.0.0.1")
            peer_port = free_port()
            net = IPv4Interface("127.0.0.1/8")
            with patch.object(peer_lan, "check_peer_address", lambda n, a: a):
                listener = LANListener(
                    sender,
                    net,
                    lambda: (source(),),
                    display_readings=lambda p: adapter.snapshot() if p == receiver.identity else (),
                )
                await listener.start(peer_port, context)
                try:
                    token = sender.pair_export(
                        receiver.identity, "127.0.0.1", frozenset({spec.input_id})
                    )
                    receiver.pair_import(
                        sender.identity, f"https://127.0.0.1:{peer_port}", token, pem, pin
                    )
                    async with aiohttp.ClientSession() as session:

                        async def pull():
                            listener.last_seen.clear()
                            return await pull_peer(
                                session, receiver, sender.identity, net, display=True
                            )

                        rows = await pull()
                        assert rows[0].value == "ON"
                        receiver.accept(
                            sender.identity,
                            spec.input_id,
                            spec.revision,
                            maximum_age_seconds=120,
                            now=datetime.now(UTC),
                        )
                        assert (
                            receiver.accepted_reading(
                                sender.identity, spec.input_id, now=datetime.now(UTC)
                            )
                            is None
                        )
                        assert (
                            rows[0].present(datetime.now(UTC) + timedelta(seconds=121))["status"]
                            == "last_known"
                        )
                        assert await asyncio.to_thread(birth_seen.wait, 20), (
                            "HA birth readiness not confirmed"
                        )
                        await asyncio.to_thread(publisher.disconnect)
                        publisher.loop_stop()
                        publisher = None
                        await stop()
                        await wait_for(
                            lambda: not mqtt.is_connected(hass), "broker disconnect detected"
                        )
                        await wait_for(
                            lambda: not adapter.snapshot()[0].connected,
                            "receipt invalidated on real broker disconnect",
                        )
                        assert (await pull())[0].present(datetime.now(UTC))[
                            "status"
                        ] == "last_known"
                        await launch()
                        await wait_for(lambda: mqtt.is_connected(hass), "broker reconnect detected")
                        await connect()
                        assert await asyncio.to_thread(birth_seen.wait, 20), (
                            "HA birth readiness not confirmed after reconnect"
                        )
                        await emit(TOPIC, "OFF", retain=False)
                        await wait_for(
                            lambda: adapter.snapshot()[0].connected
                            and adapter.snapshot()[0].value == "OFF",
                            "fresh post reconnect receipt",
                        )
                        assert (await pull())[0].value == "OFF"
                        assert await asyncio.to_thread(birth_seen.wait, 20), (
                            "HA birth readiness not confirmed after reconnect"
                        )
                        sender.revoke(receiver.identity, exporting=True, receiving=False)
                        try:
                            await pull()
                        except Exception as exc:
                            from custom_components.ede.peer_transport import PeerTransportError

                            assert isinstance(exc, PeerTransportError)
                        else:
                            raise AssertionError("revoked receiver still received data")
                finally:
                    await listener.close()
            adapter.stop()
            assert not adapter.snapshot()
            print(
                "PASS actual HA MQTT + real isolated aMQTT broker, retained replay, "
                "unchanged reports, TLS display-only, stale, broker disconnect/reconnect, "
                "revoke, cleanup",
                flush=True,
            )
        finally:
            if publisher:
                publisher.disconnect()
                publisher.loop_stop()
            await hass.async_stop()
            await stop()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("archive", type=Path)
    parser.add_argument("--broker-dependencies", type=Path, required=True)
    args = parser.parse_args()

    def guarded(event, args):
        try:
            loopback_only(event, args)
        except OSError:
            print(
                "ISOLATION DENIED",
                event,
                args[1] if event.startswith("socket.") and len(args) > 1 else "",
                flush=True,
            )
            raise

    sys.addaudithook(guarded)
    asyncio.run(
        main(args.archive.resolve(), args.broker_dependencies.resolve()),
        loop_factory=asyncio.SelectorEventLoop,
    )
