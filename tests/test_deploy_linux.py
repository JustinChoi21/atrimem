"""`ops/deploy/linux/` — Ubuntu host preparation and the backup-copy timer (#179), synthetic only.

Nothing touches the machine running the tests: `prepare-host.sh` runs with `--dry-run` (or stops at
a check) against stand-in system commands on PATH that log every call and answer as a fresh or a
prepared Ubuntu 24.04 host would, and `install-backup-copy.sh` runs with `--dry-run`. What these
scripts do on a real host is the VM rehearsal in RUNBOOK §4.2.
"""

import base64
import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
LINUX = REPO / "ops" / "deploy" / "linux"
PREPARE = LINUX / "prepare-host.sh"
INSTALL_COPY = LINUX / "install-backup-copy.sh"
COPY = REPO / "ops" / "deploy" / "macos" / "copy-backups.sh"
NEEDS_BASH = pytest.mark.skipif(shutil.which("bash") is None, reason="bash")
SYNTHETIC_TOKEN = "eyJh" + "QUJDREVGR0hJSktMTU5PUFFSU1RVVldYWVo" * 2  # base64-shaped, not a token
SYNTHETIC_AGE_RECIPIENT = "age1" + "qpzry9x8gf2tvdw0s3jn54khce6mua7l" + "q" * 26
OS_RELEASE = 'ID=ubuntu\nVERSION_ID="24.04"\nVERSION_CODENAME=noble\n'

