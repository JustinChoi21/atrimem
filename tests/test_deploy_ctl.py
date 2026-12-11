"""`ops/deploy/atrium-ctl` and `compose.yaml` (issue 178 · ADR-005 ②③): the script's decisions.

Nothing here needs Docker: a stand-in `docker` (and `curl`) on PATH plays a host whose images,
container state and data volume answers come from files in a scratch folder, and logs every call.
CI's `image` workflow runs the same script against the real image (`ops/deploy/ctl-smoke.sh`).
"""

import os
import re
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
DEPLOY = REPO / "ops" / "deploy"
CTL = DEPLOY / "atrium-ctl"
COMPOSE = (DEPLOY / "compose.yaml").read_text(encoding="utf-8")
WORKFLOW = (REPO / ".github" / "workflows" / "image.yml").read_text(encoding="utf-8")
NEEDS_SH = pytest.mark.skipif(shutil.which("sh") is None, reason="a POSIX sh")
INSTALL_FLAGS = (
    "--base-url", "https://atrium.example.com", "--company", "Example Co", "--timezone", "UTC",
    "--admin-name", "Alex Admin", "--admin-email", "alex@example.com", "--port", "18123",
)  # fmt: skip
RESTORE_CODE = "VACUUM INTO"

# The stand-in Docker host. State files in $STUB: images (loaded tags), broken (tags whose server
# exits), hang (tags that never answer), up_fail (tags `compose up` fails on), init_fail (tags whose
# `init` fails), networks (subnets of existing networks), stuck (`compose stop` leaves it running),
# restore_fail, probe-<tag> (what the schema probe prints), running (the tag the service runs),
# volume (the data volume exists; its text is the volume's root label), containers (lines
# "project|state|working dir" for `docker ps`), data/ (the volume's files — the config script runs
# for real against it), calls (one per line). STUB_ENGINE, STUB_COMPOSE ("missing" = no plugin) and
# STUB_STANDALONE set the versions.
FAKE_DOCKER = r"""
import os, sys
from pathlib import Path
stub = Path(os.environ["STUB"])
args = sys.argv[1:]
via = "[standalone] " if os.environ.get("STUB_VIA") else ""
with open(stub / "calls", "a") as log:
    log.write(via + " ".join(a.replace("\n", "\\n") for a in args) + "\n")

def lines(name):
    path = stub / name
    return path.read_text().split() if path.exists() else []

def running():
    path = stub / "running"
    return path.read_text().strip() if path.exists() else ""

def compose(rest):
    env = rest[rest.index("--env-file") + 1]
    sub = rest[rest.index("--env-file") + 2 :]
    if sub[0] == "up":
        tag = [l.split("=", 1)[1] for l in Path(env).read_text().splitlines()
               if l.startswith("ATRIUM_TAG=")][-1]
        if tag in lines("up_fail"):
            sys.exit("Error response from daemon: Pool overlaps with other one")
        (stub / "running").write_text(tag)
    elif sub[0] in ("stop", "down"):
        if not (stub / "stuck").exists():
            (stub / "running").write_text("")
    elif sub[0] == "ps":
        if running():
            print("c0ffee")
    elif sub[0] == "exec":
        print("backup written: /data/backups/atrium-mon.tar.gz")
    elif sub[0] == "logs":
        print("atrium-1  | serving")

if args[:1] == ["version"]:
    print(os.environ.get("STUB_ENGINE", "28.3.0"))
elif args[:2] == ["compose", "version"]:
    found = os.environ.get("STUB_STANDALONE" if via else "STUB_COMPOSE", "2.29.0")
    if found == "missing":
        sys.exit("docker: unknown command: docker compose")
    print(found)
elif args[:1] == ["compose"]:
    compose(args[1:])
elif args[:2] == ["image", "inspect"]:
    sys.exit(0 if args[2].removeprefix("atrium:") in lines("images") else 1)
elif args[:2] == ["volume", "inspect"]:
    if not (stub / "volume").exists():
        sys.exit(1)
    if "-f" in args:
        print((stub / "volume").read_text() or "<no value>")
elif args[:2] == ["volume", "create"]:
    if not (stub / "volume").exists():
        labels = [args[i + 1] for i, a in enumerate(args) if a == "--label"]
        root = [l.split("=", 1)[1] for l in labels if l.startswith("org.atrium.root=")]
        (stub / "volume").write_text(root[0] if root else "")
elif args[:2] == ["volume", "rm"]:
    (stub / "volume").unlink(missing_ok=True)
elif args[:1] == ["ps"]:
    key = "label=com.docker.compose.project="
    project = next(a.removeprefix(key) for a in args if a.startswith(key))
    for row in lines("containers"):
        name, state, workdir = row.split("|")
        if name == project:
            print(f"{state}|{workdir}")
elif args[:2] == ["network", "ls"]:
    print("\n".join(lines("networks")))
elif args[:2] == ["network", "inspect"]:
    print(args[-1] + " ")
elif args[:1] == ["inspect"]:
    tag = running()
    if ".State.Status" in args[2]:
        print("restarting" if tag in lines("broken") else "running")
    else:
        print("unhealthy" if tag in lines("broken") + lines("hang") else "healthy")
elif args[:1] == ["run"]:
    image = next(a for a in args if a.startswith("atrium:"))
    tag, rest = image.removeprefix("atrium:"), args[args.index(image) + 1 :]
    program = args[args.index("--entrypoint") + 1] if "--entrypoint" in args else "atrium"
    if program == "python" and "code_version" in rest[1]:
        probe = stub / f"probe-{tag}"
        print(probe.read_text().strip() if probe.exists() else "16 16 -")
    elif program == "python" and "VACUUM INTO" in rest[1]:
        if (stub / "restore_fail").exists():
            sys.exit("pre-migration-16-x.sqlite is not a sound schema-16 database (version 0)")
        print("pre-rollback-17-20261201T000000Z.sqlite")
    elif program == "python" and "trusted_proxies" in rest[1]:
        data = stub / "data"
        data.mkdir(exist_ok=True)
        sys.argv = ["-c", *rest[2:]]
        exec(rest[1].replace('"/data"', repr(str(data))))
    elif program == "du":
        print("1.0M\t/data")
    elif tag in lines("init_fail"):
        sys.exit("atrium init: invalid config: company.timezone: is not a known IANA time zone")
    else:
        (stub / "data").mkdir(exist_ok=True)
        if not (stub / "data" / "atrium.sqlite").exists():
            (stub / "data" / "atrium.sqlite").write_text("synthetic")
        print("ready: Example Co at /data")
else:
    sys.exit(f"fake docker: unexpected call {args}")
"""

