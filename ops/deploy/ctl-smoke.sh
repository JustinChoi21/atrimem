#!/usr/bin/env bash
# End-to-end run of atrium-ctl against a real Docker host (issue 178 · RUNBOOK §6.21): install →
# update to a broken tag (auto-return) → update to a good tag → rollback → update, then the
# schema-raising path (rollback puts back the pre-migration snapshot; without one it stops).
#
#   ctl-smoke.sh <tag> [--port N]
#
# <tag> is an image already loaded (ops/deploy/build-image.sh). The synthetic releases are built
# FROM it here: <tag>-broken (the server exits), <tag>-hang (never answers /healthz), <tag>-good
# (a new tag, same code), <tag>-schema (one more migration) and <tag>-schema-broken (migrates, then
# exits). It also starts the Caddy profile (needs the caddy:2 image, pulled if missing; host ports
# 18480 and 18443, certificate for localhost only). Everything runs in a scratch install root under
# a project of its own, and is removed at the end — the containers, the network, the volumes and
# the synthetic images (not caddy:2). Never touches a real install.
set -euo pipefail

CTL="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/atrium-ctl"
BASE="" PORT=18478
while [ $# -gt 0 ]; do
  case "$1" in
    --port) PORT="$2"; shift 2 ;;
    -*) sed -n '6p' "$0" >&2; exit 2 ;;
    *) BASE="${1#atrium:}"; shift ;;
  esac
done
[ -n "$BASE" ] || { sed -n '6p' "$0" >&2; exit 2; }

export ATRIUM_PROJECT="atrium-ctl-smoke"
ATRIUM_ROOT="$(cd "$(mktemp -d)" && pwd -P)"  # physical: compose labels containers with it
export ATRIUM_ROOT
ROOT_B="$(cd "$(mktemp -d)" && pwd -P)"  # a second install root on the same host
VOLUME="$ATRIUM_PROJECT-data"
BUILD="$(mktemp -d)"
SITE="/opt/atrium/lib/python3.11/site-packages/atrium"
SYNTHETIC=("$BASE-broken" "$BASE-hang" "$BASE-good" "$BASE-schema" "$BASE-schema-broken")

compose() {
  if docker compose version >/dev/null 2>&1; then
    docker compose --project-directory "$ATRIUM_ROOT" "$@"
  else
    docker-compose --project-directory "$ATRIUM_ROOT" "$@"
  fi
}

cleanup() {
  docker ps -aq --filter "label=com.docker.compose.project=$ATRIUM_PROJECT" \
    | xargs docker rm -f >/dev/null 2>&1 || true
  docker network rm "${ATRIUM_PROJECT}_default" >/dev/null 2>&1 || true
  docker volume rm "$VOLUME" "${ATRIUM_PROJECT}_caddy" >/dev/null 2>&1 || true
  for tag in "${SYNTHETIC[@]}"; do docker image rm "atrium:$tag" >/dev/null 2>&1 || true; done
  rm -rf "$ATRIUM_ROOT" "$ROOT_B" "$BUILD"
}
trap cleanup EXIT

step() { echo; echo "### $*"; }
fail() { echo "FAILED: $*" >&2; exit 1; }
env_line() { grep -E '^ATRIUM_(PREVIOUS_)?TAG=' "$ATRIUM_ROOT/.env" | tr '\n' ' '; echo; }
expect_env() {
  local now previous
  now="$(sed -n 's/^ATRIUM_TAG=//p' "$ATRIUM_ROOT/.env")"
  previous="$(sed -n 's/^ATRIUM_PREVIOUS_TAG=//p' "$ATRIUM_ROOT/.env")"
  [ "$now|$previous" = "$1|$2" ] || fail ".env holds $now|$previous, expected $1|$2"
  echo ".env: ATRIUM_TAG=$now ATRIUM_PREVIOUS_TAG=$previous"
}
py() {  # python in the base image on the data volume
  docker run --rm --network none -v "$VOLUME:/data" --entrypoint python "atrium:$BASE" -c "$1"
}
data_line() {
  py 'import sqlite3
c = sqlite3.connect("file:/data/atrium.sqlite?mode=ro", uri=True)
q = lambda s: c.execute(s).fetchone()[0]
schema, pages, seq = q("PRAGMA user_version"), q("SELECT count(*) FROM pages"), q("SELECT max(seq) FROM commits")
print(f"schema {schema} pages {pages} latest commit #{seq}")'
}

step "synthetic releases FROM atrium:$BASE"
# The broken release runs `init` (install needs it) but its server exits at once.
# shellcheck disable=SC2016  # $1 and $@ belong to the sh in the image
printf 'FROM atrium:%s\nENTRYPOINT ["sh", "-c", "if [ \\"$1\\" = init ]; then exec atrium \\"$@\\"; fi; echo synthetic broken release >&2; exit 3", "sh"]\n' \
  "$BASE" | docker build -q -t "atrium:$BASE-broken" - >/dev/null
