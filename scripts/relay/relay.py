"""One Windows image worker, one authenticated reverse stream per inner TLS connection.

The relay has no image credentials or Docker permissions. A receipt is untrusted
until the separate Linux operator verifies the launcher's signature and identity.
"""
import argparse
import asyncio
import hashlib
import ipaddress
import os
from pathlib import Path
import ssl
import stat
import tempfile


def tls(directory):
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_3
    context.verify_mode = ssl.CERT_REQUIRED
    context.load_verify_locations(cafile=directory / "ca.crt")
    context.load_cert_chain(directory / "server.crt", directory / "server.key")
    context.num_tickets = 0
    return context


def publish(inbox, payload):
    """Deliver raw bytes once. No parsing, paths or commands from the connector."""
    if not 0 < len(payload) <= 8192:
        raise ValueError("Invalid receipt length")
    digest = hashlib.sha256(payload).hexdigest()
    dest = inbox / ("release-" + digest + ".json")
    try:
        fd = os.open(dest, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        if len(list(inbox.glob("release-*.json"))) >= 1024:
            raise ValueError("Receipt archive needs review")
        with tempfile.NamedTemporaryFile(dir=inbox) as tmp:
            tmp.write(payload)
            tmp.flush()
            os.fsync(tmp.fileno())
            os.link(tmp.name, dest)
    else:
        with os.fdopen(fd, "rb") as existing:
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_size != len(payload)
                    or existing.read(8193) != payload):
                raise ValueError("Unexpected inbox record")
    fd = os.open(inbox, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
    return digest.encode("ascii")


async def copy_stream(reader, writer):
    while True:
        data = await asyncio.wait_for(reader.read(65536), 1810)
        if not data:
            return
        writer.write(data)
        await asyncio.wait_for(writer.drain(), 60)


async def exchange(left, right):
    tasks = (asyncio.create_task(copy_stream(left[0], right[1])),
             asyncio.create_task(copy_stream(right[0], left[1])))
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


class Relay:
    def __init__(self, inbox):
        self.inbox = inbox
        self.idle = {}
        self.windows = 0
        self.local = 0

    async def connector(self, reader, writer):
        self.windows += 1
        try:
            cert = writer.get_extra_info("peercert") or {}
            names = [s for row in cert.get("subject", ()) for k, s in row if k == "commonName"]
            if names != ["connector.localai.test"] or self.windows > 24:
                return
            message = await asyncio.wait_for(reader.readexactly(6), 5)
            if message == b"LIMG1R":
                raw = await asyncio.wait_for(reader.readexactly(2), 5)
                size = int.from_bytes(raw, "big")
                if not 0 < size <= 8192:
                    return
                payload = await asyncio.wait_for(reader.readexactly(size), 5)
                writer.write(publish(self.inbox, payload))
                await asyncio.wait_for(writer.drain(), 5)
            elif message == b"LIMG1D":
                # One-use stream, never pool or retransmit image bytes.
                done = asyncio.Event()
                self.idle[writer] = (reader, done)
                try:
                    try:
                        await asyncio.wait_for(done.wait(), 30)
                    except asyncio.TimeoutError:
                        if writer not in self.idle:
                            await done.wait()
                finally:
                    self.idle.pop(writer, None)
        except (OSError, asyncio.TimeoutError, asyncio.IncompleteReadError, ValueError):
            pass
        finally:
            writer.close()
            self.windows -= 1

    async def traefik(self, reader, writer):
        self.local += 1
        try:
            if self.local > 16:
                return
            # Only accept a TLS handshake directed to the paired image gateway.
            head = await asyncio.wait_for(reader.readexactly(3), 5)
            if head[:2] != b"\x16\x03":
                return
            deadline = asyncio.get_running_loop().time() + 2.0
            while asyncio.get_running_loop().time() < deadline:
                while self.idle:
                    remote, (peer, done) = self.idle.popitem()
                    if peer.at_eof() or peer.exception() is not None or remote.is_closing():
                        done.set()
                        continue
                    try:
                        remote.write(b"A" + head)
                        await asyncio.wait_for(remote.drain(), 5)
                        await exchange((reader, writer), (peer, remote))
                        return
                    finally:
                        done.set()
                await asyncio.sleep(0.05)
        except (OSError, asyncio.TimeoutError, asyncio.IncompleteReadError):
            pass
        finally:
            writer.close()
            self.local -= 1


async def serve(args):
    if not any(args.bridge in ipaddress.ip_network(net)
               for net in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")):
        raise ValueError("Expected private Docker bridge")
    if args.bridge in ipaddress.ip_network("10.0.2.0/24") or not args.inbox.is_dir():
        raise ValueError("Check Docker bridge and dedicated inbox")
    relay = Relay(args.inbox)
    async with await asyncio.start_server(relay.connector, "10.0.2.15", 22431,
                                         ssl=tls(args.credentials), ssl_handshake_timeout=5,
                                         backlog=24) as inbound:
        async with await asyncio.start_server(relay.traefik, str(args.bridge), 22432,
                                             backlog=16) as private:
            await asyncio.gather(inbound.serve_forever(), private.serve_forever())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("--credentials", required=True, type=Path)
    parser.add_argument("--inbox", required=True, type=Path)
    parser.add_argument("--bridge", required=True, type=ipaddress.IPv4Address)
    asyncio.run(serve(parser.parse_args()))
