"""Restricted Windows connector for the single LocalAI image gateway.

No network-supplied hostnames, destinations, commands or file paths.
Only the private loopback gateway accepts the inner authenticated TLS stream.
"""
import argparse
import asyncio
import hashlib
import os
from pathlib import Path
import ssl
import stat
import tempfile


def tls(directory):
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.minimum_version = ssl.TLSVersion.TLSv1_3
    context.load_verify_locations(cafile=directory / "ca.crt")
    context.load_cert_chain(directory / "client.crt", directory / "client.key")
    return context


async def connect(context):
    return await asyncio.wait_for(asyncio.open_connection(
        "127.0.0.1", 22431, ssl=context, ssl_handshake_timeout=5,
        server_hostname="relay.localai.test"), 8)


async def copy_stream(reader, writer):
    while True:
        data = await asyncio.wait_for(reader.read(65536), 1810)
        if not data:
            return
        writer.write(data)
        await asyncio.wait_for(writer.drain(), 60)


async def stream(context):
    reader, writer = await connect(context)
    try:
        writer.write(b"LIMG1D")
        await asyncio.wait_for(writer.drain(), 5)
        hello = await asyncio.wait_for(reader.readexactly(4), 40)
        if hello[:3] != b"A\x16\x03":
            return
        gateway, local = await asyncio.wait_for(asyncio.open_connection("127.0.0.1", 22433), 4)
        try:
            local.write(hello[1:])
            await asyncio.wait_for(local.drain(), 5)
            tasks = (asyncio.create_task(copy_stream(reader, local)),
                     asyncio.create_task(copy_stream(gateway, writer)))
            try:
                await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            finally:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
        finally:
            local.close()
    finally:
        writer.close()


async def slot(context, index):
    await asyncio.sleep(index * 0.15)
    while True:
        try:
            await stream(context)
        except asyncio.IncompleteReadError:
            # The relay periodically expires unused streams.
            await asyncio.sleep(0.1)
        except (OSError, asyncio.TimeoutError):
            await asyncio.sleep(2)


def private_file(path, limit):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not 0 < info.st_size <= limit
            or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise OSError("Unexpected delivery file")
    with path.open("rb") as stream:
        if not os.path.samestat(info, os.fstat(stream.fileno())):
            raise OSError("Delivery file changed")
        data = stream.read(limit + 1)
        if len(data) != info.st_size:
            raise OSError("Delivery file size changed")
        return data


async def publish(context, root):
    data = private_file(root / "outbox" / "release.json", 8192)
    if data is None:
        return
    digest = hashlib.sha256(data).hexdigest()
    dest = root / "acks" / ("release-" + digest + ".ack")
    previous = private_file(dest, 64)
    if previous is not None:
        if previous != digest.encode("ascii"):
            raise OSError("Delivery acknowledgement mismatch")
        return
    reader, writer = await connect(context)
    try:
        writer.write(b"LIMG1R" + len(data).to_bytes(2, "big") + data)
        await asyncio.wait_for(writer.drain(), 5)
        if await asyncio.wait_for(reader.readexactly(64), 10) != digest.encode("ascii"):
            return
        with tempfile.NamedTemporaryFile(delete=False, dir=dest.parent) as temp:
            temp.write(digest.encode("ascii"))
            temp.flush()
            os.fsync(temp.fileno())
        os.replace(temp.name, dest)
    finally:
        writer.close()


async def deliver(context, root):
    while True:
        try:
            await publish(context, root)
        except (OSError, asyncio.TimeoutError, asyncio.IncompleteReadError):
            pass
        await asyncio.sleep(2)


async def run(root):
    if os.name == "nt":
        verify_restriction(root)
    context = tls(root / "connector")
    (root / "acks" / ("ready-" + str(os.getpid()))).write_text("restricted\n", encoding="ascii")
    await asyncio.gather(deliver(context, root), *(slot(context, i) for i in range(8)))


def verify_restriction(root):
    import ctypes as c
    api = c.windll.advapi32
    token = c.c_void_p()
    if not api.OpenProcessToken(c.c_void_p(-1), 8, c.byref(token)) or not api.IsTokenRestricted(token):
        raise SystemExit(21)
    for key in ("launcher/signing.key", "gateway/server.key"):
        try:
            with (root / key).open("rb"):
                raise SystemExit(22)
        except (FileNotFoundError, PermissionError):
            pass
    kernel = c.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.restype = c.c_void_p
    for name in ("docker_engine", "dockerDesktopLinuxEngine", "dockerDesktopWindowsEngine"):
        pipe = kernel.CreateFileW("\\\\.\\pipe\\" + name, 0xC0000000, 0, None, 3, 0, None)
        if pipe != c.c_void_p(-1).value:
            kernel.CloseHandle(c.c_void_p(pipe))
            raise SystemExit(23)
        if c.get_last_error() not in (2, 5):  # not running or denied
            raise SystemExit(24)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("--root", required=True, type=Path)
    options = parser.parse_args()
    if not options.root.is_absolute():
        parser.error("The paired installation root must be absolute")
    asyncio.run(run(options.root))