printf 'FROM atrium:%s\nENTRYPOINT ["sleep", "3600"]\n' "$BASE" | docker build -q -t "atrium:$BASE-hang" - >/dev/null
printf 'FROM atrium:%s\nLABEL org.atrium.synthetic=good\n' "$BASE" | docker build -q -t "atrium:$BASE-good" - >/dev/null
NEXT="$(docker run --rm --entrypoint python "atrium:$BASE" -c \
  'from atrium.core.store.migrate import code_version; print(code_version() + 1)')"
printf -- '-- synthetic: one more schema version for the rollback test\nCREATE TABLE synthetic_probe (id INTEGER PRIMARY KEY);\n' \
  >"$BUILD/$(printf '%04d' "$NEXT")_synthetic_probe.sql"
printf 'FROM atrium:%s\nCOPY *.sql %s/core/store/migrations/\n' "$BASE" "$SITE" >"$BUILD/Dockerfile"
docker build -q -t "atrium:$BASE-schema" "$BUILD" >/dev/null
printf 'FROM atrium:%s-schema\nENTRYPOINT ["sh", "-c", "atrium init >/dev/null 2>&1; echo synthetic: migrated, then failed >&2; exit 3"]\n' \
  "$BASE" | docker build -q -t "atrium:$BASE-schema-broken" - >/dev/null
echo "built ${SYNTHETIC[*]} (schema image adds migration $NEXT)"

install_flags=(--port "$PORT" --base-url https://atrium.example.com --admin-name "Alex Admin"
  --admin-email alex@example.com)

step "an install whose init fails leaves no install"
if "$CTL" install "$BASE" "${install_flags[@]}" --company "Old Co" --timezone Foo/Bar </dev/null; then
  fail "install with a bad time zone succeeded"
fi
[ ! -f "$ATRIUM_ROOT/.env" ] || fail ".env written by a failed install"
[ -f "$ATRIUM_ROOT/.env.install" ] || fail "no .env.install after a failed install"
docker volume inspect "$VOLUME" >/dev/null || fail "the attempt made no volume"
echo "failed install: no .env, .env.install kept, volume $VOLUME made"

step "path A — an install whose server never comes up; the operator starts it by hand and writes data"
if "$CTL" install "$BASE-broken" "${install_flags[@]}" --company "Example Co" --timezone UTC </dev/null; then
  fail "install of the broken release succeeded"
fi
docker volume inspect "$VOLUME" >/dev/null || fail "the volume is gone"
py 'import pathlib; t = pathlib.Path("/data/config/atrium.toml").read_text(); assert "Example Co" in t and "Old Co" not in t; print("config: the failed attempt'"'"'s config (no database yet) was written anew")'
sed -i.bak "s/^ATRIUM_TAG=.*/ATRIUM_TAG=$BASE/" "$ATRIUM_ROOT/.env.install"
(cd "$ATRIUM_ROOT" && compose --env-file .env.install up -d atrium)
for _ in $(seq 60); do curl -fsS --noproxy '*' "http://127.0.0.1:$PORT/healthz" >/dev/null 2>&1 && break; sleep 1; done
py 'from pathlib import Path
from uuid import uuid4
from atrium.app.wiring import assemble
from atrium.core.contracts.datafolder import DataFolder
from atrium.core.contracts.records import Command, Via
a = assemble(DataFolder(Path("/data")))
for n in range(1, 4):
    fields = {"title": f"Synthetic page {n}", "body": "Synthetic.", "kind": "note"}
    a.service.apply(Command(uuid4().hex, "page.create", "P-1", Via.CLI, args=fields))
a.service.conn.close()'
HAND="$(data_line)"
echo "data written by hand: $HAND"
"$CTL" status | tee "$BUILD/status.txt"
grep -q "NOT RECORDED" "$BUILD/status.txt" || fail "status does not say the install was not recorded"
if grep -q UNFINISHED "$BUILD/status.txt"; then fail "status tells to re-run install while it runs"; fi
if "$CTL" install "$BASE" "${install_flags[@]}" --company "Example Co" --timezone UTC </dev/null; then
  fail "install took over a running unfinished attempt"
fi
[ "$(docker inspect -f '{{.State.Status}}' "$(compose --env-file "$ATRIUM_ROOT/.env.install" ps -q atrium)")" = running ] \
  || fail "the running container was touched"
[ "$(data_line)" = "$HAND" ] || fail "data changed by the refused install"
echo "refused while running; container and data untouched"
(cd "$ATRIUM_ROOT" && compose --env-file .env.install stop atrium)

step "path A — stopped by hand, install again: the volume, its database and config are kept"
"$CTL" install "$BASE" "${install_flags[@]}" --company "Example Co" --timezone UTC </dev/null
expect_env "$BASE" ""
[ ! -f "$ATRIUM_ROOT/.env.install" ] || fail ".env.install left after the install"
[ "$(data_line)" = "$HAND" ] || fail "data lost by the re-run install"
echo "data kept: $(data_line)"
curl -fsS --noproxy '*' "http://127.0.0.1:$PORT/healthz"; echo
OTHER="$( (hostname -I 2>/dev/null || true) | awk '{print $1}')"
if [ -n "$OTHER" ]; then
  if curl -fsS --noproxy '*' -m 3 "http://$OTHER:$PORT/healthz" >/dev/null 2>&1; then
    fail "the port answers on $OTHER — it must be published on 127.0.0.1 only"
  fi
  echo "http://$OTHER:$PORT/healthz: refused (published on 127.0.0.1 only)"
