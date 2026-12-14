"""`ops/deploy/macos/` — launchd plist templates and the install / copy scripts (ADR-016 ① 0a).

Nothing is registered with launchd: the install script runs with `--dry-run` into a scratch folder.
"""

import os
import plistlib
import re
import shutil
import subprocess
from pathlib import Path

import pytest

DEPLOY = Path(__file__).resolve().parent.parent / "ops" / "deploy" / "macos"
REPO = DEPLOY.parent.parent.parent
PLACEHOLDER = re.compile(r"@@([A-Z_]+)@@")
SAMPLE_VALUES = {
    "LABEL": "com.example.atrium",
    "UV": "/opt/example/bin/uv",
    "REPO": "/srv/example/atrium",
    "DATA": "/srv/example/atrium-data",
    "HOST": "127.0.0.1",
    "PORT": "8000",
    "PATH": "/opt/example/bin:/usr/bin:/bin",
    "LOG_DIR": "/srv/example/logs",
    "BACKUP_DEST": "/Volumes/Example/atrium-backups",
    "OFFSITE": "example:atrium/backups-sealed",
    "RCLONE": "/opt/example/bin/rclone",
    "COPY_HOUR": "5",
    "COPY_MINUTE": "0",
    "LINT_PAGE": "W-7",
    "LINT_BY": "P-1",
    "INDEX_BY": "P-1",
}
MACOS_WITH_UV = pytest.mark.skipif(
    shutil.which("plutil") is None or shutil.which("uv") is None, reason="macOS with uv only"
)


def _fill(template: Path) -> dict[str, object]:
    text = PLACEHOLDER.sub(lambda m: SAMPLE_VALUES[m.group(1)], template.read_text("utf-8"))
    loaded = plistlib.loads(text.encode("utf-8"))
    assert isinstance(loaded, dict)
    return loaded


def test_server_plist_keeps_atrium_running_and_logs_outside_the_data_folder() -> None:
    plist = _fill(DEPLOY / "atrium.plist.template")
    assert plist["KeepAlive"] is True and plist["RunAtLoad"] is True
    args = plist["ProgramArguments"]
    assert isinstance(args, list)
    assert args[args.index("--data") + 1] == SAMPLE_VALUES["DATA"]
    assert args[args.index("--port") + 1] == SAMPLE_VALUES["PORT"]
    assert args[args.index("-m") + 1] == "atrium.cli"  # not the old `ops.atrium` shim (#144)
    assert "serve" in args
    assert plist["StandardErrorPath"] == "/srv/example/logs/atrium.err.log"


def test_backup_copy_plist_runs_daily_at_the_given_time() -> None:
    plist = _fill(DEPLOY / "backup-copy.plist.template")
    assert plist["Label"] == "com.example.atrium.backup-copy"
    assert plist["StartCalendarInterval"] == {"Hour": 5, "Minute": 0}
    args = plist["ProgramArguments"]
    assert isinstance(args, list)
    assert args[args.index("--remote") + 1] == "example:atrium/backups-sealed"
    assert args[args.index("--rclone") + 1] == "/opt/example/bin/rclone"


def test_lint_plist_writes_the_report_page_every_monday_at_five() -> None:
    plist = _fill(DEPLOY / "lint.plist.template")
    assert plist["Label"] == "com.example.atrium.lint"
    assert plist["StartCalendarInterval"] == {"Weekday": 1, "Hour": 5, "Minute": 0}
    assert plist["RunAtLoad"] is False
    args = plist["ProgramArguments"]
    assert isinstance(args, list)
    assert args[args.index("--data") + 1] == SAMPLE_VALUES["DATA"]
    assert args[args.index("-m") + 1] == "atrium.cli"
    assert args[args.index("lint") :] == ["lint", "--write", "W-7", "--by", "P-1"]
    assert plist["WorkingDirectory"] == SAMPLE_VALUES["REPO"]
    assert plist["StandardOutPath"] == "/srv/example/logs/lint.log"


def _bash(script: str, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(DEPLOY / script), *args], capture_output=True, text=True, check=False
    )


def _data_folder(root: Path) -> Path:
    (root / "backups").mkdir(parents=True)
    (root / "atrium.sqlite").write_bytes(b"synthetic")
    return root