# `docker-compose` (the standalone Compose) — the same stand-in, marked in the call log.
FAKE_STANDALONE = r"""
import os, sys
os.environ["STUB_VIA"] = "standalone"
docker = os.path.join(os.path.dirname(os.path.abspath(sys.argv[0])), "docker")
os.execv(docker, [docker, "compose", *sys.argv[1:]])
"""

FAKE_CURL = r"""
import os, sys
from pathlib import Path
stub = Path(os.environ["STUB"])
with open(stub / "calls", "a") as log:
    log.write("curl " + " ".join(sys.argv[1:]) + "\n")
tag = (stub / "running").read_text().strip() if (stub / "running").exists() else ""
bad = []
for name in ("broken", "hang"):
    if (stub / name).exists():
        bad += (stub / name).read_text().split()
if not tag or tag in bad:
    sys.exit(7)
print('{"status":"ok"}')
"""


class Host:
    """A scratch install root and the stand-in Docker host around it."""

    def __init__(self, tmp_path: Path) -> None:
        self.root = tmp_path / "opt-atrium"
        self.stub = tmp_path / "stub"
        self.stub.mkdir()
        bin_dir = tmp_path / "bin"
        bin_dir.mkdir()
        fakes = (("docker", FAKE_DOCKER), ("docker-compose", FAKE_STANDALONE), ("curl", FAKE_CURL))
        for name, code in fakes:
            path = bin_dir / name
            path.write_text(f"#!{sys.executable}\n{code}", encoding="utf-8")
            path.chmod(0o755)
        self.env = {
            **os.environ,
            "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
            "STUB": str(self.stub),
            "ATRIUM_ROOT": str(self.root),
            "ATRIUM_HEALTH_TIMEOUT": "1",
            "ATRIUM_HEALTH_INTERVAL": "0",
        }

    def load(self, *tags: str) -> None:
        self._add("images", tags)

    def mark(self, name: str, *tags: str) -> None:
        self._add(name, tags)

    def _add(self, name: str, tags: tuple[str, ...]) -> None:
        path = self.stub / name
        known = path.read_text().split() if path.exists() else []
        path.write_text("\n".join([*known, *tags]) + "\n")

    def probe(self, tag: str, answer: str) -> None:
        (self.stub / f"probe-{tag}").write_text(answer + "\n")

    def start(self, *args: str) -> subprocess.Popen[str]:
        return subprocess.Popen(
            ["sh", str(CTL), *args],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=self.env,
            stdin=subprocess.DEVNULL,
        )

    def ctl(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["sh", str(CTL), *args],
            capture_output=True,
            text=True,
            env=self.env,
            stdin=subprocess.DEVNULL,
            check=False,
            timeout=60,
        )

    def tags(self) -> tuple[str, str]:
        pairs = [
            line.split("=", 1)
            for line in (self.root / ".env").read_text().splitlines()
            if "=" in line and not line.startswith("#")
        ]
        keys = [key for key, _ in pairs]
        assert keys.count("ATRIUM_TAG") == 1 and keys.count("ATRIUM_PREVIOUS_TAG") == 1
        values = dict(pairs)
        return values["ATRIUM_TAG"], values["ATRIUM_PREVIOUS_TAG"]

    def calls(self) -> list[str]:
        path = self.stub / "calls"
        return path.read_text().splitlines() if path.exists() else []

    def config(self) -> str:
        return (self.stub / "data" / "config" / "atrium.toml").read_text()

    def running(self) -> str:
        return (self.stub / "running").read_text().strip()

    def install(self, tag: str = "1.0.0-aaaaaaa") -> None:
        self.load(tag)
        done = self.ctl("install", tag, *INSTALL_FLAGS)
        assert done.returncode == 0, done.stderr