fi

step "path B — a second root with the same project name is refused"
if ATRIUM_ROOT="$ROOT_B" "$CTL" install "$BASE" "${install_flags[@]}" --port $((PORT + 1)) \
  --company "Other Co" --timezone UTC </dev/null; then
  fail "a second root took the same project"
fi
if [ -f "$ROOT_B/.env" ] || [ -f "$ROOT_B/.env.install" ]; then fail "root B was installed"; fi
[ "$(data_line)" = "$HAND" ] || fail "data changed by root B"
curl -fsS --noproxy '*' "http://127.0.0.1:$PORT/healthz" >/dev/null || fail "root A stopped answering"
echo "root B refused; root A still healthy, data unchanged"

BEFORE="$(data_line)"
echo "data: $BEFORE"

for bad in broken hang; do
  step "update to the $bad tag — expect the return to $BASE and exit 1"
  start="$(date +%s)"
  if "$CTL" update "$BASE-$bad"; then fail "update to $BASE-$bad succeeded"; fi
  echo "returned in $(($(date +%s) - start))s"
  expect_env "$BASE" ""
  AFTER="$(data_line)"
  echo "data: $AFTER"
  [ "$AFTER" = "$BEFORE" ] || fail "data changed: $BEFORE -> $AFTER"
done

step "update to the good tag, rollback, update again"
"$CTL" update "$BASE-good"
expect_env "$BASE-good" "$BASE"
"$CTL" rollback </dev/null
expect_env "$BASE" "$BASE-good"
"$CTL" update "$BASE-good"
expect_env "$BASE-good" "$BASE"
[ "$(data_line)" = "$BEFORE" ] || fail "data changed through update and rollback"

step "update to the schema-raising tag"
"$CTL" update "$BASE-schema"
expect_env "$BASE-schema" "$BASE-good"
data_line

step "rollback without confirmation refuses and changes nothing"
if "$CTL" rollback </dev/null; then fail "rollback went ahead without confirmation"; fi
expect_env "$BASE-schema" "$BASE-good"

step "rollback --yes puts back the pre-migration snapshot"
"$CTL" rollback --yes </dev/null
expect_env "$BASE-good" "$BASE-schema"
AFTER="$(data_line)"
echo "data: $AFTER"
[ "$AFTER" = "$BEFORE" ] || fail "data after the schema rollback: $AFTER, expected $BEFORE"
py 'import pathlib; print(*sorted(p.name for p in pathlib.Path("/data/backups").glob("pre-*")), sep="\n")'

step "update to a schema-raising release that then fails: stop and point to rollback"
if "$CTL" update "$BASE-schema-broken"; then fail "update to $BASE-schema-broken succeeded"; fi
expect_env "$BASE-schema-broken" "$BASE-good"
state="$(docker inspect -f '{{.State.Status}}' "$(compose ps -a -q atrium)")"
[ "$state" = exited ] || fail "the failed release is $state, expected stopped"
data_line
"$CTL" rollback --yes </dev/null
expect_env "$BASE-good" "$BASE-schema-broken"
AFTER="$(data_line)"
echo "data: $AFTER"
[ "$AFTER" = "$BEFORE" ] || fail "data after the schema rollback: $AFTER, expected $BEFORE"

step "the Caddy profile starts and forwards to atrium (certificate for localhost only)"
ATRIUM_DOMAIN=localhost ATRIUM_HTTP_PORT=18480 ATRIUM_HTTPS_PORT=18443 compose --profile caddy up -d caddy
addresses="$(docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' \
  "$(compose ps -q atrium)" "$(compose --profile caddy ps -q caddy)" | tr '\n' ' ')"
echo "atrium · caddy addresses: $addresses"
[ "$addresses" = "172.30.78.2 172.30.78.3 " ] || fail "addresses $addresses, expected 172.30.78.2 172.30.78.3"
for _ in $(seq 30); do
  BODY="$(curl -fsSk --noproxy '*' https://localhost:18443/healthz 2>/dev/null)" && break
  sleep 1
done
echo "through caddy: ${BODY:-none}"
[ "${BODY:-}" = '{"status":"ok"}' ] || fail "no answer through caddy"
compose logs --tail 3 atrium
ATRIUM_DOMAIN=localhost compose --profile caddy rm -sf caddy >/dev/null

step "without a snapshot, rollback stops and explains"
"$CTL" update "$BASE-schema"
py 'import pathlib
for p in pathlib.Path("/data/backups").glob("pre-migration-*.sqlite"):
    p.unlink()'
if "$CTL" rollback --yes </dev/null; then fail "rollback went ahead without a snapshot"; fi
expect_env "$BASE-schema" "$BASE-good"
"$CTL" status

echo
echo "ctl smoke: ok"
