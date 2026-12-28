#!/usr/bin/env bash
# Use the trusted release, after pairing and before selecting the external image route.
set -euo pipefail
die() { printf '%s\n' "$1" >&2; exit 1; }
[[ $EUID == 0 && $# == 2 ]] || die 'Use sudo install.sh /var/lib/.../windows/relay BRIDGE_OR_--retire'
creds=$1
bridge=$2
[[ $creds =~ ^/var/lib/[a-zA-Z0-9_-]+/(deploy|dev|restore)/windows/relay$ ]] || die 'Invalid pairing directory'
[[ $(realpath -e -- "$creds") == "$creds" && $(stat -c '%u:%a' "$creds") == '0:700' ]] || die 'Invalid pairing ownership'
here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
lib=/usr/local/lib/localai-image-relay
service=localai-image-relay.service
unit=/etc/systemd/system/$service
exec 9>/run/lock/localai-image-relay.lock
flock -n 9 || die 'Relay operation already in progress'
[[ ! -L $unit && ! -L $lib ]] || die 'Unexpected relay path'
if [[ -e $unit ]]; then
    grep -Fxq "LoadCredential=server.key:$creds/server.key" "$unit" || die 'Retire the previous pairing first'
fi
if [[ $bridge == --retire ]]; then
    [[ -f $unit ]] || die 'No installed relay'
    systemctl disable --now "$service"
    unlink "$unit"
    systemctl daemon-reload
    printf '%s\n' 'Relay retired. Signed receipts and keys have been preserved.'
    exit
fi
for file in server.crt server.key ca.crt; do
    [[ -f $creds/$file && ! -L $creds/$file && $(stat -c '%u:%a' "$creds/$file") == '0:600' ]] || die 'Check relay credentials'
done
openssl verify -trusted "$creds/ca.crt" -purpose sslserver -verify_hostname relay.localai.test "$creds/server.crt"
[[ $bridge =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ ]] || die 'Invalid bridge'
ip -4 -j address show type bridge | python3 -IB -c '
import ipaddress, json, sys
addr = ipaddress.IPv4Address(sys.argv[1])
if not addr.is_private or addr.is_loopback or not any(
        item["local"] == str(addr) for dev in json.load(sys.stdin)
        if dev.get("ifname", "").startswith("br-") for item in dev.get("addr_info", [])):
    sys.exit("Expected an active Docker bridge")' "$bridge"
install -d -o root -g root -m 0755 "$lib"
install -o root -g root -m 0644 "$here/relay.py" "$lib/relay.py"
sed -e "s|@CREDENTIALS@|$creds|g" -e "s|@BRIDGE@|$bridge|g" \
    "$here/localai-image-relay.service.in" > "$lib/$service"
install -o root -g root -m 0644 "$lib/$service" "$unit"
systemctl daemon-reload
systemctl enable "$service"
systemctl restart "$service"
sleep 1
systemctl is-active --quiet "$service" || die 'Check relay startup'