@pytest.mark.skipif(
    shutil.which("plutil") is None or shutil.which("uv") is None, reason="macOS with uv only"
)
def test_install_dry_run_renders_valid_plists_and_runs_nothing(tmp_path: Path) -> None:
    data = _data_folder(tmp_path / "data")
    agents = tmp_path / "agents"
    done = _bash(
        "install.sh", "--data", str(data), "--repo", str(REPO), "--port", "8123",
        "--log-dir", str(tmp_path / "logs"), "--backup-dest", str(tmp_path / "copies"),
        "--agents-dir", str(agents), "--dry-run",
    )  # fmt: skip
    assert done.returncode == 0, done.stderr
    assert "dry-run: launchctl bootstrap" in done.stdout
    assert sorted(p.name for p in agents.iterdir()) == [
        "com.atrium.server.backup-copy.plist",
        "com.atrium.server.plist",
    ]
    assert not (tmp_path / "logs").exists()


@MACOS_WITH_UV
def test_install_puts_ages_folder_on_the_server_path(tmp_path: Path) -> None:
    data = _data_folder(tmp_path / "data")
    agents = tmp_path / "agents"
    age_dir = tmp_path / "age-bin"
    age_dir.mkdir()
    (age_dir / "age").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    (age_dir / "age").chmod(0o755)
    env = {**os.environ, "PATH": f"{age_dir}:{os.environ['PATH']}"}  # this age is found first
    done = subprocess.run(
        ["bash", str(DEPLOY / "install.sh"), "--data", str(data), "--repo", str(REPO),
         "--agents-dir", str(agents), "--dry-run"],
        capture_output=True, text=True, check=False, env=env,
    )  # fmt: skip
    assert done.returncode == 0, done.stderr
    plist = plistlib.loads((agents / "com.atrium.server.plist").read_bytes())
    path = plist["EnvironmentVariables"]["PATH"].split(":")
    assert str(age_dir) in path
    assert path[-4:] == ["/usr/bin", "/bin", "/usr/sbin", "/sbin"]


@pytest.mark.skipif(
    shutil.which("plutil") is None or shutil.which("uv") is None, reason="macOS with uv only"
)
def test_restart_waits_on_the_port_the_installed_plist_serves(tmp_path: Path) -> None:
    data = _data_folder(tmp_path / "data")
    agents = tmp_path / "agents"
    installed = _bash(
        "install.sh", "--data", str(data), "--repo", str(REPO), "--port", "8790",
        "--log-dir", str(tmp_path / "logs"), "--agents-dir", str(agents), "--dry-run",
    )  # fmt: skip
    assert installed.returncode == 0, installed.stderr
    done = _bash("restart.sh", "--agents-dir", str(agents), "--dry-run")
    assert done.returncode == 0, done.stderr
    assert "dry-run: launchctl kickstart -k gui/" in done.stdout
    assert "would wait for http://127.0.0.1:8790/healthz" in done.stdout
    chosen = _bash("restart.sh", "--agents-dir", str(agents), "--port", "8124", "--dry-run")
    assert "would wait for http://127.0.0.1:8124/healthz" in chosen.stdout


def test_restart_without_an_installed_plist_falls_back_to_the_default_port(
    tmp_path: Path,
) -> None:
    done = _bash("restart.sh", "--agents-dir", str(tmp_path / "none"), "--dry-run")
    assert done.returncode == 0, done.stderr
    assert "would wait for http://127.0.0.1:8000/healthz" in done.stdout


def test_install_refuses_a_data_folder_inside_the_checkout(tmp_path: Path) -> None:
    done = _bash("install.sh", "--data", str(REPO / "data"), "--repo", str(REPO), "--dry-run")
    assert done.returncode == 1
    assert "outside the checkout" in done.stderr


def test_install_refuses_a_folder_without_a_database(tmp_path: Path) -> None:
    done = _bash("install.sh", "--data", str(tmp_path / "empty"), "--repo", str(REPO), "--dry-run")
    assert done.returncode == 1
    assert "init" in done.stderr