@pytest.fixture
def host(tmp_path: Path) -> Host:
    return Host(tmp_path)


# -- install --------------------------------------------------------------------------------------


@NEEDS_SH
def test_install_writes_the_tag_config_and_host_files_then_waits_for_health(host: Host) -> None:
    host.load("1.0.0-aaaaaaa")
    done = host.ctl("install", "atrium:1.0.0-aaaaaaa", *INSTALL_FLAGS)
    assert done.returncode == 0, done.stderr
    assert host.tags() == ("1.0.0-aaaaaaa", "")
    env = (host.root / ".env").read_text()
    assert "ATRIUM_PORT=18123" in env and "ATRIUM_GATEWAY=172.30.78.1" in env
    assert (host.root / "compose.yaml").read_text() == COMPOSE
    assert os.access(host.root / "atrium-ctl", os.X_OK)
    config = host.config()
    assert 'base_url = "https://atrium.example.com"' in config
    # the network's gateway (a front door on the host) and the Caddy sidecar's fixed address
    assert 'trusted_proxies = ["172.30.78.1", "172.30.78.3"]' in config
    assert "ATRIUM_IP=172.30.78.2" in env and "ATRIUM_IP_RANGE=172.30.78.128/25" in env
    assert "ATRIUM_CADDY_IP=172.30.78.3" in env and "ATRIUM_DOMAIN=atrium.example.com" in env
    assert not (host.root / ".env.install").exists()
    assert 'email = "alex@example.com"' in config and 'role = "admin"' in config
    assert host.running() == "1.0.0-aaaaaaa"
    assert "atrium user invite alex@example.com" in done.stdout
    assert "/invite/" not in done.stdout  # the link itself is never printed by the script
    init = [c for c in host.calls() if c.startswith("run ") and c.endswith(" init")]
    assert init and "--network none" in init[0]


@NEEDS_SH
def test_install_refuses_a_tag_that_is_not_loaded_and_writes_nothing(host: Host) -> None:
    done = host.ctl("install", "1.0.0-aaaaaaa", *INSTALL_FLAGS)
    assert done.returncode == 1
    assert "not loaded on this host" in done.stderr and "never pulls" in done.stderr
    assert not host.root.exists()
    assert not any("pull" in call for call in host.calls())


@NEEDS_SH
def test_install_again_changes_nothing_and_says_so(host: Host) -> None:
    host.install()
    before = (host.root / ".env").read_text()
    calls = len(host.calls())
    host.load("2.0.0-bbbbbbb")
    again = host.ctl("install", "2.0.0-bbbbbbb", *INSTALL_FLAGS)
    assert again.returncode == 0 and "already installed" in again.stdout
    assert "nothing changed" in again.stdout
    assert (host.root / ".env").read_text() == before
    assert len(host.calls()) == calls  # not one Docker call


@NEEDS_SH
def test_install_without_a_terminal_needs_the_answers_as_flags(host: Host) -> None:
    host.load("1.0.0-aaaaaaa")
    done = host.ctl("install", "1.0.0-aaaaaaa")
    assert done.returncode == 1 and "missing --base-url" in done.stderr
    assert not (host.root / ".env").exists()


@NEEDS_SH
@pytest.mark.parametrize(
    ("flag", "value"),
    [
        ("--port", "0"),
        ("--base-url", "atrium.example.com"),
        ("--company", 'Example "Co"'),
        ("--admin-email", "alex"),
        ("--company", "Example\x01Co"),
        ("--base-url", "https://atrium$HOME.example.com"),
        ("--subnet", "203.0.113.0/24"),  # not a private range
        ("--subnet", "300.1.2.0/24"),
        ("--subnet", "10.77.0.5/24"),  # host bits set
        ("--subnet", "010.1.2.0/24"),
        ("--subnet", "172.32.0.0/16"),
        ("--subnet", "10.0.0.0/8"),  # too wide
        ("--subnet", "10.1.2.0/30"),  # too narrow
    ],
)
def test_install_refuses_bad_answers(host: Host, flag: str, value: str) -> None:
    host.load("1.0.0-aaaaaaa")
    flags = list(INSTALL_FLAGS)
    if flag in flags:
        flags[flags.index(flag) + 1] = value
    else:
        flags += [flag, value]
    done = host.ctl("install", "1.0.0-aaaaaaa", *flags)
    assert done.returncode == 1 and f"bad {flag}" in done.stderr
    assert not host.root.exists()  # checked before anything is touched


