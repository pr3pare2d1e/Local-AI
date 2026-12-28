#!/usr/bin/env bash
# Guest-only destructive probes. Refuse any project with application data.
set -euo pipefail
umask 077
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.."
[[ $EUID == 0 && ${1:-} == --disposable-dev ]] || exit 2
python3 -IB tests/integration/lab.py check dev
state=/var/lib/localai/dev
jq -e --arg root "$PWD" '.project == "localai-dev" and .source == $root and
    .services == ["traefik","llama-cpp","searxng"] and .ip == "127.0.0.1"' "$state/installation.json" >/dev/null
identity=$(jq -r .id "$state/installation.json")
container() {
    docker inspect -f '{{.Id}} {{.Image}} {{.State.StartedAt}}' "localai-dev-$1-1"
}
for name in traefik llama-cpp searxng; do
    [[ $(docker inspect -f '{{index .Config.Labels "io.localai.install"}}' "localai-dev-$name-1") == "$identity" ]]
done
expect_failure() {
    local code=$1
    shift
    local rc=0
    "$@" >/dev/null 2>&1 || rc=$?
    [[ $rc == "$code" ]] || { echo "Unexpected exit $rc for $1" >&2; return 1; }
}
backup="$state/search.key.probe"
[[ ! -e $backup ]]
restore_secret() {
    if [[ -f $backup ]]; then mv -- "$backup" "$state/search.key"; fi
}
trap restore_secret EXIT
expect_failure 1 ./scripts/restart-images.sh --mode dev all searxng
expect_failure 1 ./scripts/deploy-images.sh --mode dev backend
expect_failure 2 ./scripts/install.sh --mode dev --guest-port 18081 --guest-port 18081 --yes
expect_failure 75 flock -n /var/lib/localai/localai-dev.lock ./scripts/restart-images.sh --mode dev searxng
mv -- "$state/search.key" "$backup"
expect_failure 1 ./scripts/install.sh --mode dev --yes
restore_secret
echo "Invalid target, duplicate option, lock and missing key refused"
stable=$(container llama-cpp)
original=$(container searxng)
echo "Initial $original"
./scripts/rebuild-images.sh --mode dev searxng
[[ $original == "$(container searxng)" ]]
./scripts/restart-images.sh --mode dev searxng
restarted=$(container searxng)
echo "Restarted $restarted"
[[ ${original% *} == "${restarted% *}" && $original != "$restarted" ]]
docker stop --time 15 localai-dev-searxng-1 >/dev/null
expect_failure 3 ./scripts/check.sh --mode dev --json
./scripts/deploy-images.sh --mode dev searxng
deployed=$(container searxng)
echo "Deployed $deployed"
[[ ${original%% *} != "${deployed%% *}" && $stable == "$(container llama-cpp)" ]]
./scripts/check.sh --mode dev
echo "Lifecycle isolation passed"