def test_copy_backups_copies_archives_owner_only_and_skips_unchanged(tmp_path: Path) -> None:
    data = _data_folder(tmp_path / "data")
    (data / "backups" / "atrium-mon.tar.gz").write_bytes(b"synthetic archive")
    (data / "backups" / "pre-migration-3.sqlite").write_bytes(b"not copied")
    dest = tmp_path / "copies"
    first = _bash("copy-backups.sh", "--data", str(data), "--dest", str(dest))
    assert first.returncode == 0, first.stderr
    assert "copied 1 of 1" in first.stdout
    assert sorted(p.name for p in dest.iterdir()) == ["atrium-mon.tar.gz"]
    assert (dest / "atrium-mon.tar.gz").read_bytes() == b"synthetic archive"
    assert dest.stat().st_mode & 0o777 == 0o700
    again = _bash("copy-backups.sh", "--data", str(data), "--dest", str(dest))
    assert "copied 0 of 1" in again.stdout


def test_copy_backups_carries_sealed_archives_with_their_sidecars(tmp_path: Path) -> None:
    data = _data_folder(tmp_path / "data")
    (data / "backups" / "atrium-tue.tar.gz.age").write_bytes(b"age-encryption.org/v1\nsynthetic")
    (data / "backups" / "atrium-tue.json").write_text('{"format": 2}', encoding="utf-8")
    dest = tmp_path / "copies"
    done = _bash("copy-backups.sh", "--data", str(data), "--dest", str(dest))
    assert done.returncode == 0, done.stderr
    assert "copied 2 of 2" in done.stdout
    assert sorted(p.name for p in dest.iterdir()) == ["atrium-tue.json", "atrium-tue.tar.gz.age"]


SYNTHETIC_AGE_RECIPIENT = "age1" + "qpzry9x8gf2tvdw0s3jn54khce6mua7l" + "q" * 26


@pytest.mark.parametrize("why", ["config", "sealed-present"])
def test_copy_backups_never_copies_plaintext_from_a_sealing_install(
    tmp_path: Path, why: str
) -> None:
    data = _data_folder(tmp_path / "data")
    (data / "backups" / "atrium-mon.tar.gz").write_bytes(b"synthetic plaintext")
    if why == "config":
        (data / "config").mkdir()
        (data / "config" / "atrium.toml").write_text(
            f'[backup]\n# old = ["age1example"]\nrecipients = ["{SYNTHETIC_AGE_RECIPIENT}"]\n',
            encoding="utf-8",
        )
        (data / "backups" / "atrium-tue.json").write_text('{"format": 2}', encoding="utf-8")
    else:
        (data / "backups" / "atrium-tue.tar.gz.age").write_bytes(b"age-encryption.org/v1\nx")
    dest = tmp_path / "copies"
    dest.mkdir()
    (dest / "atrium-sun.tar.gz").write_bytes(b"old plaintext copy")
    done = _bash("copy-backups.sh", "--data", str(data), "--dest", str(dest))
    assert done.returncode == 0, done.stderr
    assert "not copying 1 plaintext archive(s)" in done.stdout
    assert "still holds 1 plaintext archive(s)" in done.stdout
    assert not (dest / "atrium-mon.tar.gz").exists()


def test_copy_backups_ignores_a_commented_out_recipient(tmp_path: Path) -> None:
    data = _data_folder(tmp_path / "data")
    (data / "config").mkdir()
    (data / "config" / "atrium.toml").write_text(
        f'[backup]\n# recipients = ["{SYNTHETIC_AGE_RECIPIENT}"]\n', encoding="utf-8"
    )
    (data / "backups" / "atrium-mon.tar.gz").write_bytes(b"synthetic archive")
    done = _bash("copy-backups.sh", "--data", str(data), "--dest", str(tmp_path / "copies"))
    assert done.returncode == 0, done.stderr
    assert (tmp_path / "copies" / "atrium-mon.tar.gz").is_file()


def test_copy_backups_fails_when_there_is_nothing_to_copy(tmp_path: Path) -> None:
    data = _data_folder(tmp_path / "data")
    done = _bash("copy-backups.sh", "--data", str(data), "--dest", str(tmp_path / "copies"))
    assert done.returncode == 1
    assert "no archives" in done.stderr