@NEEDS_SH
def test_install_refuses_a_docker_engine_older_than_28(host: Host) -> None:
    host.load("1.0.0-aaaaaaa")
    host.env["STUB_ENGINE"] = "27.5.1"
    done = host.ctl("install", "1.0.0-aaaaaaa", *INSTALL_FLAGS)
    assert done.returncode == 1 and "too old" in done.stderr


# -- update ---------------------------------------------------------------------------------------


@NEEDS_SH
def test_update_records_the_previous_tag_and_switches(host: Host) -> None:
    host.install()
    host.load("2.0.0-bbbbbbb")
    done = host.ctl("update", "2.0.0-bbbbbbb")
    assert done.returncode == 0, done.stderr
    assert host.tags() == ("2.0.0-bbbbbbb", "1.0.0-aaaaaaa")
    assert host.running() == "2.0.0-bbbbbbb"


@NEEDS_SH
def test_update_to_a_server_that_exits_returns_to_the_previous_tag_and_fails(host: Host) -> None:
    host.install()
    host.load("2.0.0-bbbbbbb", "3.0.0-ccccccc")
    assert host.ctl("update", "2.0.0-bbbbbbb").returncode == 0
    host.load("3.0.0-broken")
    host.mark("broken", "3.0.0-broken")
    done = host.ctl("update", "3.0.0-broken")
    assert done.returncode == 1
    assert "the container is restarting" in done.stderr and "back on 2.0.0-bbbbbbb" in done.stderr
    # the failed tag is forgotten: the previous tag is the one before the attempt
    assert host.tags() == ("2.0.0-bbbbbbb", "1.0.0-aaaaaaa")
    assert host.running() == "2.0.0-bbbbbbb"
    calls = host.calls()
    stops = [i for i, c in enumerate(calls) if c.endswith("stop -t 5 atrium")]
    probes = [i for i, c in enumerate(calls) if "code_version" in c]
    assert len(stops) == 1 and len(probes) == 1 and stops[0] < probes[0]  # stopped, then asked


@NEEDS_SH
def test_update_to_a_server_that_never_answers_gives_up_after_the_timeout(host: Host) -> None:
    host.install()
    host.load("2.0.0-hang")
    host.mark("hang", "2.0.0-hang")
    host.env["ATRIUM_HEALTH_TIMEOUT"] = "2"
    host.env["ATRIUM_HEALTH_INTERVAL"] = "1"
    done = host.ctl("update", "2.0.0-hang")
    assert done.returncode == 1 and "back on 1.0.0-aaaaaaa" in done.stderr
    assert host.tags() == ("1.0.0-aaaaaaa", "")
    healthz = [c for c in host.calls() if c.startswith("compose") and " ps " in c]
    assert len(healthz) >= 2  # it kept asking until the deadline, then returned


@NEEDS_SH
def test_a_failed_update_that_raised_the_schema_stops_and_points_to_rollback(host: Host) -> None:
    host.install()
    host.load("2.0.0-broken")
    host.mark("broken", "2.0.0-broken")
    host.probe("1.0.0-aaaaaaa", "17 16 pre-migration-16-20261201T000000000000Z.sqlite")
    done = host.ctl("update", "2.0.0-broken")
    assert done.returncode == 1
    assert (
        "raised the database schema to 17" in done.stderr and "atrium-ctl rollback" in done.stderr
    )
    assert host.tags() == ("2.0.0-broken", "1.0.0-aaaaaaa")  # rollback can take it from here
    assert host.running() == ""  # stopped, not restarted on a tag that would refuse the data


@NEEDS_SH
def test_update_to_the_running_tag_or_an_unloaded_one_changes_nothing(host: Host) -> None:
    host.install()
    same = host.ctl("update", "1.0.0-aaaaaaa")
    assert same.returncode == 0 and "nothing changed" in same.stdout
    missing = host.ctl("update", "9.9.9-zzzzzzz")
    assert missing.returncode == 1 and "not loaded" in missing.stderr
    assert host.tags() == ("1.0.0-aaaaaaa", "")


# -- rollback -------------------------------------------------------------------------------------


