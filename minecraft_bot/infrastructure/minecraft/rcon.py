from __future__ import annotations

import socket
import struct
import threading


class RconClient:
    def __init__(self, host: str, port: int, password: str, timeout: float = 4) -> None:
        self.host = host
        self.port = port
        self.password = password
        self.timeout = timeout
        self._lock = threading.Lock()

    def command(self, command: str) -> str:
        with (
            self._lock,
            socket.create_connection((self.host, self.port), timeout=self.timeout) as connection,
        ):
            connection.settimeout(self.timeout)
            self._send(connection, 1, 3, self.password)
            auth_id, _kind, _body = self._receive(connection)
            if auth_id == -1:
                raise ConnectionError("Minecraft RCON authentication failed")
            self._send(connection, 2, 2, command)
            response_id, _response_type, body = self._receive(connection)
            if response_id != 2:
                raise ConnectionError("Minecraft RCON returned an unexpected response")
            return body

    @staticmethod
    def _send(connection: socket.socket, packet_id: int, packet_type: int, body: str) -> None:
        payload = struct.pack("<ii", packet_id, packet_type) + body.encode() + b"\x00\x00"
        connection.sendall(struct.pack("<i", len(payload)) + payload)

    @staticmethod
    def _receive(connection: socket.socket) -> tuple[int, int, str]:
        header = _read_exact(connection, 4)
        length = struct.unpack("<i", header)[0]
        if not 10 <= length <= 4110:
            raise ConnectionError("Invalid Minecraft RCON packet length")
        payload = _read_exact(connection, length)
        packet_id, packet_type = struct.unpack("<ii", payload[:8])
        return packet_id, packet_type, payload[8:-2].decode(errors="replace")


def _read_exact(connection: socket.socket, size: int) -> bytes:
    chunks = bytearray()
    while len(chunks) < size:
        chunk = connection.recv(size - len(chunks))
        if not chunk:
            raise ConnectionError("Minecraft RCON connection closed unexpectedly")
        chunks.extend(chunk)
    return bytes(chunks)
