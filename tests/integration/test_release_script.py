"""deploy/hai-lab/release.sh, run for real with stand-ins for Docker, the network and the disk."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[2]
SCRIPT = ROOT / "deploy" / "hai-lab" / "release.sh"
IMAGE = "ghcr.io/hai-research-labs/finsight-llm"

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="runs on the Linux server only")

# $LAB/registry/<tag> holds the commit of a published image, $LAB/bad the commits that never
# become healthy; $LAB/calls lists what was asked of Docker.
DOCKER = """#!/usr/bin/env bash
echo "$*" >> "$LAB/calls"
case "$1 $2" in
  "pull -q") [ -f "$LAB/registry/${3##*:}" ] ;;
  "image inspect") echo "FINSIGHT_GIT_SHA=$(cat "$LAB/registry/${5##*:}")" ;;
  "inspect -f")
    var=FINSIGHT_IMAGE; [ "$4" = finsight-staging ] && var=FINSIGHT_STAGING_IMAGE
    sha=$(sed -n "s/^$var=.*://p" "$LAB/server/.env")
    if grep -qx "$sha" "$LAB/bad"; then echo starting; else echo healthy; fi ;;
  "compose ps") echo "$4" ;;
  "compose run") [ ! -f "$LAB/invalid" ] ;;