@NEEDS_SH
def test_tags_through_install_update_rollback_update(host: Host) -> None:
    host.install("1.0.0-aaaaaaa")
    host.load("2.0.0-bbbbbbb", "3.0.0-ccccccc")
    assert host.tags() == ("1.0.0-aaaaaaa", "")
    assert host.ctl("update", "2.0.0-bbbbbbb").returncode == 0
    assert host.tags() == ("2.0.0-bbbbbbb", "1.0.0-aaaaaaa")
    done = host.ctl("rollback")
    assert done.returncode == 0, done.stderr
    assert host.tags() == ("1.0.0-aaaaaaa", "2.0.0-bbbbbbb")
    assert host.running() == "1.0.0-aaaaaaa"
    assert host.ctl("update", "3.0.0-ccccccc").returncode == 0
    assert host.tags() == ("3.0.0-ccccccc", "1.0.0-aaaaaaa")
    assert not any(RESTORE_CODE in c for c in host.calls())  # same schema: no restore


@NEEDS_SH
def test_rollback_without_a_previous_tag_refuses(host: Host) -> None:
    host.install()
    done = host.ctl("rollback")
    assert done.returncode == 1 and "nothing to roll back to" in done.stderr


@NEEDS_SH
def test_rollback_over_a_raised_schema_asks_and_restores_the_snapshot(host: Host) -> None:
    host.install()
    host.load("2.0.0-bbbbbbb")
    assert host.ctl("update", "2.0.0-bbbbbbb").returncode == 0
    snapshot = "pre-migration-16-20261201T000000000000Z.sqlite"
    host.probe("1.0.0-aaaaaaa", f"17 16 {snapshot}")
    refused = host.ctl("rollback")  # no terminal to confirm at, no --yes
    assert refused.returncode == 1 and "not confirmed" in refused.stderr
    assert host.tags() == ("2.0.0-bbbbbbb", "1.0.0-aaaaaaa")
    assert not any(RESTORE_CODE in c for c in host.calls())
    done = host.ctl("rollback", "--yes")
    assert done.returncode == 0, done.stderr
    assert f"Restored backups/{snapshot}" in done.stdout
    assert "pre-rollback-17-" in done.stdout
    calls = host.calls()
    restore = next(i for i, c in enumerate(calls) if RESTORE_CODE in c)
    assert calls[restore].endswith(f"{snapshot} 16") and "atrium:1.0.0-aaaaaaa" in calls[restore]
    assert any(c.endswith("stop atrium") for c in calls[:restore])  # stopped before the swap
    assert host.tags() == ("1.0.0-aaaaaaa", "2.0.0-bbbbbbb")


@NEEDS_SH
def test_rollback_over_a_raised_schema_without_a_snapshot_stops_and_explains(host: Host) -> None:
    host.install()
    host.load("2.0.0-bbbbbbb")
    assert host.ctl("update", "2.0.0-bbbbbbb").returncode == 0
    host.probe("1.0.0-aaaaaaa", "17 16 -")
    done = host.ctl("rollback", "--yes")
    assert done.returncode == 1
    assert "no" in done.stderr and "pre-migration-16-*.sqlite" in done.stderr
    assert "Not guessing" in done.stderr
    assert host.tags() == ("2.0.0-bbbbbbb", "1.0.0-aaaaaaa")
    assert host.running() == "2.0.0-bbbbbbb"  # left running as it was
    assert not any(RESTORE_CODE in c or c.endswith("stop atrium") for c in host.calls())


# -- unfinished installs · Compose versions · interruption -----------------------------------------


@NEEDS_SH
def test_a_failed_init_leaves_no_install_and_a_rerun_starts_over(host: Host) -> None:
    host.load("1.0.0-aaaaaaa")
    host.mark("init_fail", "1.0.0-aaaaaaa")
    flags = list(INSTALL_FLAGS)
    flags[flags.index("--company") + 1] = "Old Co"
    failed = host.ctl("install", "1.0.0-aaaaaaa", *flags)
    assert failed.returncode == 1
    assert "atrium init failed" in failed.stderr and "not a known IANA time zone" in failed.stderr
    assert not (host.root / ".env").exists() and (host.root / ".env.install").exists()
    assert not any(" up " in c for c in host.calls())  # never started
    status = host.ctl("status")
    assert status.returncode == 0 and "UNFINISHED" in status.stdout
    update = host.ctl("update", "1.0.0-aaaaaaa")
    assert update.returncode == 1 and "did not finish" in update.stderr
    (host.stub / "init_fail").unlink()
    again = host.ctl("install", "1.0.0-aaaaaaa", *INSTALL_FLAGS)
    assert again.returncode == 0, again.stderr
    assert (
        "did not finish" in again.stdout and "keeping the data volume atrium-data" in again.stdout
    )
    assert not any(c.startswith("volume rm") for c in host.calls())  # never
    # the failed attempt's config (no database yet) is written anew, not kept stale
    assert "replaced" in again.stdout and 'name = "Example Co"' in host.config()
    assert host.tags() == ("1.0.0-aaaaaaa", "")
    assert not (host.root / ".env.install").exists()


