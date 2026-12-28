"""Compatibility boundary for the existing, single-NAT VirtualBox installations."""
from ipaddress import IPv4Address, IPv4Interface, IPv4Network
import json
import re
from urllib.parse import urlsplit

import assets
import compute
from pathlib import Path

from core import BASE, require, run

NAT = "10.0.2.15"
GATEWAY = "10.0.2.2"
PRODUCT = Path("/sys/class/dmi/id/product_name")


def add_option(parser):
    parser.add_argument("--virtualbox", dest="binding", action="store_const", const=NAT,
                        help="Legacy recovery only. Require the verified VirtualBox NAT network.")


def check_host(cfg):
    require(cfg["ip"] == NAT, "Unsafe bind address")
    require(PRODUCT.is_file() and PRODUCT.read_text().strip() == "VirtualBox",
            "NAT mode requires a VirtualBox guest")
    defaults = json.loads(run("ip", "-j", "-4", "route", "show", "default"))
    require(len(defaults) == 1 and defaults[0].get("gateway") == GATEWAY,
            "Unexpected VirtualBox NAT network")
    links = json.loads(run("ip", "-j", "address", "show"))
    physical = [link for link in links if link["ifname"].startswith(("en", "eth", "wl"))]
    interfaces = [link["ifname"] for link in physical]
    nat = [link for link in physical if link["ifname"] == defaults[0].get("dev")]
    require(len(nat) == 1 and not nat[0].get("master") and "UP" in nat[0]["flags"]
            and [a["local"] for a in nat[0]["addr_info"] if a["family"] == "inet"] == [NAT]
            and any(a.get("local") == NAT and a.get("prefixlen") == 24 for a in nat[0]["addr_info"]),
            "Unexpected VirtualBox NAT adapter")
    if len(physical) != 1 or any(s["location"] == "remote" for s in cfg.get("compute", {}).values()):
        import remote
        check_network(remote.profile(BASE / cfg["mode"], cfg)["llama-cpp"], interfaces)


NAMES = {"llama-cpp": "text", "comfyui": "image"}
PRIVATE = tuple(map(IPv4Network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))


def endpoint(data, role):
    return urlsplit(data[NAMES[role] + "_inference_url"])


def validate(data):
    require(
        isinstance(data, dict)
        and set(data) == {"interface", "guest", "host", "device", "text_inference_url", "image_inference_url"}
        and all(isinstance(s, str) for s in data.values()),
        "Invalid private endpoint settings",
    )
    require(
        re.fullmatch(r"(?:en|eth)[a-zA-Z0-9]{1,12}", data["interface"])
        and compute.UUID.fullmatch(data["device"]),
        "Check the adapter and GPU UUID",
    )
    guest, host = IPv4Interface(data["guest"]), IPv4Address(data["host"])
    require(
        24 <= guest.network.prefixlen <= 30
        and any(guest.network.subnet_of(net) for net in PRIVATE)
        and not guest.network.overlaps(IPv4Network("10.0.2.0/24"))
        and host in guest.network
        and guest.ip != host
        and all(
            ip not in (guest.network.network_address, guest.network.broadcast_address)
            for ip in (guest.ip, host)
        ),
        "Use two addresses on a dedicated RFC1918 subnet",
    )
    peers = []
    for role in NAMES:
        url = endpoint(data, role)
        name = url.hostname
        require(
            name
            and re.fullmatch(r"[a-z0-9][a-z0-9.-]{1,249}[a-z0-9]", name)
            and "." in name
            and ".." not in name
            and not name.endswith(".localhost")
            and url.port
            and 1024 <= url.port <= 65535
            and data[NAMES[role] + "_inference_url"] == f"https://{name}:{url.port}",
            "Use an HTTPS hostname and explicit gateway port without path or credentials",
        )
        peers.append((name, url.port))
    require(all(len(set(a)) == 2 for a in zip(*peers)), "Use distinct worker names and ports")
    return data


def check_network(data, physical=None):
    nic = data["interface"]
    if physical is None:
        physical = [
            x["ifname"]
            for x in json.loads(run("ip", "-j", "link"))
            if x["ifname"].startswith(("en", "eth", "wl"))
        ]
    defaults = json.loads(run("ip", "-j", "-4", "route", "show", "default"))
    require(
        len(physical) == 2
        and nic in physical
        and len(defaults) == 1
        and defaults[0].get("gateway") == "10.0.2.2"
        and defaults[0].get("dev") in set(physical) - {nic}
        and not run("ip", "-6", "route", "show", "default"),
        "Expected NAT and one dedicated host-only adapter",
    )
    guest = IPv4Interface(data["guest"])
    (info,) = json.loads(run("ip", "-j", "address", "show", "dev", nic))
    addresses = [a for a in info["addr_info"] if a["scope"] != "link"]
    require(
        len(addresses) == 1
        and addresses[0]["local"] == str(guest.ip)
        and addresses[0]["prefixlen"] == guest.network.prefixlen
        and not info.get("master")
        and "UP" in info["flags"],
        "Unexpected host-only address or bridge",
    )
    (route,) = json.loads(run("ip", "-j", "-4", "route", "get", data["host"]))
    require(
        route["dev"] == nic and route["prefsrc"] == str(guest.ip) and not route.get("gateway"),
        "Worker traffic must stay on the host-only adapter",
    )


def destinations(record, cfg):
    """Read a historical host-only pair with its original shared client."""
    require(cfg["ip"] == NAT and set(record) == {"installation", "client", "settings"}
            and isinstance(record["client"], str) and re.fullmatch("[a-f0-9]{32}", record["client"]),
            "Invalid legacy endpoint record")
    data = validate(record["settings"])
    result = {}
    for role in NAMES:
        peer = endpoint(data, role)
        asset = cfg.get("model", "text") if role == "llama-cpp" else "image"
        result[role] = dict(data, client=record["client"], tls_name=peer.hostname, port=peer.port,
                            model_revision=assets.SPECS[asset]["revision"],
                            url=data[NAMES[role] + "_inference_url"])
    return result