# One stand-in for every system command prepare-host.sh calls. It logs "<name> <args>" and answers
# from HOST_STATE: "fresh" (nothing installed, password login on) or "prepared" (all in place).
# KEY_LOGIN says which SSH login sshd's log shows: "root" (with root's own key), "console" (root
# with a key that is not in root's authorized_keys, like a provider console's temporary one) or
# "operator". ufw and cloudflared keep a little state in STUB_STATE so the steps can be run.
STUB = r"""#!/bin/bash
name="$(basename "$0")"
echo "$name $*" >>"$STUB_LOG"
prepared() { [ "$HOST_STATE" = prepared ]; }
SECURITY="Inst libexample1 [1.0] (1.1 Ubuntu:24.04/noble-security [amd64])"
ROOT_KEY="SHA256:rootOwnKey0example"
login() { echo "sshd[42]: Accepted publickey for $1 from 203.0.113.9 port 50000 ssh2: ED25519 $2"; }
SSHD_KEYS="passwordauthentication no
kbdinteractiveauthentication no
permitrootlogin without-password"
SSHD_OPEN="passwordauthentication yes
kbdinteractiveauthentication no
permitrootlogin yes"
UFW_ON="Status: active
Default: deny (incoming), allow (outgoing), disabled (routed)
22/tcp                     ALLOW IN    Anywhere                   # ssh"
case "$name" in
  id)
    case "$1" in -u) echo 0 ;; -nG) prepared && echo "atrium-ops docker" || echo "$2" ;;
      *) prepared || exit 1 ;; esac ;;
  dpkg-query) prepared && printf 'install ok installed' || exit 1 ;;
  dpkg) echo amd64 ;;
  apt-config) prepared && echo "$2 \"1\";" || true ;;
  apt-get) if [ "$1" = -s ] && ! prepared; then echo "$SECURITY"; fi ;;
  swapon) prepared && echo /swapfile || true ;;
  docker) prepared || exit 1; if [ "$1" = version ]; then echo 29.0.1; fi ;;
  systemctl)
    unit="${*: -1}"
    case "$1 $unit" in
      "list-unit-files "*) echo "$unit enabled enabled" ;;
      *multipathd* | *ModemManager* | *udisks2*) prepared && exit 1 || exit 0 ;;
      "show ssh.socket") echo "[::]:${SOCKET_PORT:-22} (Stream)" ;;
      "show cloudflared") cat "$STUB_STATE/restarts" 2>/dev/null || echo 0 ;;
      "restart cloudflared")
        case "${TUNNEL:-up}" in
          up) touch "$STUB_STATE/tunnel-up" ;;
          exits) echo 1 >"$STUB_STATE/restarts" ;;
        esac ;;
      "is-active cloudflared") [ -f "$STUB_STATE/tunnel-up" ] && echo active || echo activating ;;
      *) prepared || exit 1 ;;
    esac ;;
  getent) echo "atrium-ops:x:1001:1001::$STUB_HOME:/bin/bash" ;;
  ssh-keygen) echo "256 $ROOT_KEY root@laptop (ED25519)" ;;
  journalctl)
    case "${KEY_LOGIN:-}" in
      root) login root "$ROOT_KEY" ;;
      console) login root "SHA256:temporaryConsoleKey" ;;
      operator) login atrium-ops "$ROOT_KEY" ;;
    esac ;;
  sshd)
    echo "port ${SSHD_PORT:-22}"
    echo "pubkeyauthentication yes"
    if prepared; then echo "$SSHD_KEYS"; else echo "$SSHD_OPEN"; fi ;;
  ufw)
    case "$1" in
      status)
        if prepared || [ -f "$STUB_STATE/ufw-on" ]; then echo "$UFW_ON"
        else echo "Status: inactive"; fi ;;
      --force) touch "$STUB_STATE/ufw-on" ;;
    esac ;;
  ss)
    if [ "${1:-}" = -Hltnp ]; then
      echo "LISTEN 0 128 0.0.0.0:${LISTEN_PORT:-22} 0.0.0.0:* users:((\"sshd\",pid=7,fd=3))"
    else
      echo "LISTEN 0 128 0.0.0.0:22 0.0.0.0:*"
    fi ;;
  stat) echo atrium-ops ;;
  pgrep) exit 1 ;;
  *) exit 0 ;;
esac
"""
STUBBED = [
    *("id", "dpkg-query", "dpkg", "apt-config", "apt-get", "swapon", "docker", "systemctl"),
    *("getent", "ssh-keygen", "journalctl", "sshd", "ufw", "stat", "pgrep", "useradd"),
    *("usermod", "groupadd", "install", "curl", "fallocate", "mkswap", "chmod", "chown"),
    *("unattended-upgrade", "fail2ban-client", "cloudflared", "flock", "ss", "sleep"),
]
# Calls a dry run may make: reading the host, never changing it.
READ_ONLY = re.compile(
    r"^(id|dpkg-query|dpkg --print-architecture|apt-config dump|apt-get -s upgrade"
    r"|swapon --show=NAME|docker (version|compose version)|getent passwd|ssh-keygen -l"
    r"|systemctl (is-enabled|is-active|list-unit-files)|journalctl|sshd -T|ufw status|stat|pgrep)"
    r"( |$)"
)