@NEEDS_SH
def test_a_failed_start_or_health_wait_leaves_no_install(host: Host) -> None:
    host.load("1.0.0-aaaaaaa", "1.0.0-broken")
    host.mark("up_fail", "1.0.0-aaaaaaa")
    done = host.ctl("install", "1.0.0-aaaaaaa", *INSTALL_FLAGS)
    assert done.returncode == 1 and "starting the service failed" in done.stderr
    assert not (host.root / ".env").exists()
    host.mark("broken", "1.0.0-broken")
    again = host.ctl("install", "1.0.0-broken", *INSTALL_FLAGS)
    assert again.returncode == 1 and "did not answer /healthz" in again.stderr
    assert host.running() == ""  # stopped, not left restarting
    assert not (host.root / ".env").exists()
    assert "install again" in again.stderr


@NEEDS_SH
def test_a_kept_volume_keeps_its_config_and_database_but_gets_this_installs_proxies(
    host: Host,
) -> None:
    host.load("1.0.0-aaaaaaa")
    data = host.stub / "data"
    (data / "config").mkdir(parents=True)
    (data / "atrium.sqlite").write_bytes(b"real data")
    (host.stub / "volume").write_text("")  # brought over from another host, no root label
    (data / "config" / "atrium.toml").write_text(
        '[company]\nname = "Kept Co"\n\n[server]\nbase_url = "https://kept.example.com"\n'
        'trusted_proxies = [\n  "172.30.78.1",\n  "172.30.78.3",\n]  # old\n\n[backup]\nslots = 3\n'
    )
    done = host.ctl("install", "1.0.0-aaaaaaa", *INSTALL_FLAGS, "--subnet", "10.77.0.0/24")
    assert done.returncode == 0, done.stderr
    assert "Keeping the existing data volume" in done.stdout
    config = host.config()
    assert config == (
        '[company]\nname = "Kept Co"\n\n[server]\nbase_url = "https://kept.example.com"\n'
        'trusted_proxies = ["10.77.0.1", "10.77.0.3"]\n\n[backup]\nslots = 3\n'
    )
    assert "was: trusted_proxies = [" in done.stdout
    assert (data / "atrium.sqlite").read_bytes() == b"real data"  # the database is untouched


@NEEDS_SH
def test_a_failed_attempt_that_was_started_by_hand_is_never_taken_down(host: Host) -> None:
    host.load("1.0.0-aaaaaaa", "1.0.0-broken")
    host.mark("broken", "1.0.0-broken")
    assert host.ctl("install", "1.0.0-broken", *INSTALL_FLAGS).returncode == 1
    # the operator starts it by hand with the printed --env-file .env.install command
    (host.stub / "running").write_text("1.0.0-aaaaaaa")
    host.mark("containers", f"atrium|running|{host.root.resolve()}")
    status = host.ctl("status")
    assert status.returncode == 0 and "NOT RECORDED" in status.stdout
    assert "UNFINISHED" not in status.stdout and "--env-file .env.install stop" in status.stdout
    calls = len(host.calls())
    again = host.ctl("install", "1.0.0-aaaaaaa", *INSTALL_FLAGS)
    assert again.returncode == 1 and "container is running" in again.stderr
    assert "nothing changed" in again.stderr
    assert not any(" down " in c or "volume rm" in c for c in host.calls()[calls:])
    assert host.running() == "1.0.0-aaaaaaa" and (host.stub / "volume").exists()
    # stopped by hand: the re-run goes ahead and keeps the volume, its database and config
    (host.stub / "containers").write_text(f"atrium|exited|{host.root.resolve()}\n")
    (host.stub / "running").write_text("")
    done = host.ctl("install", "1.0.0-aaaaaaa", *INSTALL_FLAGS)
    assert done.returncode == 0, done.stderr
    assert any(" down " in c for c in host.calls()) and "kept" in done.stdout
    assert not any("volume rm" in c for c in host.calls())
    env = (host.root / ".env").read_text()
    assert "ATRIUM_INSTALL" not in env and host.tags() == ("1.0.0-aaaaaaa", "")


@NEEDS_SH
def test_a_project_another_root_uses_is_refused(host: Host, tmp_path: Path) -> None:
    host.load("1.0.0-aaaaaaa")
    host.mark("containers", "atrium|running|/srv/other-root")
    done = host.ctl("install", "1.0.0-aaaaaaa", *INSTALL_FLAGS)
    assert done.returncode == 1 and "belongs to the install in /srv/other-root" in done.stderr
    assert "--project <name>" in done.stderr
    assert not any("volume create" in c or " up " in c for c in host.calls())
    other = host.ctl("install", "1.0.0-aaaaaaa", *INSTALL_FLAGS, "--project", "atrium2")
    assert other.returncode == 0, other.stderr
    assert "COMPOSE_PROJECT_NAME=atrium2" in (host.root / ".env").read_text()


