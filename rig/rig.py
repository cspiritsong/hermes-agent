#!/usr/bin/env python3
"""Real systemd scenarios, on the podman host. systemd is PID 1 of a 2 GB container with no swap; the
gateway service is installed by `hermes gateway install --system`; "another program" is another service.

  rig.py prep ARM     install the service once, start it, save the machine as localhost/p175697-ready:ARM
  rig.py s ARM RUN    gateway service, idle execute_code kernels, another service takes the memory
  rig.py t ARM RUN    the CLI in a user scope with an idle execute_code kernel, then the same
  rig.py j ARM RUN    memory cap on the gateway unit, a job inside the unit takes the memory
ARM is M (main), O (old PR head) or N (current PR head).
"""
import json
import pathlib
import subprocess
import sys
import time

HERE = pathlib.Path(__file__).resolve().parent
RUNS = HERE.parent / "runs"
NAME = "p175697-sysd"
SERVICE = "hermes-gateway.service"  # the installer's own name replaces this
KEY = "not-a-real-key-" + "x" * 20
HERMES = "/opt/hermes/.venv/bin/hermes"
CONFIG = """\
model:
  provider: custom
  base_url: http://127.0.0.1:18999/v1
  default: fake-model
  context_length: 128000
approvals:
  mode: off
  single_query_mode: approve
telemetry:
  shared_metrics:
    enabled: false
    send: false
    offer_version: 1
"""
ENV = f"API_SERVER_ENABLED=true\nAPI_SERVER_HOST=127.0.0.1\nAPI_SERVER_KEY={KEY}\nOPENAI_API_KEY={KEY}\n"
CELL = ("x = bytearray(b'z') * (30 * 1024 * 1024); import os; "
        "print('KERNEL', os.getpid(), open('/proc/self/oom_score_adj').read().strip())")
USER_ENV = ("export HOME=$(getent passwd hermes | cut -d: -f6) HERMES_HOME=/opt/data XDG_RUNTIME_DIR=/run/user/$(id -u) "
            "DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/$(id -u)/bus; cd /opt/data; ")
T0 = time.time()


def note(text):
    print(f"[{time.time() - T0:6.0f} s] {text}", flush=True)


def sh(*cmd, check=True, timeout=900, data=None):
    try:
        done = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, input=data)
    except subprocess.TimeoutExpired:
        if check:
            raise
        return ""  # a slow host is "no answer yet", never a result
    if check and done.returncode:
        sys.exit(f"FAILED: {' '.join(cmd)[:200]}\n{done.stdout[-1500:]}\n{done.stderr[-1500:]}")
    return done.stdout


def root(script, check=True, timeout=900):
    return sh("podman", "exec", "-u", "root", NAME, "bash", "-c", script, check=check, timeout=timeout)


def user(script, check=True, timeout=900):
    """Run as the hermes user with its user bus, as in a login of that user."""
    return sh("podman", "exec", "-u", "hermes", NAME, "bash", "-c", USER_ENV + script, check=check, timeout=timeout)


def drive(*args, timeout=900):
    words = " ".join("'" + a.replace("'", "'\\''") + "'" for a in args)
    out = user(f"/usr/local/bin/python3 /opt/p/drive.py {words}", check=False, timeout=timeout).strip()
    return json.loads(out.splitlines()[-1]) if out else None


def healthy():
    return '"ok": true' in user("/usr/local/bin/python3 /opt/p/client.py health", check=False, timeout=180)


def wait_for(what, seconds, label):
    end = time.time() + seconds
    while time.time() < end:
        value = what()
        if value:
            return value
        time.sleep(3)
    note(f"TIMEOUT waiting for {label}")
    return None


def oom_kills():
    text = root("cat /sys/fs/cgroup/memory.events", check=False)
    return int(dict(line.split() for line in text.splitlines()).get("oom_kill", 0))


def unit(name=None, as_user=False):
    name = name or SERVICE
    ask = user if as_user else root
    out = ask(f"systemctl {'--user ' if as_user else ''}show {name} -p MainPID -p NRestarts -p Result -p ActiveState "
              "-p OOMPolicy -p ControlGroup -p MemoryMax", check=False)
    return dict(line.split("=", 1) for line in out.splitlines() if "=" in line)


def processes(cgroup):
    """pid, score, RSS in MB and the end of the command line of every process in a unit."""
    script = (f"for p in $(cat /sys/fs/cgroup{cgroup}/cgroup.procs 2>/dev/null); do "
              "echo \"$p $(cat /proc/$p/oom_score_adj) $(awk '/VmRSS/{print int($2/1024)}' /proc/$p/status) "
              "$(tr '\\0' ' ' </proc/$p/cmdline | tail -c 90)\"; done")
    rows = []
    for line in root(script, check=False).splitlines():
        parts = line.split(None, 3)
        if len(parts) == 4:
            rows.append({"pid": int(parts[0]), "score": int(parts[1]), "rss": int(parts[2]), "cmd": parts[3].strip()})
    return rows