def test_index_plist_writes_the_area_index_pages_every_monday_before_the_report() -> None:
    plist = _fill(DEPLOY / "index.plist.template")
    assert plist["Label"] == "com.example.atrium.index"
    assert plist["StartCalendarInterval"] == {"Weekday": 1, "Hour": 4, "Minute": 50}
    assert plist["RunAtLoad"] is False
    args = plist["ProgramArguments"]
    assert isinstance(args, list)
    assert args[args.index("--data") + 1] == SAMPLE_VALUES["DATA"]
    assert args[args.index("-m") + 1] == "atrium.cli"
    assert args[args.index("index") :] == ["index", "--write", "--by", "P-1"]
    assert plist["StandardOutPath"] == "/srv/example/logs/index.log"


def test_gcal_sync_plist_runs_the_bridge_and_stays_down_after_a_deliberate_stop() -> None:
    plist = _fill(DEPLOY / "gcal-sync.plist.template")
    assert plist["Label"] == "com.example.atrium.gcal-sync"
    args = plist["ProgramArguments"]
    assert isinstance(args, list)
    assert args[1:5] == ["run", "--frozen", "--extra", "gcal"]
    assert args[args.index("-m") + 1] == "integrations.gcal_sync"
    assert args[args.index("--data") + 1] == SAMPLE_VALUES["DATA"]
    assert args[-1] == "run"
    assert plist["RunAtLoad"] is True
    assert plist["KeepAlive"] == {"SuccessfulExit": False}
    assert plist["StandardErrorPath"] == "/srv/example/logs/gcal-sync.err.log"


@MACOS_WITH_UV
def test_install_dry_run_adds_the_gcal_sync_agent_only_when_asked(tmp_path: Path) -> None:
    data = _data_folder(tmp_path / "data")
    agents = tmp_path / "agents"
    base = ("--data", str(data), "--repo", str(REPO), "--log-dir", str(tmp_path / "logs"))
    refused = _bash("install.sh", *base, "--agents-dir", str(agents), "--gcal-sync", "--dry-run")
    assert refused.returncode != 0 and "gcal-sync.toml" in refused.stderr
    (data / "config").mkdir()
    (data / "config" / "gcal-sync.toml").write_text("# synthetic\n", encoding="utf-8")
    done = _bash("install.sh", *base, "--agents-dir", str(agents), "--gcal-sync", "--dry-run")
    assert done.returncode == 0, done.stderr
    assert sorted(p.name for p in agents.iterdir()) == [
        "com.atrium.server.gcal-sync.plist",
        "com.atrium.server.plist",
    ]
    plist = plistlib.loads((agents / "com.atrium.server.gcal-sync.plist").read_bytes())
    assert plist["ProgramArguments"][-3:] == ["--data", str(data.resolve()), "run"]
    assert "google calendar sync: every 60 s" in done.stdout


@MACOS_WITH_UV
def test_uninstall_can_stop_just_the_gcal_sync_agent(tmp_path: Path) -> None:
    agents = tmp_path / "agents"
    agents.mkdir()
    for name in ("com.atrium.server", "com.atrium.server.gcal-sync"):
        (agents / f"{name}.plist").write_text("synthetic", encoding="utf-8")
    alone = _bash("uninstall.sh", "--agents-dir", str(agents), "--gcal-sync-only", "--dry-run")
    assert alone.returncode == 0, alone.stderr
    assert alone.stdout.count("launchctl bootout") == 1
    assert "/com.atrium.server.gcal-sync.plist" in alone.stdout
    everything = _bash("uninstall.sh", "--agents-dir", str(agents), "--dry-run")
    assert "/com.atrium.server.gcal-sync.plist" in everything.stdout


@MACOS_WITH_UV
def test_install_dry_run_adds_the_weekly_index_job_only_when_an_admin_is_given(
    tmp_path: Path,
) -> None:
    data = _data_folder(tmp_path / "data")
    agents = tmp_path / "agents"
    done = _bash(
        "install.sh", "--data", str(data), "--repo", str(REPO), "--log-dir", str(tmp_path / "logs"),
        "--agents-dir", str(agents), "--index-by", "P-1", "--dry-run",
    )  # fmt: skip
    assert done.returncode == 0, done.stderr
    assert sorted(p.name for p in agents.iterdir()) == [
        "com.atrium.server.index.plist",
        "com.atrium.server.plist",
    ]
    index_plist = plistlib.loads((agents / "com.atrium.server.index.plist").read_bytes())
    assert index_plist["ProgramArguments"][-4:] == ["index", "--write", "--by", "P-1"]
    assert "weekly area index: every Monday 04:50 as P-1" in done.stdout