@NEEDS_SH
def test_a_volume_labelled_for_another_root_is_refused(host: Host) -> None:
    host.load("1.0.0-aaaaaaa")
    (host.stub / "volume").write_text("/srv/root-a")  # a failed attempt in root A made it
    done = host.ctl("install", "1.0.0-aaaaaaa", *INSTALL_FLAGS)
    assert done.returncode == 1
    assert "data volume atrium-data belongs to the install in /srv/root-a" in done.stderr
    assert not (host.root / ".env.install").exists()


@NEEDS_SH
def test_an_unfinished_attempt_whose_project_another_root_uses_is_left_alone(host: Host) -> None:
    host.load("1.0.0-aaaaaaa")
    host.mark("init_fail", "1.0.0-aaaaaaa")
    assert host.ctl("install", "1.0.0-aaaaaaa", *INSTALL_FLAGS).returncode == 1
    (host.stub / "init_fail").unlink()
    host.mark("containers", "atrium|exited|/srv/root-b")
    done = host.ctl("install", "1.0.0-aaaaaaa", *INSTALL_FLAGS)
    assert done.returncode == 1 and "is used by /srv/root-b" in done.stderr
    assert not any(" down " in c for c in host.calls())
    assert (host.root / ".env.install").exists()


@NEEDS_SH
def test_the_health_check_never_goes_through_a_proxy(host: Host) -> None:
    host.install()
    curls = [c for c in host.calls() if c.startswith("curl ")]
    assert curls and all("--noproxy *" in c for c in curls)


@NEEDS_SH
def test_install_refuses_a_subnet_that_overlaps_an_existing_network(host: Host) -> None:
    host.load("1.0.0-aaaaaaa")
    host.mark("networks", "172.17.0.0/16", "172.30.0.0/16")
    done = host.ctl("install", "1.0.0-aaaaaaa", *INSTALL_FLAGS)
    assert done.returncode == 1 and "overlaps the Docker network 172.30.0.0/16" in done.stderr
    assert not (host.stub / "volume").exists() and not (host.root / ".env.install").exists()
    ok = host.ctl("install", "1.0.0-aaaaaaa", *INSTALL_FLAGS, "--subnet", "10.77.0.0/24")
    assert ok.returncode == 0, ok.stderr
    assert "ATRIUM_GATEWAY=10.77.0.1" in (host.root / ".env").read_text()


@NEEDS_SH
@pytest.mark.parametrize("version", ["1.29.2", "1.25.0", "1.17.1"])
def test_compose_v1_is_refused(host: Host, version: str) -> None:
    host.load("1.0.0-aaaaaaa")
    host.env["STUB_COMPOSE"] = "missing"
    host.env["STUB_STANDALONE"] = version
    done = host.ctl("install", "1.0.0-aaaaaaa", *INSTALL_FLAGS)
    assert done.returncode == 1 and "Compose v2 or later is missing" in done.stderr
    assert version in done.stderr


@NEEDS_SH
def test_a_v2_standalone_compose_is_used_when_the_plugin_is_missing(host: Host) -> None:
    host.load("1.0.0-aaaaaaa")
    host.env["STUB_COMPOSE"] = "missing"
    host.env["STUB_STANDALONE"] = "v2.20.2"
    done = host.ctl("install", "1.0.0-aaaaaaa", *INSTALL_FLAGS)
    assert done.returncode == 0, done.stderr
    assert any(c.startswith("[standalone] compose --project-directory") for c in host.calls())
    assert "&& docker-compose exec atrium atrium user invite" in done.stdout


@NEEDS_SH
def test_update_whose_start_fails_returns_to_the_previous_tag(host: Host) -> None:
    host.install()
    host.load("2.0.0-bbbbbbb")
    host.mark("up_fail", "2.0.0-bbbbbbb")
    done = host.ctl("update", "2.0.0-bbbbbbb")
    assert done.returncode == 1 and "back on 1.0.0-aaaaaaa" in done.stderr
    assert host.tags() == ("1.0.0-aaaaaaa", "")
    assert host.running() == "1.0.0-aaaaaaa"


@NEEDS_SH
def test_ctrl_c_during_the_health_wait_leaves_a_consistent_env(host: Host) -> None:
    host.install()
    host.load("2.0.0-hang")
    host.mark("hang", "2.0.0-hang")
    host.env["ATRIUM_HEALTH_TIMEOUT"] = "30"
    host.env["ATRIUM_HEALTH_INTERVAL"] = "1"
    proc = host.start("update", "2.0.0-hang")
    deadline = time.monotonic() + 20
    while not any(" up " in c for c in host.calls()[3:]) and time.monotonic() < deadline:
        time.sleep(0.1)
    time.sleep(1)
    proc.send_signal(signal.SIGINT)
    _, err = proc.communicate(timeout=30)
    assert proc.returncode == 130
    assert "interrupted" in err and "2.0.0-hang as current" in err
    assert host.tags() == ("2.0.0-hang", "1.0.0-aaaaaaa")
    assert not (host.root / ".env.tmp").exists()


