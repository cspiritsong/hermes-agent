#!/usr/bin/env python3
"""A shortage outside the container. A systemd slice with a 2 GB cap stands for the host; the Hermes
container (no systemd, no limit of its own) and another container that takes the memory both run in it.

  host.py ARM RUN
"""
import json
import pathlib
import subprocess
import sys
import time

HERE = pathlib.Path(__file__).resolve().parent
RUNS = HERE.parent / "runs"
SLICE = "p175697h.slice"
NAME, OTHER = "p175697-host", "p175697-host-other"
KEY = "not-a-real-key-" + "x" * 20
CONFIG = """\
model:
  provider: custom
  base_url: http://127.0.0.1:18999/v1
  default: fake-model
  context_length: 128000
approvals:
  mode: off
telemetry:
  shared_metrics:
    enabled: false
    send: false
    offer_version: 1
"""


def sh(*cmd, check=True, timeout=600, data=None):
    done = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, input=data)
    if check and done.returncode:
        sys.exit(f"FAILED: {' '.join(cmd)[:200]}\n{done.stderr[-1500:]}")
    return done.stdout


def inside(*args, check=False, timeout=900):
    return sh("podman", "exec", NAME, "/usr/local/bin/python3", *args, check=check, timeout=timeout).strip()


def healthy():
    return '"ok": true' in inside("/opt/p/client.py", "health", timeout=180)


def gateway_pid():
    rows = [line.split(None, 2) for line in sh("podman", "top", NAME, "hpid,rss,args").splitlines()[1:]]
    found = [(int(r[1]) if r[1].isdigit() else 0, int(r[0])) for r in rows if len(r) == 3 and "gateway run" in r[2]]
    return max(found)[1] if found else None


def kernels():
    script = ("for p in /proc/[0-9]*; do c=$(tr '\\0' ' ' <$p/cmdline 2>/dev/null); case \"$c\" in "
              "*hermes_kernel_runne[r].py*) echo \"${p#/proc/} $(cat $p/oom_score_adj)\";; esac; done")
    return [line.split() for line in sh("podman", "exec", NAME, "sh", "-c", script, check=False).splitlines()]


def events():
    group = sh("systemctl", "--user", "show", "-P", "ControlGroup", SLICE).strip()
    text = pathlib.Path(f"/sys/fs/cgroup{group}/memory.events").read_text()
    return int(dict(line.split() for line in text.splitlines())["oom_kill"])


def main():
    arm, number = sys.argv[1], sys.argv[2]
    RUNS.mkdir(exist_ok=True)
    sh("systemctl", "--user", "set-property", "--runtime", SLICE, "MemoryMax=2G", "MemorySwapMax=0", "CPUWeight=idle")
    sh("podman", "rm", "-f", "-v", NAME, OTHER, check=False)
    mount = f"{HERE}:/opt/p:ro"
    try:
        sh("podman", "create", "--name", NAME, "--cgroup-parent", SLICE, "--memory-swap", "-1",
           "--security-opt", "label=disable", "--network", "none", "-v", mount, "-e", "API_SERVER_ENABLED=true",
           "-e", "API_SERVER_KEY=" + KEY, "-e", "OPENAI_API_KEY=" + KEY,
           f"localhost/p175697-plain:{arm}", "gateway", "run")
        config = HERE.parent / "tmp" / "host-config.yaml"
        config.parent.mkdir(exist_ok=True)
        config.write_text(CONFIG)
        sh("podman", "cp", str(config), f"{NAME}:/opt/data/config.yaml")
        sh("podman", "start", NAME)
        sh("podman", "exec", "-d", "-u", "root", NAME, "/usr/local/bin/python3", "-S", "-E", "/opt/p/provider.py")
        end = time.time() + 900
        while not healthy():
            if time.time() > end:
                sys.exit("INVALID: the gateway did not start")
            time.sleep(3)
        time.sleep(15)
        replies = json.loads(inside("/opt/p/drive.py", "cells", "4").splitlines()[-1])
        before_pid, before_kernels, kills = gateway_pid(), kernels(), events()
        started = sh("podman", "inspect", "-f", "{{.State.StartedAt}}", NAME)
        sh("podman", "run", "-d", "--name", OTHER, "--cgroup-parent", SLICE, "--security-opt", "label=disable",
           "--network", "none", "-v", mount, "--entrypoint", "/usr/local/bin/python3",
           "localhost/p175697-plain:M", "/opt/p/other.py", "1700", "2")
        end = time.time() + 600
        while events() == kills and time.time() < end:
            time.sleep(1)
        time.sleep(30)
        running = sh("podman", "inspect", "-f", "{{.State.Running}} {{.State.StartedAt}}", NAME, check=False)
        left = {k[0] for k in kernels()}
        result = {
            "scenario": "H", "arm": arm, "run": int(number), "valid": events() > kills and len(before_kernels) == 4,
            "cell_replies": sum(r["ok"] for r in replies), "kernel_scores": sorted({int(k[1]) for k in before_kernels}),
            "container_survived": running.startswith("true") and started.strip() in running,
            "gateway_survived": bool(before_pid) and gateway_pid() == before_pid,
            "kernels_lost": len(before_kernels) - len(left), "oom_kills": events() - kills,
            "answers_after": healthy(),
        }
        (RUNS / f"h-{arm}-{number}.json").write_text(json.dumps(result, indent=1))
        print("RESULT", json.dumps(result), flush=True)
    finally:
        sh("podman", "rm", "-f", "-v", NAME, OTHER, check=False)
        sh("systemctl", "--user", "revert", SLICE, check=False)


main()