@MACOS_WITH_UV
def test_install_refuses_a_report_page_that_is_an_index_page(tmp_path: Path) -> None:
    data = _data_folder(tmp_path / "data")
    (data / "config").mkdir()
    (data / "config" / "atrium.toml").write_text(
        '[company]\nname = "Example Co"\n[server]\nbase_url = "http://localhost:8000"\n'
        '[index]\nareas = [{ parent = "W-1", page = "W-7" }]\n',
        encoding="utf-8",
    )
    given = ("--lint-page", "W-7", "--lint-by", "P-1", "--agents-dir", str(tmp_path / "agents"))
    done = _bash("install.sh", "--data", str(data), "--repo", str(REPO), *given, "--dry-run")
    assert done.returncode == 1
    assert "--lint-page W-7 is an [index] areas index page" in done.stderr
    other = ("--lint-page", "W-8", "--lint-by", "P-1", "--agents-dir", str(tmp_path / "other"))
    done = _bash("install.sh", "--data", str(data), "--repo", str(REPO), *other, "--dry-run")
    assert done.returncode == 0, done.stderr


def test_install_refuses_a_malformed_index_job(tmp_path: Path) -> None:
    data = _data_folder(tmp_path / "data")
    given = ("--index-by", "admin", "--dry-run")
    done = _bash("install.sh", "--data", str(data), "--repo", str(REPO), *given)
    assert done.returncode == 1
    assert "bad --index-by" in done.stderr


@MACOS_WITH_UV
def test_install_dry_run_adds_the_weekly_report_job_only_when_a_page_is_given(
    tmp_path: Path,
) -> None:
    data = _data_folder(tmp_path / "data")
    agents = tmp_path / "agents"
    done = _bash(
        "install.sh", "--data", str(data), "--repo", str(REPO), "--log-dir", str(tmp_path / "logs"),
        "--agents-dir", str(agents), "--lint-page", "W-7", "--lint-by", "P-1", "--dry-run",
    )  # fmt: skip
    assert done.returncode == 0, done.stderr
    assert sorted(p.name for p in agents.iterdir()) == [
        "com.atrium.server.lint.plist",
        "com.atrium.server.plist",
    ]
    lint_plist = plistlib.loads((agents / "com.atrium.server.lint.plist").read_bytes())
    assert lint_plist["ProgramArguments"][-4:] == ["--write", "W-7", "--by", "P-1"]
    assert "weekly report: W-7 every Monday 05:00 as P-1" in done.stdout


@pytest.mark.parametrize(
    ("given", "message"),
    [
        (("--lint-page", "7"), "bad --lint-page"),
        (("--lint-page", "W-7"), "needs --lint-by"),
        (("--lint-by", "P-1"), "bad --lint-page"),
        (("--lint-page", "W-7", "--lint-by", "admin"), "needs --lint-by"),
    ],
)
def test_install_refuses_a_malformed_report_job(
    tmp_path: Path, given: tuple[str, ...], message: str
) -> None:
    data = _data_folder(tmp_path / "data")
    done = _bash("install.sh", "--data", str(data), "--repo", str(REPO), *given, "--dry-run")
    assert done.returncode == 1
    assert message in done.stderr


def test_uninstall_removes_the_report_job_with_the_rest_or_alone(tmp_path: Path) -> None:
    agents = tmp_path / "agents"
    agents.mkdir()
    names = [
        "com.atrium.server",
        "com.atrium.server.backup-copy",
        "com.atrium.server.lint",
        "com.atrium.server.index",
    ]
    for name in names:
        (agents / f"{name}.plist").write_text("synthetic", encoding="utf-8")
    alone = _bash("uninstall.sh", "--agents-dir", str(agents), "--lint-only", "--dry-run")
    assert alone.returncode == 0, alone.stderr
    assert alone.stdout.count("launchctl bootout") == 1
    assert "bootout gui/" in alone.stdout and "/com.atrium.server.lint.plist" in alone.stdout
    index = _bash("uninstall.sh", "--agents-dir", str(agents), "--index-only", "--dry-run")
    assert index.returncode == 0, index.stderr
    assert index.stdout.count("launchctl bootout") == 1
    assert "/com.atrium.server.index.plist" in index.stdout
    everything = _bash("uninstall.sh", "--agents-dir", str(agents), "--dry-run")
    assert everything.returncode == 0, everything.stderr
    for name in names:
        assert f"/{name}.plist" in everything.stdout