esac
"""
CURL = """#!/usr/bin/env bash
[ ! -f "$LAB/offline" ] || exit 22
url=$2; name=${url##*/}; rest=${url#*finwren/}
echo "$name of ${rest%%/*}" > "$4"
"""


class Server:
    def __init__(self, root: Path) -> None:
        self.root, self.dir = root, root / "server"
        for name in ("server", "registry", "bin", "docker/volumes/qdrant"):
            (root / name).mkdir(parents=True)
        (root / "bad").touch()
        (root / "calls").touch()
        (root / "journald.conf").touch()  # the log limit is already set
        text = SCRIPT.read_text("utf-8")
        for real, here in {
            "/home/ubuntu/hai-lab": "server",
            "/etc/systemd/journald.conf.d/finsight.conf": "journald.conf",
            "/var/lib/docker": "docker",
            "/var/lib/containerd": "docker",
            "/var/log": "server",
        }.items():
            assert real in text, f"release.sh no longer uses {real}: adapt this test"
            text = text.replace(real, str(root / here))
        assert not re.search(r"(?<!\S)/(etc/(?!caddy)|var/|home/)", text.split("set -euo", 1)[1])
        (root / "release.sh").write_text(text, "utf-8")
        fakes = {
            "docker": DOCKER,
            "curl": CURL,
            "sleep": "#!/bin/sh\n",
            "df": '#!/bin/sh\nprintf "Use%%\\n $(cat "$LAB/disk" || echo 40)%%\\n"\n',
        }
        for name, body in fakes.items():
            (root / "bin" / name).write_text(body, "utf-8")
            (root / "bin" / name).chmod(0o755)
        self.write("compose.yml", "compose.yml of aaa\n")
        self.write("Caddyfile", "Caddyfile of aaa\n")
        self.write(".env", f"FINSIGHT_IMAGE={IMAGE}:aaa\nFINSIGHT_STAGING_IMAGE={IMAGE}:aaa\n")
        self.publish(live="aaa", staging="aaa")

    def write(self, name: str, text: str) -> None:
        (self.dir / name).write_text(text, "utf-8")

    def read(self, name: str) -> str:
        return (self.dir / name).read_text("utf-8")

    def publish(self, **tags: str) -> None:
        for tag, sha in tags.items():
            (self.root / "registry" / tag).write_text(sha, "utf-8")

    def run(self, *args: str) -> subprocess.CompletedProcess[str]:
        (self.root / "calls").write_text("", "utf-8")
        env = {
            **os.environ,
            "LAB": str(self.root),
            "PATH": f"{self.root / 'bin'}:{os.environ['PATH']}",
        }
        command = ["bash", str(self.root / "release.sh"), *args]
        return subprocess.run(command, env=env, capture_output=True, text=True, timeout=60)

    @property
    def calls(self) -> list[str]:
        return (self.root / "calls").read_text("utf-8").splitlines()

    @property
    def started(self) -> list[str]:
        return [c for c in self.calls if c.startswith("compose up")]

    def serving(self) -> tuple[str, str]:
        """The commits of the live site and of staging."""
        env = dict(line.split("=", 1) for line in self.read(".env").splitlines())
        images = env["FINSIGHT_IMAGE"], env["FINSIGHT_STAGING_IMAGE"]
        return images[0].rsplit(":", 1)[1], images[1].rsplit(":", 1)[1]

    def config(self) -> str:
        return self.read("compose.yml") + self.read("Caddyfile")


@pytest.fixture
def server(tmp_path: Path) -> Server:
    return Server(tmp_path)


def test_nothing_new_changes_nothing(server: Server) -> None:
    assert server.run().returncode == 0
    assert server.started == [] and server.serving() == ("aaa", "aaa")


def test_a_merge_changes_staging_only(server: Server) -> None:
    server.publish(staging="bbb")
    assert server.run().returncode == 0
    assert server.serving() == ("aaa", "bbb")
    assert server.started == ["compose up -d finsight-staging"]
    assert "of aaa" in server.config()  # the server's own files change with a live release


def test_a_broken_merge_is_taken_back_once_and_live_is_untouched(server: Server) -> None:
    (server.root / "bad").write_text("bbb\n", "utf-8")
    server.publish(staging="bbb")
    server.run()
    assert server.serving() == ("aaa", "aaa")
    server.run()
    assert server.started == []  # not tried again every two minutes
    server.publish(staging="ccc")
    server.run()
    assert server.serving() == ("aaa", "ccc")


def test_a_release_changes_live_with_its_own_configuration(server: Server) -> None:
    server.publish(live="bbb")
    assert server.run().returncode == 0
    assert server.serving()[0] == "bbb"
    assert server.config() == "compose.yml of bbb\nCaddyfile of bbb\n"
    assert server.read("release.sh") == "release.sh of bbb\n"  # updated last
    assert "image prune -af" in server.calls


def test_a_broken_release_is_rolled_back_with_its_configuration(server: Server) -> None:
    (server.root / "bad").write_text("bbb\n", "utf-8")
    server.publish(live="bbb")
    assert server.run().returncode == 1
    assert server.serving()[0] == "aaa"
    assert server.config() == "compose.yml of aaa\nCaddyfile of aaa\n"
    assert server.run().returncode == 0 and server.started == []


def test_an_invalid_web_server_file_stops_the_release_before_the_switch(server: Server) -> None:
    (server.root / "invalid").touch()
    server.publish(live="bbb")
    assert server.run().returncode == 1
    assert server.serving()[0] == "aaa" and server.started == []
    assert "of bbb" not in server.config()


def test_a_failed_download_is_tried_again(server: Server) -> None:
    (server.root / "offline").touch()
    server.publish(live="bbb")
    assert server.run().returncode != 0
    assert server.serving()[0] == "aaa" and "of bbb" not in server.config()
    (server.root / "offline").unlink()
    assert server.run().returncode == 0 and server.serving()[0] == "bbb"


def test_a_manual_rollback_stays_until_the_next_version(server: Server) -> None:
    server.publish(live="bbb")
    server.run()
    assert server.run("rollback").returncode == 0
    assert server.serving()[0] == "aaa" and "of aaa" in server.config()
    server.run()
    assert server.serving()[0] == "aaa"  # :live still points at bbb
    server.publish(live="ccc")
    server.run()
    assert server.serving()[0] == "ccc"


def test_a_rollback_without_an_earlier_release_says_so(server: Server) -> None:
    done = server.run("rollback")
    assert done.returncode == 1 and "no previous release" in done.stdout


def test_a_full_disk_is_cleaned_before_a_download(server: Server) -> None:
    (server.root / "disk").write_text("91", "utf-8")
    server.run()
    order = [c.split(":")[0] for c in server.calls]
    assert order.index("image prune -af") < order.index(f"pull -q {IMAGE}")


def test_what_uses_the_disk_is_written_down_on_the_server_only(server: Server) -> None:
    server.run()
    report = json.loads((server.dir / ".disk.json").read_text("utf-8"))
    assert {"images", "container logs", "volume qdrant"} <= set(report["mb"])
    assert not any("disk.json" in call for call in server.calls)  # no site can show it


@pytest.mark.parametrize(
    ("health", "code", "says"),
    [
        ('{"status": "ok", "disk_ok": true}', 0, ""),
        ('{"status": "ok", "disk_ok": false}', 1, "::error::The server's disk is over 85% full"),
        ('{"status": "ok", "disk_used_pct": 85}', 0, ""),  # a release from before
        ('{"status": "ok", "disk_used_pct": 86}', 1, "::error::"),
        ('{"status": "ok"}', 0, "::warning::"),
        ("", 22, ""),  # the site is down
    ],
)
def test_the_watch_warns_before_the_disk_is_full(
    tmp_path: Path, health: str, code: int, says: str
) -> None:
    """The step of .github/workflows/watch.yml, run for real with a stand-in for the site."""
    text = (ROOT / ".github/workflows/watch.yml").read_text("utf-8")
    script = textwrap.dedent(text.split("        run: |\n", 1)[1])
    curl = tmp_path / "curl"
    reply = f"printf '%s' '{health}'" if health else "exit 22"
    curl.write_text(f"#!/bin/sh\n{reply}\n", "utf-8")
    curl.chmod(0o755)
    env = {"PATH": f"{tmp_path}:{os.environ['PATH']}", "URL": "https://example.com"}
    run = subprocess.run(["bash", "-e", "-c", script], env=env, capture_output=True, text=True)
    assert run.returncode == code
    assert says in run.stdout if says else "::" not in run.stdout


def test_two_releases_never_run_together(server: Server) -> None:
    server.publish(live="bbb")
    lock = server.dir / ".release.lock"
    with subprocess.Popen(
        ["flock", str(lock), "bash", "-c", "echo held; read"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    ) as holder:
        assert holder.stdout is not None and holder.stdout.readline()
        assert server.run().returncode == 0 and server.calls == []
        holder.communicate("\n")
    server.run()
    assert server.serving()[0] == "bbb"


def test_the_model_server_keeps_no_old_prompts_in_memory() -> None:
    """Its default is up to 8 GB, more than the server has: it was stopped for lack of memory."""
    services = (SCRIPT.parent / "compose.yml").read_text("utf-8").split("\n  llama:\n")[1]
    command = services.split("command:")[1].split("healthcheck:")[0]
    assert "--cache-ram 0" in command


def test_a_developers_computer_runs_what_the_server_runs() -> None:
    """compose.local.yml and compose.gpu.yml only add to compose.yml, so a test there counts."""
    server, local, card = (
        (SCRIPT.parent / name).read_text("utf-8")
        for name in ("compose.yml", "compose.local.yml", "compose.gpu.yml")
    )
    build = re.search(r"llama\.cpp:server-(b\d+)", server)
    assert build and re.search(rf"llama\.cpp:server-cuda\d+-{build[1]}\n", card)
    assert "command:" not in local + card  # the model and its settings are those of the server
    assert '"127.0.0.1:7860:7860"' in local  # not open to the network
    # The file with the contact address and the keys never gets into the repository.
    assert "finsight.env" in (SCRIPT.parents[2] / ".gitignore").read_text("utf-8").split()
