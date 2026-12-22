"""LAN byte-stream listener using the same pinned TLS protocol as RFCOMM."""
from __future__ import annotations

import asyncio
import logging
import socket
from contextlib import suppress

from ..protocol import ProtocolViolation
from .bluetooth import IncomingConnectionHandler, IncomingRfcommConnection
from .bluetooth_session import BluetoothAuthenticationError
from .secure_channel import SecureChannelError

logger = logging.getLogger(__name__)


class WifiService:
    def __init__(self, host: str, port: int, on_connection: IncomingConnectionHandler):
        self.host = host
        self.port = port
        self.on_connection = on_connection
        self.listener: socket.socket | None = None
        self.accept_task: asyncio.Task | None = None
        self.clients: set[asyncio.Task] = set()

    async def start(self) -> None:
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            listener.bind((self.host, self.port))
            listener.listen(8)
            listener.setblocking(False)
        except BaseException:
            listener.close()
            raise
        self.listener = listener
        self.port = listener.getsockname()[1]
        self.accept_task = asyncio.create_task(self._accept())

    async def _accept(self) -> None:
        loop = asyncio.get_running_loop()
        while self.listener is not None:
            client, address = await loop.sock_accept(self.listener)
            if len(self.clients) >= 8:
                client.close()
                continue
            client.setblocking(False)
            client.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            task = asyncio.create_task(self._serve(client, address[0]))
            self.clients.add(task)
            task.add_done_callback(self.clients.discard)

    async def _serve(self, client: socket.socket, address: str) -> None:
        try:
            await self.on_connection(IncomingRfcommConnection(
                device_path=f"tcp/{address}", socket=client,
                properties={
                    "transport": "wifi", "remote_address": address,
                    "local_address": client.getsockname()[0], "interface": "TCP",
                },
            ))
        except (SecureChannelError, BluetoothAuthenticationError, ProtocolViolation, OSError, EOFError) as exc:
            # Network changes and aborted handshakes should only end that connection.
            logger.debug("Wi-Fi peer disconnected (%s)", type(exc).__name__)
        finally:
            client.close()

    async def stop(self) -> None:
        if self.accept_task:
            self.accept_task.cancel()
            with suppress(asyncio.CancelledError):
                await self.accept_task
            self.accept_task = None
        if self.listener:
            self.listener.close()
            self.listener = None
        tasks = list(self.clients)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self.clients.clear()