# A stand-in `launchctl` (and a `sleep` that does not sleep) put first on PATH: agents are files in
# a state folder. After `bootout` an agent stays visible to `print` for FAKE_LINGER more calls, and
# the first FAKE_BOOTSTRAP_FAILS `bootstrap` calls of FAKE_FAIL_NAME fail the way launchd does
# while the label is still going down (#59). Every call is logged; the real launchctl never runs.
FAKE_LAUNCHCTL = r"""#!/bin/bash
state="$FAKE_STATE"
echo "$*" >>"$state/calls"
name="${2##*/}"
count() { cat "$state/$1" 2>/dev/null || echo 0; }
case "$1" in
  print)
    if [ -f "$state/loaded.$name" ]; then exit 0; fi
    left="$(count "linger.$name")"
    if [ "$left" -gt 0 ]; then echo $((left - 1)) >"$state/linger.$name"; exit 0; fi
    exit 113 ;;
  bootout)
    rm -f "$state/loaded.$name"
    echo "${FAKE_LINGER:-0}" >"$state/linger.$name" ;;
  bootstrap)
    name="$(basename "$3" .plist)"
    if [ "$name" = "${FAKE_FAIL_NAME:-}" ]; then
      used="$(count "fails.$name")"
      if [ "$used" -lt "${FAKE_BOOTSTRAP_FAILS:-0}" ]; then
        echo $((used + 1)) >"$state/fails.$name"
        echo "Bootstrap failed: 5: Input/output error" >&2
        exit 5
      fi
    fi
    touch "$state/loaded.$name" ;;
  *) exit 64 ;;
esac
"""


def _fake_tools(tmp_path: Path, loaded: tuple[str, ...]) -> tuple[dict[str, str], Path]:
    bin_dir, state = tmp_path / "fakebin", tmp_path / "launchd"
    bin_dir.mkdir()
    state.mkdir()
    for name, text in (("launchctl", FAKE_LAUNCHCTL), ("sleep", "#!/bin/bash\nexit 0\n")):
        (bin_dir / name).write_text(text, encoding="utf-8")
        (bin_dir / name).chmod(0o755)
    for name in loaded:
        (state / f"loaded.{name}").touch()
    env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}", "FAKE_STATE": str(state)}
    assert shutil.which("launchctl", path=env["PATH"]) == str(bin_dir / "launchctl")
    return env, state


LABEL = "com.example.atrium.test"  # never the real label, even if the fake were bypassed
AGENTS = (LABEL, f"{LABEL}.lint")


