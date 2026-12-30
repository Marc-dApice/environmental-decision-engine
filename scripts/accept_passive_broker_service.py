"""Isolated broker subprocess, actual amqtt package. No production network."""

import asyncio
import sys

from amqtt.broker import Broker


def loopback_only(event, args):
    if event in {"socket.connect", "socket.sendto", "socket.bind"}:
        address = args[1]
        if isinstance(address, tuple) and address[0] not in {"127.0.0.1", "::1", "localhost"}:
            raise OSError("loopback only")
    elif event == "socket.getaddrinfo" and args[0] not in {"127.0.0.1", "::1", "localhost", None}:
        raise OSError("loopback only")


sys.addaudithook(loopback_only)


async def main():
    port = int(sys.argv[1])
    broker = Broker(
        {
            "listeners": {"default": {"type": "tcp", "bind": f"127.0.0.1:{port}"}},
            "plugins": {
                "amqtt.plugins.authentication.AnonymousAuthPlugin": {"allow_anonymous": True}
            },
        }
    )
    await broker.start()
    print("BROKER READY", flush=True)
    try:
        await asyncio.Event().wait()
    finally:
        await broker.shutdown()


asyncio.run(main())