def boot(image, *options):
    sh("podman", "rm", "-f", "-v", NAME, check=False)
    sh("podman", "run", "-d", "--name", NAME, "--systemd=always", "--cgroup-parent", "p175697.slice",
       "--memory", "2g", "--memory-swap", "2g", "--cpus", "2", "--network", "none", "--image-volume", "ignore",
       *options, "--entrypoint", "/sbin/init", image)
    wait_for(lambda: root("systemctl is-system-running", check=False).strip() in ("running", "degraded"),
             600, "systemd")
    note("systemd is up")


def provider():
    root("systemd-run --quiet --unit=p175697-provider /usr/local/bin/python3 -S -E /opt/p/provider.py")


def linger():
    """A user bus for the hermes user, as after an interactive login on a server."""
    root("loginctl enable-linger hermes")
    wait_for(lambda: "bus" in root("ls /run/user/$(id -u hermes)/ 2>/dev/null", check=False), 300, "user bus")


def find_service():
    global SERVICE
    found = root("ls /etc/systemd/system/ | grep -E '^hermes-gateway.*[.]service$'", check=False).split()
    if not found:
        sys.exit("INVALID: the installer wrote no unit")
    SERVICE = found[0]


def wait_gateway():
    if not wait_for(healthy, 900, "gateway health"):
        print(root(f"systemctl status {SERVICE}; journalctl -u {SERVICE} --no-pager -n 40", check=False))
        sys.exit("INVALID: the gateway did not start")
    note("the gateway answers")


def prep(arm):
    boot(f"localhost/p175697-sysd:{arm}")
    root("mkdir -p /opt/p /opt/data")
    for name in ("provider.py", "client.py", "drive.py", "other.py"):
        sh("podman", "cp", str(HERE / name), f"{NAME}:/opt/p/{name}")
    for target, text in (("config.yaml", CONFIG), (".env", ENV)):
        sh("podman", "exec", "-i", "-u", "root", NAME, "bash", "-c", f"cat > /opt/data/{target}", data=text)
    root("chown -R hermes:hermes /opt/data && chmod -R a+rX /opt/p")
    # The product's own command for a systemd machine or container: a system service.
    out = root(f"yes n 2>/dev/null | HERMES_HOME=/opt/data timeout 800 {HERMES} gateway install --system "
               "--run-as-user hermes 2>&1; true")
    print(out[-1500:])
    find_service()
    note(f"installed {SERVICE}")
    # The install ran as root and left install state in the home that only root may write.
    root("chown -R hermes:hermes /opt/data")
    root(f"systemctl reset-failed {SERVICE}; systemctl restart {SERVICE}")
    provider()
    wait_gateway()
    cell = drive("cells", "1")
    note(f"first cell: {cell and cell[0]['text'][:160]}")
    root(f"systemctl stop {SERVICE}; systemctl stop p175697-provider")
    sh("podman", "commit", "-q", NAME, f"localhost/p175697-ready:{arm}", timeout=1800)
    note("saved")


def ready(arm):
    boot(f"localhost/p175697-ready:{arm}")
    find_service()
    provider()


def take_memory(before, megabytes=1700):
    root(f"systemd-run --quiet --unit=p175697-other -p MemorySwapMax=0 /usr/local/bin/python3 /opt/p/other.py {megabytes}")
    killed = wait_for(lambda: oom_kills() > before, 900, "an OOM kill")
    note("OOM kill seen" if killed else "no OOM kill")
    time.sleep(45)
    return bool(killed)


def journal(since):
    out = root(f"journalctl --since @{since} --no-pager -o cat | grep -iE 'oom|UNCLEAN' | tail -12", check=False)
    return [line[:220] for line in out.splitlines()]


def same_process(before, after):
    return bool(before.get("MainPID")) and (after.get("MainPID"), after.get("NRestarts")) == (
        before.get("MainPID"), before.get("NRestarts"))


def scenario_s(arm):
    since = int(time.time()) - 5
    ready(arm)
    wait_gateway()
    replies = drive("cells", "4") or []
    before = unit()
    procs = processes(before["ControlGroup"])
    kernels = [p for p in procs if "kernel_runner" in p["cmd"]]
    note(f"kernels: {[k['score'] for k in kernels]}")
    kills = oom_kills()
    killed = take_memory(kills)
    after = unit()
    alive = {p["pid"] for p in processes(after.get("ControlGroup") or before["ControlGroup"])}
    survived = same_process(before, after)
    again = drive("one", "after", "Step. RUN[[echo still-here]]") if healthy() else None
    return {
        "valid": killed and len(kernels) == 4, "cell_replies": sum(r["ok"] for r in replies),
        "first_reply": replies and replies[0]["text"][:160], "processes_before": procs,
        "kernel_scores": [k["score"] for k in kernels], "gateway_survived": survived, "before": before,
        "after": after, "kernels_still_alive": sum(k["pid"] in alive for k in kernels),
        "turn_after": bool(again and again["ok"]), "oom_kills": oom_kills() - kills, "journal": journal(since),
        "unit_file": root(f"systemctl cat {SERVICE}", check=False),
    }


