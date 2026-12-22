"""A loopback MQTT 3.1.1 peer. Capture CONNECT and PUBLISH, optionally withhold PUBACK."""
import json
import socket
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager


def packet(stream):
    flags = stream.read(1)[0]
    length = 0
    for shift in range(0,28,7):
        digit = stream.read(1)[0]
        length += (digit & 127) << shift
        if digit < 128:
            body = stream.read(length)
            assert len(body) == length
            return flags, body
    raise AssertionError("Invalid packet length")


def receive(server, ack):
    sock, _ = server.accept()
    with sock, sock.makefile("rb") as stream:
        sock.settimeout(8)
        flags, payload = packet(stream)
        assert flags == 16 and payload[:7] == bytes([0,4])+b"MQTT"+bytes([4])
        assert not payload[7] & 0xc0  # no credentials
        sock.sendall(bytes([32,2,0,0]))
        flags, payload = packet(stream)
        assert flags == 0x32  # QoS 1, no retain
        end = 2 + int.from_bytes(payload[:2], "big")
        if ack:
            sock.sendall(bytes([64,2])+payload[end:end+2])
        return payload[2:end].decode(), json.loads(payload[end+2:])


@contextmanager
def broker(ack=True):
    with socket.socket() as server, ThreadPoolExecutor(max_workers=1) as pool:
        server.bind(("127.0.0.1",0))
        server.settimeout(15)
        server.listen()
        yield server.getsockname()[1], pool.submit(receive,server,ack)