@NEEDS_SH
def test_rollback_refuses_to_restore_while_the_service_still_runs(host: Host) -> None:
    host.install()
    host.load("2.0.0-bbbbbbb")
    assert host.ctl("update", "2.0.0-bbbbbbb").returncode == 0
    host.probe("1.0.0-aaaaaaa", "17 16 pre-migration-16-x.sqlite")
    (host.stub / "stuck").write_text("")
    done = host.ctl("rollback", "--yes")
    assert done.returncode == 1 and "did not stop" in done.stderr
    assert not any(RESTORE_CODE in c for c in host.calls())
    assert host.tags() == ("2.0.0-bbbbbbb", "1.0.0-aaaaaaa")


@NEEDS_SH
def test_a_failed_restore_starts_the_current_tag_again(host: Host) -> None:
    host.install()
    host.load("2.0.0-bbbbbbb")
    assert host.ctl("update", "2.0.0-bbbbbbb").returncode == 0
    host.probe("1.0.0-aaaaaaa", "17 16 pre-migration-16-x.sqlite")
    (host.stub / "restore_fail").write_text("")
    done = host.ctl("rollback", "--yes")
    assert done.returncode == 1
    assert "was not replaced" in done.stderr and "started 2.0.0-bbbbbbb again" in done.stderr
    assert "nothing else changed" not in done.stderr
    assert host.tags() == ("2.0.0-bbbbbbb", "1.0.0-aaaaaaa")
    assert host.running() == "2.0.0-bbbbbbb"


# -- status · backup-now · logs -------------------------------------------------------------------


@NEEDS_SH
def test_status_backup_now_and_logs(host: Host) -> None:
    host.install()
    status = host.ctl("status")
    assert status.returncode == 0, status.stderr
    assert re.search(r"^tag:\s+1\.0\.0-aaaaaaa$", status.stdout, flags=re.M)
    assert re.search(r"^previous tag:\s+none$", status.stdout, flags=re.M)
    assert "health:       healthy" in status.stdout and "(1.0M)" in status.stdout
    backup = host.ctl("backup-now")
    assert backup.returncode == 0 and "backup written:" in backup.stdout
    assert any(c.endswith("exec -T atrium atrium backup") for c in host.calls())
    logs = host.ctl("logs", "-f")
    assert logs.returncode == 0 and any(
        c.endswith("logs --tail 200 -f atrium") for c in host.calls()
    )


@NEEDS_SH
def test_commands_before_install_say_how_to_install(host: Host) -> None:
    done = host.ctl("status")
    assert done.returncode == 1 and "atrium-ctl install <tag>" in done.stderr
    assert host.ctl("frobnicate").returncode == 2


# -- the files ------------------------------------------------------------------------------------


def test_compose_publishes_the_port_on_loopback_only_and_keeps_the_volume_external() -> None:
    published = re.findall(r'^\s+- "([^"]*:8080)"$', COMPOSE, flags=re.M)
    assert published == ["127.0.0.1:${ATRIUM_PORT:-8000}:8080"]
    assert "image: atrium:${ATRIUM_TAG:?" in COMPOSE
    assert "restart: unless-stopped" in COMPOSE and "read_only: true" in COMPOSE
    assert "mem_limit: 512m" in COMPOSE and 'max-size: "10m"' in COMPOSE
    assert re.search(r"data:\n\s+external: true", COMPOSE)  # `down -v` cannot remove the data
    caddy_image = r"image: caddy:2@sha256:[0-9a-f]{64}"  # pinned to a digest (issue 200)
    assert re.search(rf"caddy:\n(?:\s+#.*\n)*\s+{caddy_image}\n\s+profiles: \[caddy\]", COMPOSE)
    # fixed addresses outside the range Docker hands out: atrium .2, Caddy .3
    assert "ipv4_address: ${ATRIUM_IP:-172.30.78.2}" in COMPOSE
    assert "ipv4_address: ${ATRIUM_CADDY_IP:-172.30.78.3}" in COMPOSE
    assert "ip_range: ${ATRIUM_IP_RANGE:-172.30.78.128/25}" in COMPOSE


def test_the_image_workflow_runs_the_ctl_smoke_on_changes_to_the_host_files() -> None:
    for path in ("ops/deploy/compose.yaml", "ops/deploy/atrium-ctl", "ops/deploy/ctl-smoke.sh"):
        assert f'- "{path}"' in WORKFLOW
    assert "ops/deploy/ctl-smoke.sh" in WORKFLOW.split("paths:", 1)[1].split("jobs:", 1)[1]
    assert "shellcheck" in WORKFLOW


@pytest.mark.skipif(shutil.which("shellcheck") is None, reason="shellcheck not installed")
def test_the_scripts_are_shellcheck_clean() -> None:
    done = subprocess.run(
        ["shellcheck", str(CTL), str(DEPLOY / "ctl-smoke.sh")],
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stdout