class Host:
    """Stand-in commands and an os-release file in a scratch folder."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.bin = root / "bin"
        self.bin.mkdir()
        for name in STUBBED:
            path = self.bin / name
            path.write_text(STUB, encoding="utf-8")
            path.chmod(0o755)
        self.log = root / "calls.log"
        self.log.touch()
        self.os_release = root / "os-release"
        self.os_release.write_text(OS_RELEASE, encoding="utf-8")
        self.home = root / "home"
        (self.home / ".ssh").mkdir(parents=True)
        (self.home / ".ssh" / "authorized_keys").write_text("ssh-ed25519 AAAAexample op\n")
        self.root_keys = root / "root-home" / ".ssh" / "authorized_keys"
        self.root_keys.parent.mkdir(parents=True)
        self.root_keys.write_text("ssh-ed25519 AAAAexample root@laptop\n")
        self.state = root / "state"
        self.state.mkdir()

    def run(
        self,
        *args: str,
        state: str = "fresh",
        key_login: str = "",
        stdin: str = "",
        **extra: str,
    ) -> subprocess.CompletedProcess[str]:
        env = {
            "PATH": f"{self.bin}:/usr/bin:/bin",
            "STUB_LOG": str(self.log),
            "STUB_HOME": str(self.home),
            "HOST_STATE": state,
            "PREPARE_OS_RELEASE": str(self.os_release),
            "KEY_LOGIN": key_login,
            "LANG": "C.UTF-8",
            "ATRIUM_ROOT": str(self.root / "opt-atrium"),
            "PREPARE_ROOT_HOME": str(self.root_keys.parent.parent),
            "PREPARE_LOCK": str(self.root / "prepare.lock"),
            "STUB_STATE": str(self.state),
            **extra,
        }
        return subprocess.run(
            ["bash", str(PREPARE), *args],
            input=stdin,
            capture_output=True,
            text=True,
            env=env,
            check=False,
        )

    def calls(self) -> list[str]:
        return self.log.read_text(encoding="utf-8").splitlines()


@pytest.fixture
def host(tmp_path: Path) -> Host:
    return Host(tmp_path)


def _plan(stdout: str) -> dict[str, str]:
    """The plan lines as {step: state}."""
    found = re.findall(r"^  (ok|do|wait) +([a-z0-9]+) ", stdout, flags=re.MULTILINE)
    return {step: state for state, step in found}


@NEEDS_BASH
def test_dry_run_on_a_fresh_host_plans_every_step_and_changes_nothing(host: Host) -> None:
    done = host.run("--dry-run", "--trim-services", "--firewall")
    assert done.returncode == 0, done.stderr
    assert _plan(done.stdout) == {
        "updates": "do",
        "autoupgrade": "do",
        "swap": "do",
        "docker": "do",
        "operator": "do",
        "cloudflared": "do",
        "fail2ban": "do",
        "trim": "do",
        "ssh": "wait",
        "firewall": "wait",
    }
    assert "1 pending by the package lists" in done.stdout
    assert "dry run: nothing changed" in done.stdout
    assert "web console" in done.stdout  # the way back in, said before anything runs
    changing = [c for c in host.calls() if not READ_ONLY.match(c)]
    assert changing == []


@NEEDS_BASH
def test_optional_steps_are_left_out_unless_asked_for(host: Host) -> None:
    done = host.run("--dry-run")
    plan = _plan(done.stdout)
    assert "trim" not in plan and "firewall" not in plan and "token" not in plan
    assert "updates" not in _plan(host.run("--dry-run", "--no-updates").stdout)
    subset = host.run("--dry-run", "--only", "swap,firewall")
    assert list(_plan(subset.stdout)) == ["swap", "firewall"]


@NEEDS_BASH
def test_a_prepared_host_plans_no_change(host: Host) -> None:
    # The steps judged by commands; cloudflared and fail2ban compare files under /etc.
    (host.root / "opt-atrium").mkdir()
    steps = "updates,autoupgrade,swap,docker,operator,trim,ssh,firewall"
    done = host.run("--dry-run", "--only", steps, state="prepared")
    assert done.returncode == 0, done.stderr
    plan = _plan(done.stdout)
    assert plan.pop("updates") == "do"  # always refreshes the lists; reports 0 pending
    assert set(plan.values()) == {"ok"}, plan
    assert "0 pending by" in done.stdout


@NEEDS_BASH
def test_ssh_and_firewall_wait_for_a_root_key_login_then_may_run(host: Host) -> None:
    waiting = host.run("--dry-run", "--firewall", "--only", "ssh,firewall")
    assert _plan(waiting.stdout) == {"ssh": "wait", "firewall": "wait"}
    assert "no root login with a key from root's authorized_keys seen yet" in waiting.stdout
    seen = host.run("--dry-run", "--firewall", "--only", "ssh,firewall", key_login="root")
    assert _plan(seen.stdout) == {"ssh": "do", "firewall": "do"}
    vouched = host.run("--dry-run", "--only", "ssh,firewall", "--key-login-confirmed")
    assert _plan(vouched.stdout) == {"ssh": "do", "firewall": "do"}


@NEEDS_BASH
@pytest.mark.parametrize("login", ["operator", "console"])
def test_only_roots_own_key_confirms_the_guard(host: Host, login: str) -> None:
    """The operator has no sudo, and a provider console logs in with a temporary key."""
    done = host.run("--dry-run", "--only", "ssh,firewall", key_login=login)
    assert _plan(done.stdout) == {"ssh": "wait", "firewall": "wait"}
    assert "not the provider's web console" in done.stdout


@NEEDS_BASH
def test_the_guard_holds_without_a_root_key_even_when_vouched_for(host: Host) -> None:
    host.root_keys.unlink()
    done = host.run("--dry-run", "--only", "firewall", "--key-login-confirmed", key_login="root")
    assert _plan(done.stdout) == {"firewall": "wait"}
    assert "root has no authorized SSH key" in done.stdout


def _ufw_calls(host: Host) -> list[str]:
    return [c for c in host.calls() if c.startswith("ufw ") and not c.startswith("ufw status")]


@NEEDS_BASH
def test_the_firewall_allows_ssh_before_it_denies_incoming(host: Host) -> None:
    done = host.run("--only", "firewall", "--unattended", key_login="root")
    assert done.returncode == 0, done.stdout + done.stderr
    assert _ufw_calls(host) == [
        "ufw allow 22/tcp comment ssh",
        "ufw default deny incoming",
        "ufw default allow outgoing",
        "ufw --force enable",
    ]


@NEEDS_BASH
@pytest.mark.parametrize(
    "where", [{"SSHD_PORT": "2222"}, {"SOCKET_PORT": "2222"}, {"LISTEN_PORT": "2222"}]
)
def test_the_firewall_refuses_when_ssh_is_on_another_port(
    host: Host, where: dict[str, str]
) -> None:
    done = host.run("--only", "firewall", "--unattended", key_login="root", **where)
    assert done.returncode == 1
    assert "not 22 only" in done.stdout + done.stderr
    assert _ufw_calls(host) == []


@NEEDS_BASH
def test_a_deferred_step_exits_3_and_says_how_to_finish(host: Host) -> None:
    done = host.run("--only", "firewall", "--unattended", "--log", str(host.root / "prep.log"))
    assert "flock -n 9" in host.calls()  # one run at a time
    assert done.returncode == 3, done.stderr
    assert "deferred: firewall" in done.stdout and "web console" in done.stdout
    assert not any(c.startswith("ufw ") and "status" not in c for c in host.calls())
    assert "deferred: firewall" in (host.root / "prep.log").read_text(encoding="utf-8")


@NEEDS_BASH
def test_the_tunnel_token_is_never_printed(host: Host) -> None:
    done = host.run("--dry-run", "--tunnel-token-stdin", stdin=SYNTHETIC_TOKEN + "\n")
    assert done.returncode == 0, done.stderr
    assert _plan(done.stdout)["token"] == "do"
    assert SYNTHETIC_TOKEN not in done.stdout + done.stderr
    assert not any(SYNTHETIC_TOKEN in c for c in host.calls())
    bad = host.run("--dry-run", "--tunnel-token-stdin", stdin="not a token\n")
    assert bad.returncode == 1 and "not shown" in bad.stderr
    assert "not a token" not in bad.stderr.replace("not a token (", "")


@pytest.mark.skipif(shutil.which("flock") is None, reason="util-linux flock (Linux)")
def test_a_second_run_waits_for_the_first_then_gives_up(host: Host) -> None:
    (host.bin / "flock").unlink()  # the real one
    lock = host.root / "prepare.lock"
    holder = subprocess.Popen(["flock", str(lock), "sleep", "5"])
    try:
        time.sleep(0.5)
        done = host.run("--only", "swap", "--unattended", PREPARE_LOCK_WAIT="1")
    finally:
        holder.wait()
    assert done.returncode == 1
    assert "another prepare-host.sh run still holds" in done.stderr


@NEEDS_BASH
@pytest.mark.parametrize(
    ("tunnel", "said"),
    [
        ("up", "cloudflared is connected"),
        ("exits", "cloudflared exits with it"),
        ("never", "outbound TCP and UDP port 7844"),
    ],
)
def test_the_token_step_waits_a_bounded_time_for_the_tunnel(
    host: Host, tunnel: str, said: str
) -> None:
    done = host.run(
        "--only",
        "token",
        "--tunnel-token-stdin",
        "--unattended",
        "--log",
        str(host.root / "prep.log"),
        stdin=SYNTHETIC_TOKEN + "\n",
        TUNNEL=tunnel,
        PREPARE_CF_ENV=str(host.root / "tunnel.env"),
    )
    assert done.returncode == (0 if tunnel == "up" else 1), done.stdout + done.stderr
    assert said in done.stdout + done.stderr
    assert "systemctl restart --no-block cloudflared" in host.calls()  # never blocks on it
    assert SYNTHETIC_TOKEN not in done.stdout + done.stderr
    assert (host.root / "tunnel.env").stat().st_mode & 0o777 == 0o600
    assert SYNTHETIC_TOKEN not in (host.root / "prep.log").read_text(encoding="utf-8")


@NEEDS_BASH
def test_refuses_another_release_and_bad_flags(host: Host) -> None:
    host.os_release.write_text('ID=ubuntu\nVERSION_ID="22.04"\n', encoding="utf-8")
    assert "Ubuntu 24.04" in host.run("--dry-run").stderr
    host.os_release.write_text(OS_RELEASE, encoding="utf-8")
    assert host.run("--operator", "root").returncode == 1
    assert host.run("--swap-size", "lots").returncode == 1
    assert host.run("--only", "everything").returncode == 1
    assert host.run("--frobnicate").returncode == 2


@NEEDS_BASH
def test_user_data_carries_the_script_and_the_flags_but_never_a_token(tmp_path: Path) -> None:
    done = subprocess.run(
        ["bash", str(PREPARE), "--user-data", "--trim-services", "--firewall"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    text = done.stdout
    assert text.startswith("#cloud-config\n")
    content = re.search(r"^    content: (\S+)$", text, flags=re.MULTILINE)
    assert content is not None
    assert base64.b64decode(content.group(1)) == PREPARE.read_bytes()
    runcmd = text.split("runcmd:\n", 1)[1]
    assert "/usr/local/sbin/atrium-prepare-host --unattended --trim-services --firewall" in runcmd
    assert "[ $rc -eq 3 ]" in runcmd  # waiting for the first key login is not a boot failure
    token_file = tmp_path / "token"
    token_file.write_text(SYNTHETIC_TOKEN, encoding="utf-8")
    refused = subprocess.run(
        ["bash", str(PREPARE), "--user-data", "--tunnel-token-file", str(token_file)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert refused.returncode == 1 and "metadata" in refused.stderr
    assert SYNTHETIC_TOKEN not in refused.stdout + refused.stderr
    vouched = subprocess.run(
        ["bash", str(PREPARE), "--user-data", "--firewall", "--key-login-confirmed"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert vouched.returncode == 1 and vouched.stdout == ""
    assert "nobody has logged in yet" in vouched.stderr


def test_the_host_files_keep_the_lock_out_and_secret_rules() -> None:
    text = PREPARE.read_text(encoding="utf-8")
    # The sshd drop-in sorts before cloud-init's, whose PasswordAuthentication would otherwise win.
    dropin = re.search(r'SSHD_DROPIN="/etc/ssh/sshd_config\.d/([^"]+)"', text)
    assert dropin is not None and dropin.group(1) < "50-cloud-init.conf"
    assert "PermitRootLogin prohibit-password" in text and "PasswordAuthentication no" in text
    # cloudflared reads the token from a root-only file, never from its command line.
    assert "EnvironmentFile=$CF_ENV" in text and "--token" not in text
    assert "ExecStart=/usr/bin/cloudflared --no-autoupdate tunnel run\n" in text
    # Trimming never stops the provider's monitoring agents.
    trim = re.search(r'TRIM_UNITS="([^"]+)"', text)
    assert trim is not None
    assert set(trim.group(1).split()) == {
        "multipathd.service",
        "multipathd.socket",
        "ModemManager.service",
        "udisks2.service",
    }
    # The firewall allows SSH and nothing else.
    assert re.findall(r"ufw allow (\S+)", text) == ["22/tcp"]


def _install_copy(*args: str, tmp_path: Path) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "ATRIUM_BACKUP_COPY_UNITS": str(tmp_path / "units")}
    return subprocess.run(
        ["bash", str(INSTALL_COPY), *args, "--dry-run"],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )


@NEEDS_BASH
def test_the_copy_timer_runs_the_shared_copy_script_daily(tmp_path: Path) -> None:
    done = _install_copy(
        "--remote",
        "offsite:atrium/sealed",
        "--rclone",
        "/usr/bin/rclone",
        "--data",
        "/var/lib/docker/volumes/atrium-data/_data",
        "--copy-at",
        "05:30",
        "--timezone",
        "America/Chicago",
        tmp_path=tmp_path,
    )
    assert done.returncode == 0, done.stderr
    out = done.stdout
    assert re.search(r"install -m 755 \S+/ops/deploy/linux/\.\./macos/copy-backups\.sh", out)
    assert (
        "ExecStart=/bin/bash /usr/local/lib/atrium/copy-backups.sh --data "
        "/var/lib/docker/volumes/atrium-data/_data --remote offsite:atrium/sealed "
        "--rclone /usr/bin/rclone\n"
    ) in out
    assert "Environment=HOME=/root" in out
    for wall in ("ProtectSystem=full", "PrivateTmp=true", "NoNewPrivileges=true"):
        assert f"\n{wall}\n" in out
    assert "OnCalendar=*-*-* 05:30:00 America/Chicago\nPersistent=true" in out
    assert "systemctl enable --now atrium-backup-copy.timer" in out
    assert not (tmp_path / "units").exists()  # a dry run writes nothing


def _data_with_config(tmp_path: Path, company: str) -> Path:
    data = tmp_path / "data"
    (data / "config").mkdir(parents=True)
    (data / "config" / "atrium.toml").write_text(company, encoding="utf-8")
    return data


@NEEDS_BASH
def test_the_copy_timer_runs_in_the_company_time_zone_after_the_backup(tmp_path: Path) -> None:
    data = _data_with_config(
        tmp_path,
        '[company]\nname = "Example Co"\ntimezone = "America/Chicago"   # IANA\n\n'
        '[backup]\ndaily_at = "04:00"\n',
    )
    base = ("--remote", "r:p", "--rclone", "/usr/bin/rclone", "--data", str(data))
    done = _install_copy(*base, "--copy-at", "04:30", tmp_path=tmp_path)
    assert done.returncode == 0, done.stderr
    assert "OnCalendar=*-*-* 04:30:00 America/Chicago\n" in done.stdout
    early = _install_copy(*base, "--copy-at", "04:00", tmp_path=tmp_path)
    assert early.returncode == 1 and "previous day's slot" in early.stderr
    utc = _install_copy(*base, "--timezone", "UTC", tmp_path=tmp_path)
    assert utc.returncode == 1 and "not the company time zone America/Chicago" in utc.stderr


@NEEDS_BASH
def test_the_copy_timer_needs_a_time_zone_when_there_is_no_config(tmp_path: Path) -> None:
    base = ("--remote", "r:p", "--rclone", "/usr/bin/rclone", "--data", str(tmp_path / "none"))
    done = _install_copy(*base, tmp_path=tmp_path)
    assert done.returncode == 1 and "give --timezone" in done.stderr
    given = _install_copy(*base, "--timezone", "America/Chicago", tmp_path=tmp_path)
    assert given.returncode == 0, given.stderr
    assert "OnCalendar=*-*-* 05:00:00 America/Chicago\n" in given.stdout  # after 03:30


@NEEDS_BASH
@pytest.mark.parametrize(
    "args",
    [
        ("--remote", "no colon"),
        ("--dest", "relative/dir"),
        ("--dest", "/has space"),
        ("--remote", "r:p", "--copy-at", "25:00"),
        ("--remote", "r:p", "--timezone", "Not A Zone"),
    ],
)
def test_the_copy_timer_refuses_values_a_unit_cannot_carry(
    args: tuple[str, ...], tmp_path: Path
) -> None:
    done = _install_copy(
        *args, "--data", "/srv/data", "--rclone", "/usr/bin/rclone", tmp_path=tmp_path
    )
    assert done.returncode == 1
    assert done.stderr.startswith("error: bad --")


@NEEDS_BASH
def test_the_copy_timer_can_be_removed(tmp_path: Path) -> None:
    done = _install_copy("--remove", tmp_path=tmp_path)
    assert done.returncode == 0, done.stderr
    assert "systemctl disable --now atrium-backup-copy.timer" in done.stdout
    assert "left as they are" in done.stdout


def _root_rig(tmp_path: Path) -> tuple[Path, Path, Path, dict[str, str]]:
    """A sealing data folder and a `PATH` on which `id` says root, `setpriv` logs its call and runs
    the command as is (the test cannot change users), and `rclone` logs and succeeds."""
    data = tmp_path / "data"
    backups = data / "backups"
    backups.mkdir(parents=True)
    (data / "config").mkdir()
    (data / "config" / "atrium.toml").write_text(
        f'[backup]\nrecipients = ["{SYNTHETIC_AGE_RECIPIENT}"]\n', encoding="utf-8"
    )
    (backups / "atrium-mon.tar.gz.age").write_bytes(b"age-encryption.org/v1 synthetic")
    (backups / "atrium-mon.json").write_text("{}", encoding="utf-8")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "calls.log"
    for name, body in {
        "id": "echo 0\n",
        "chown": 'echo "chown $*" >>"$CALLS"\n',
        "setpriv": 'echo "setpriv $*" >>"$CALLS"\n'
        'while [ "$1" != -- ]; do shift; done\nshift\nexec "$@"\n',
        "rclone": 'echo "rclone $1" >>"$CALLS"\n',
    }.items():
        (bin_dir / name).write_text("#!/bin/bash\n" + body, encoding="utf-8")
        (bin_dir / name).chmod(0o755)
    env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}", "CALLS": str(log)}
    return data, backups, log, env


def _copy_as_root(data: Path, env: dict[str, str], *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(COPY), "--data", str(data), *args],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )


@NEEDS_BASH
def test_run_as_root_the_status_file_is_written_as_the_owner_of_backups(tmp_path: Path) -> None:
    """The Linux timer runs copy-backups.sh as root; the app (the volume's owner) reads the file.
    Root never writes into backups/ itself — setpriv runs the write as the owner, no chown."""
    data, backups, log, env = _root_rig(tmp_path)
    done = _copy_as_root(data, env, "--remote", "offsite:sealed")
    assert done.returncode == 0, done.stderr
    owner = backups.stat()
    calls = log.read_text("utf-8")
    assert (
        f"setpriv --reuid={owner.st_uid} --regid={owner.st_gid} --clear-groups -- /bin/sh" in calls
    )
    assert "chown" not in calls
    assert (backups / "offsite-status.json").exists()
    assert sorted(p.name for p in backups.iterdir() if p.name.startswith("offsite")) == [
        "offsite-status.json"
    ]


@NEEDS_BASH
def test_a_root_run_follows_no_symlink_planted_in_backups(tmp_path: Path) -> None:
    """The app can plant symlinks in backups/: at the old temporary status name and at a slot name.
    Neither target is written, read into a copy or sent."""
    data, backups, _, env = _root_rig(tmp_path)
    victim = tmp_path / "host-file"
    victim.write_text("host secret", encoding="utf-8")
    (backups / "offsite-status.json.partial").symlink_to(victim)
    (backups / "atrium-tue.tar.gz.age").symlink_to(victim)
    (backups / "atrium-tue.json").symlink_to(victim)
    dest = tmp_path / "second-copy"
    done = _copy_as_root(data, env, "--remote", "offsite:sealed", "--dest", str(dest))
    assert done.returncode == 0, done.stderr
    assert victim.read_text("utf-8") == "host secret"
    assert sorted(p.name for p in dest.iterdir()) == ["atrium-mon.json", "atrium-mon.tar.gz.age"]
    assert "not a regular file" in done.stdout


@NEEDS_BASH
def test_a_root_run_without_setpriv_stops_before_touching_backups(tmp_path: Path) -> None:
    data, backups, _, env = _root_rig(tmp_path)
    (Path(env["PATH"].split(":")[0]) / "setpriv").unlink()
    tools = tmp_path / "tools"  # only what the script needs before the check — no setpriv
    tools.mkdir()
    for tool in ("dirname", "basename", "stat", "grep", "cut", "sed", "date", "cat", "head"):
        found = shutil.which(tool)
        assert found is not None
        (tools / tool).symlink_to(found)
    env["PATH"] = f"{env['PATH'].split(':')[0]}:{tools}"
    done = subprocess.run(
        [shutil.which("bash") or "bash", str(COPY), "--data", str(data), "--remote", "o:s"],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert done.returncode == 1
    assert "setpriv not found" in done.stderr
    assert not (backups / "offsite-status.json").exists()


@NEEDS_BASH
def test_malformed_values_in_the_previous_status_are_not_carried_over(tmp_path: Path) -> None:
    data, backups, _, env = _root_rig(tmp_path)
    (backups / "offsite-status.json").write_text(
        '{\n  "kind": "rclone",\n  "remote": "offsite:sealed",\n'
        '  "last_checked_at": "2026-01-01T00:00:00Z\\", \\"injected\\": \\"1",\n'
        '  "confirmed_backup_at": "not a time",\n  "remote_matches": true\n}\n',
        encoding="utf-8",
    )
    (Path(env["PATH"].split(":")[0]) / "rclone").write_text("#!/bin/bash\nexit 1\n", "utf-8")
    done = _copy_as_root(data, env, "--remote", "offsite:sealed")
    assert done.returncode == 1
    status = json.loads((backups / "offsite-status.json").read_text("utf-8"))
    assert status["last_checked_at"] is None and status["confirmed_backup_at"] is None
    assert status["error_code"] == "copy_failed" and "injected" not in status


@pytest.mark.skipif(shutil.which("shellcheck") is None, reason="shellcheck")
def test_the_linux_scripts_are_shellcheck_clean() -> None:
    done = subprocess.run(
        ["shellcheck", str(PREPARE), str(INSTALL_COPY)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stdout


def test_the_host_gets_a_docker_engine_atrium_ctl_accepts() -> None:
    prepared = re.search(r"^MIN_DOCKER=(\d+)", PREPARE.read_text("utf-8"), flags=re.MULTILINE)
    needed = re.search(
        r"^MIN_ENGINE=(\d+)",
        (REPO / "ops/deploy/atrium-ctl").read_text("utf-8"),
        flags=re.MULTILINE,
    )
    assert prepared is not None and needed is not None
    assert int(prepared.group(1)) >= int(needed.group(1))