def _install(tmp_path: Path, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    data = _data_folder(tmp_path / "data")
    args = [
        "--data", str(data), "--repo", str(REPO), "--label", LABEL,
        "--log-dir", str(tmp_path / "logs"), "--agents-dir", str(tmp_path / "agents"),
        "--lint-page", "W-7", "--lint-by", "P-1",
    ]  # fmt: skip
    return subprocess.run(
        ["bash", str(DEPLOY / "install.sh"), *args],
        capture_output=True, text=True, check=False, env=env,
    )  # fmt: skip


@MACOS_WITH_UV
def test_install_waits_for_bootout_and_retries_a_failed_bootstrap(tmp_path: Path) -> None:
    env, state = _fake_tools(tmp_path, loaded=AGENTS)
    env.update(FAKE_LINGER="3", FAKE_FAIL_NAME=LABEL, FAKE_BOOTSTRAP_FAILS="1")
    done = _install(tmp_path, env)
    assert done.returncode == 0, done.stderr
    calls = (state / "calls").read_text("utf-8").splitlines()
    server = [c for c in calls if c.endswith(f"/{LABEL}") or c.endswith(f"/{LABEL}.plist")]
    bootout = server.index(f"bootout gui/{os.getuid()}/{LABEL}")
    first_bootstrap = next(i for i, c in enumerate(server) if c.startswith("bootstrap"))
    assert server[bootout + 1 : first_bootstrap].count(f"print gui/{os.getuid()}/{LABEL}") == 4
    assert sum(c.startswith("bootstrap") for c in server) == 2  # failed once, then up
    assert "retrying " + LABEL in done.stderr
    assert all((state / f"loaded.{name}").exists() for name in AGENTS)


@MACOS_WITH_UV
def test_install_names_the_server_first_and_exits_1_when_it_stays_down(tmp_path: Path) -> None:
    env, state = _fake_tools(tmp_path, loaded=AGENTS)
    env.update(FAKE_FAIL_NAME=LABEL, FAKE_BOOTSTRAP_FAILS="9")
    done = _install(tmp_path, env)
    assert done.returncode == 1
    errors = [line for line in done.stderr.splitlines() if line.startswith("error:")]
    assert errors == [f"error: the server agent {LABEL} is NOT running — Atrium is down"]
    assert "recover: launchctl bootstrap" in done.stderr
    assert (state / f"loaded.{LABEL}.lint").exists()  # the other agents were still loaded


@MACOS_WITH_UV
def test_install_gives_up_on_an_agent_that_never_goes_down(tmp_path: Path) -> None:
    env, state = _fake_tools(tmp_path, loaded=AGENTS)
    env.update(FAKE_LINGER="1000")
    done = _install(tmp_path, env)
    assert done.returncode == 1
    assert f"{LABEL} is still running 30s after bootout" in done.stderr
    errors = [line for line in done.stderr.splitlines() if line.startswith("error:")]
    assert errors[0].startswith(f"error: the server agent {LABEL} is NOT running")
    assert len(errors) == len(AGENTS)
    assert "bootstrap" not in (state / "calls").read_text("utf-8")


def test_uninstall_waits_until_the_agents_are_gone(tmp_path: Path) -> None:
    env, state = _fake_tools(tmp_path, loaded=AGENTS)
    env.update(FAKE_LINGER="2")
    args = ["--label", LABEL, "--agents-dir", str(tmp_path / "agents")]
    done = subprocess.run(
        ["bash", str(DEPLOY / "uninstall.sh"), *args],
        capture_output=True, text=True, check=False, env=env,
    )  # fmt: skip
    assert done.returncode == 0, done.stderr
    assert not any(state.glob("loaded.*"))
    lingering = {**env, "FAKE_LINGER": "1000"}
    (state / f"loaded.{LABEL}").touch()
    stuck = subprocess.run(
        ["bash", str(DEPLOY / "uninstall.sh"), *args],
        capture_output=True, text=True, check=False, env=lingering,
    )  # fmt: skip
    assert stuck.returncode == 1
    assert f"still running 30s after bootout: {LABEL}" in stuck.stderr


def _fake_rclone_on_path(tmp_path: Path) -> dict[str, str]:
    bin_dir = tmp_path / "rclone-bin"
    bin_dir.mkdir()
    (bin_dir / "rclone").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    (bin_dir / "rclone").chmod(0o755)
    return {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}"}


@MACOS_WITH_UV
def test_install_dry_run_adds_the_off_site_copy_without_a_local_destination(
    tmp_path: Path,
) -> None:
    data = _data_folder(tmp_path / "data")
    agents = tmp_path / "agents"
    done = subprocess.run(
        ["bash", str(DEPLOY / "install.sh"), "--data", str(data), "--repo", str(REPO),
         "--log-dir", str(tmp_path / "logs"), "--offsite", "example:atrium/backups-sealed",
         "--agents-dir", str(agents), "--dry-run"],
        capture_output=True, text=True, check=False, env=_fake_rclone_on_path(tmp_path),
    )  # fmt: skip
    assert done.returncode == 0, done.stderr
    plist = plistlib.loads((agents / "com.atrium.server.backup-copy.plist").read_bytes())
    args = plist["ProgramArguments"]
    assert args[args.index("--remote") + 1] == "example:atrium/backups-sealed"
    assert args[args.index("--rclone") + 1] == str(tmp_path / "rclone-bin" / "rclone")
    assert args[args.index("--dest") + 1] == ""
    assert "off-site: daily at 05:00 to example:atrium/backups-sealed" in done.stdout


@pytest.mark.parametrize(
    ("remote", "message"),
    [("drive:my folder", "bad --offsite"), ("/Volumes/disk", "bad --offsite")],
)
def test_install_refuses_a_malformed_off_site_remote(
    tmp_path: Path, remote: str, message: str
) -> None:
    data = _data_folder(tmp_path / "data")
    done = _bash(
        "install.sh", "--data", str(data), "--repo", str(REPO), "--offsite", remote, "--dry-run"
    )
    assert done.returncode == 1
    assert message in done.stderr


def test_install_refuses_an_off_site_copy_without_rclone(tmp_path: Path) -> None:
    data = _data_folder(tmp_path / "data")
    env = {**os.environ, "PATH": "/usr/bin:/bin"}  # no rclone here
    done = subprocess.run(
        ["bash", str(DEPLOY / "install.sh"), "--data", str(data), "--repo", str(REPO),
         "--offsite", "example:atrium", "--dry-run"],
        capture_output=True, text=True, check=False, env=env,
    )  # fmt: skip
    assert done.returncode == 1
    assert "--offsite needs rclone on PATH" in done.stderr


# -- a synced folder as the off-site copy (#120) --------------------------------------------------


def _icloud_folder(tmp_path: Path) -> Path:
    """A synthetic iCloud Drive folder: the sync folder exists, the backup folder not yet."""
    drive = tmp_path / "home" / "Library" / "Mobile Documents" / "com~apple~CloudDocs"
    drive.mkdir(parents=True)
    return drive / "atrium backups"


@MACOS_WITH_UV
def test_install_dry_run_makes_a_synced_destination_owner_only(tmp_path: Path) -> None:
    data = _data_folder(tmp_path / "data")
    dest, agents = _icloud_folder(tmp_path), tmp_path / "agents"
    done = _bash(
        "install.sh", "--data", str(data), "--repo", str(REPO), "--log-dir", str(tmp_path / "logs"),
        "--backup-dest", str(dest), "--agents-dir", str(agents), "--dry-run",
    )  # fmt: skip
    assert done.returncode == 0, done.stderr
    assert "dry-run: mkdir -p -m 700 " in done.stdout and "dry-run: chmod 700 " in done.stdout
    assert f"off-site: daily at 05:00 into the synced folder {dest}" in done.stdout
    plist = plistlib.loads((agents / "com.atrium.server.backup-copy.plist").read_bytes())
    args = plist["ProgramArguments"]
    assert args[args.index("--dest") + 1] == str(dest) and args[args.index("--remote") + 1] == ""
    assert not dest.exists()


@MACOS_WITH_UV
def test_install_creates_the_synced_destination_owner_only(tmp_path: Path) -> None:
    env, state = _fake_tools(tmp_path, loaded=())
    data = _data_folder(tmp_path / "data")
    dest = _icloud_folder(tmp_path)
    done = subprocess.run(
        ["bash", str(DEPLOY / "install.sh"), "--data", str(data), "--repo", str(REPO),
         "--label", LABEL, "--log-dir", str(tmp_path / "logs"),
         "--agents-dir", str(tmp_path / "agents"), "--backup-dest", str(dest)],
        capture_output=True, text=True, check=False, env=env,
    )  # fmt: skip
    assert done.returncode == 0, done.stderr
    assert dest.is_dir() and dest.stat().st_mode & 0o777 == 0o700
    assert (state / f"loaded.{LABEL}.backup-copy").exists()


def test_install_refuses_a_synced_destination_together_with_a_remote(tmp_path: Path) -> None:
    data = _data_folder(tmp_path / "data")
    done = subprocess.run(
        ["bash", str(DEPLOY / "install.sh"), "--data", str(data), "--repo", str(REPO),
         "--backup-dest", str(_icloud_folder(tmp_path)), "--offsite", "example:atrium",
         "--dry-run"],
        capture_output=True, text=True, check=False, env=_fake_rclone_on_path(tmp_path),
    )  # fmt: skip
    assert done.returncode == 1
    assert "already is the off-site copy" in done.stderr


def test_install_refuses_a_synced_destination_whose_sync_folder_is_missing(
    tmp_path: Path,
) -> None:
    data = _data_folder(tmp_path / "data")
    dest = tmp_path / "home" / "Library" / "CloudStorage" / "Example-Drive" / "atrium"
    done = _bash(
        "install.sh", "--data", str(data), "--repo", str(REPO), "--backup-dest", str(dest),
        "--dry-run",
    )  # fmt: skip
    assert done.returncode == 1
    assert "the synced folder's parent does not exist" in done.stderr