def scenario_t(arm):
    """A user with no installed service: the CLI starts its own gateway, which stays in the terminal's scope."""
    since = int(time.time()) - 5
    ready(arm)
    root(f"systemctl disable --now {SERVICE}")  # this run is about a terminal, not the service
    linger()
    # A home with no service unit (the unit's name depends on the home).
    root("mkdir -p /opt/tab && cp /opt/data/config.yaml /opt/data/.env /opt/tab/ && chown -R hermes:hermes /opt/tab")
    tab_env = USER_ENV + "export HERMES_HOME=/opt/tab; "
    message = f"Step. RUNPY[[{CELL}]] WAIT[[150]]"
    sh("podman", "exec", "-d", "-u", "hermes", NAME, "bash", "-c",
       tab_env + f"systemd-run --user --scope --unit=p175697-tab -- {HERMES} chat -q {json.dumps(message)} "
       "> /opt/data/tab.log 2>&1; echo \"exit=$?\" >> /opt/data/tab.log")

    def kernel_up():
        state = unit("p175697-tab.scope", as_user=True)
        procs = processes(state["ControlGroup"]) if state.get("ControlGroup") else []
        return (state, procs) if any("kernel_runner" in p["cmd"] for p in procs) else None

    up = wait_for(kernel_up, 600, "the CLI kernel")
    if not up:
        print(user("tail -30 /opt/data/tab.log", check=False))
        return {"valid": False, "log_tail": user("tail -30 /opt/data/tab.log", check=False)[-900:]}
    time.sleep(10)  # let the cell end; the CLI then waits for the model
    state, procs = kernel_up() or up
    note(f"tab kernel: {[p['score'] for p in procs if 'kernel_runner' in p['cmd']]}")
    kills = oom_kills()
    killed = take_memory(kills)
    after = unit("p175697-tab.scope", as_user=True)
    alive = processes(state["ControlGroup"])
    tab_alive = {p["pid"] for p in procs if "kernel_runner" not in p["cmd"]} & {p["pid"] for p in alive}
    log = wait_for(lambda: (lambda t: t if "exit=" in t else None)(user("cat /opt/data/tab.log", check=False)),
                   600, "the CLI to end") or user("cat /opt/data/tab.log", check=False)
    return {
        "valid": killed, "processes_before": procs, "processes_after": alive,
        "kernel_scores": [p["score"] for p in procs if "kernel_runner" in p["cmd"]],
        "cli_survived": bool(tab_alive), "cli_gave_final_answer": "FINAL" in log and "exit=0" in log,
        "log_tail": log[-900:], "before": state, "after": after, "oom_kills": oom_kills() - kills,
        "journal": journal(since),
    }


def scenario_j(arm):
    since = int(time.time()) - 5
    ready(arm)
    wait_gateway()
    root(f"systemctl set-property --runtime {SERVICE} MemoryMax=900M MemorySwapMax=0")
    before = unit()
    kills = oom_kills()
    reply = drive("one", "job", "Step. RUNPY[[b = [bytearray(b'z') * (10 * 1024 * 1024) for _ in range(130)]; print('DONE')]]")
    killed = wait_for(lambda: oom_kills() > kills, 300, "an OOM kill")
    time.sleep(45)
    after = unit()
    return {
        "valid": bool(killed), "reply_ok": bool(reply and reply["ok"]), "reply": reply and reply["text"][:200],
        "gateway_survived": same_process(before, after), "before": before, "after": after,
        "oom_kills": oom_kills() - kills, "journal": journal(since),
    }


def main():
    kind, arm = sys.argv[1], sys.argv[2]
    RUNS.mkdir(exist_ok=True)
    try:
        if kind == "prep":
            return prep(arm)
        number = sys.argv[3]
        result = {"scenario": kind.upper(), "arm": arm, "run": int(number)}
        result.update({"s": scenario_s, "t": scenario_t, "j": scenario_j}[kind](arm))
    finally:
        sh("podman", "rm", "-f", "-v", NAME, check=False)
    (RUNS / f"{kind}-{arm}-{number}.json").write_text(json.dumps(result, indent=1))
    print("RESULT", json.dumps({k: v for k, v in result.items()
                                if k in ("scenario", "arm", "run", "valid", "gateway_survived", "cli_survived",
                                         "cli_gave_final_answer", "kernel_scores", "turn_after", "oom_kills",
                                         "cell_replies", "kernels_still_alive", "reply_ok")}), flush=True)


main()
