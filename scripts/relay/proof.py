"""Isolated W04 trial. Synthetic HTTPS upload and WebSocket only, no model or personal data."""

import argparse
import asyncio
import hashlib
from pathlib import Path
import re
import ssl


KEY = "dGhlIHNhbXBsZSBub25jZQ=="
PAYLOAD = bytes(range(256)) * 8192
ANSWER = b"HTTP/1.1 200 OK\r\nContent-Length: 64\r\n\r\n" + hashlib.sha256(PAYLOAD).hexdigest().encode()
REQUEST = (
    b"GET /ws HTTP/1.1\r\nHost: fake-gateway.localai.test\r\nConnection: Upgrade\r\n"
    b"Upgrade: websocket\r\nSec-WebSocket-Version: 13\r\nSec-WebSocket-Key: " + KEY.encode() + b"\r\n\r\n"
)
RESPONSE = (
    b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
    b"Sec-WebSocket-Accept: s3pPLMBiTxaQ9kYGzzhZRbK+xOo=\r\n\r\n"
)
UPLOAD = b"POST /upload HTTP/1.1\r\nHost: fake-gateway.localai.test\r\nContent-Length: 2097152\r\n\r\n"


def credentials(folder, server, anonymous=False):
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER if server else ssl.PROTOCOL_TLS_CLIENT)
    context.minimum_version = ssl.TLSVersion.TLSv1_3
    context.verify_mode = ssl.CERT_REQUIRED
    context.load_verify_locations(cafile=folder / "ca.crt")
    if not anonymous:
        prefix = "server" if server else "client"
        context.load_cert_chain(folder / (prefix + ".crt"), folder / (prefix + ".key"))
    return context


async def gateway(folder):
    started = asyncio.Event()
    finished = asyncio.Event()

    async def proof(reader, writer):
        try:
            request = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 5)
            if request == REQUEST:
                writer.write(RESPONSE)
                await writer.drain()
                started.set()
                await asyncio.wait_for(finished.wait(), 20)
                writer.write(b"\x81\x04done\x88\x00")
            elif request == UPLOAD and started.is_set():
                data = await asyncio.wait_for(reader.readexactly(len(PAYLOAD)), 15)
                assert data == PAYLOAD
                writer.write(ANSWER)
                finished.set()
            await writer.drain()
        finally:
            writer.close()

    async with await asyncio.start_server(proof, "127.0.0.1", 22433, ssl=credentials(folder, True)):
        print("Running only the synthetic W04 gateway", flush=True)
        await asyncio.wait_for(finished.wait(), 90)
        await asyncio.sleep(2)


async def guest(folder, bridge, digest):
    async def connect(anonymous=False):
        return await asyncio.open_connection(
            bridge,
            22432,
            ssl=credentials(folder, False, anonymous),
            server_hostname="fake-gateway.localai.test",
        )

    try:
        unauth, writer = await connect(True)
        writer.write(REQUEST)
        await writer.drain()
        assert await unauth.read(1) == b""
        writer.close()
    except (ssl.SSLError, ConnectionError):
        pass
    ws, wsout = await connect()
    wsout.write(REQUEST)
    await wsout.drain()
    assert await ws.readexactly(len(RESPONSE)) == RESPONSE
    upload, post = await connect()
    post.write(UPLOAD + PAYLOAD)
    await post.drain()
    assert await upload.readexactly(len(ANSWER)) == ANSWER
    assert await ws.readexactly(8) == b"\x81\x04done\x88\x00"
    post.close()
    wsout.close()
    if digest:
        assert re.fullmatch("[0-9a-f]{64}", digest)
        receipt = folder.parent / "inbox" / ("release-" + digest + ".json")
        assert hashlib.sha256(receipt.read_bytes()).hexdigest() == digest
        print("Synthetic release bytes delivered once")
    print(
        "W04 passed: anonymous TLS denied, WebSocket open during 2 MiB POST, digest and final frame verified"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("--credentials", type=Path, required=True)
    parser.add_argument("--synthetic-windows", action="store_true")
    parser.add_argument("--proof-digest")
    args = parser.parse_args()
    if not __debug__:
        raise ValueError("Keep assertions enabled")
    if args.synthetic_windows:
        asyncio.run(gateway(args.credentials))
    else:
        asyncio.run(asyncio.wait_for(guest(args.credentials, "172.17.0.1", args.proof_digest), 35))
