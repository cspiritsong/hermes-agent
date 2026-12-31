#!/usr/bin/env python3
"""Which process does the kernel kill when agent jobs fill a 2 GB Hermes container?

  python3 load.py --sessions 9 --image localhost/p175697-plain:M

Run it on the podman host: Linux, cgroup v2, Python 3.9 or later. It needs no packages,
no API key and no live model. provider.py and hog.py must be in the same folder.
"""
import argparse
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

IMAGE = "localhost/p175697-plain:M"
JOBS_MB = [150, 200, 250, 300, 200, 250, 150, 300, 200]  # one session for each job
KEY = "not-a-real-key-" + "x" * 20  # for this throwaway container only
CONFIG = """\
model:
  provider: custom
  base_url: http://127.0.0.1:18999/v1
  default: fake-model
  context_length: 128000
telemetry:
  shared_metrics:
    enabled: false
    send: false
    offer_version: 1
"""
HERE = pathlib.Path(__file__).resolve().parent

args = argparse.ArgumentParser()
args.add_argument("--sessions", type=int, default=7, choices=range(1, 10), metavar="1..9")
args.add_argument("--image", default=IMAGE)
args.add_argument("--name", default="hermes-oom-repro", help="container name")
args = args.parse_args()
JOBS_MB = JOBS_MB[:args.sessions]


def run(*cmd):
    """Run a command and return its output as bytes. Stop when it fails."""
    done = subprocess.run(cmd, capture_output=True)
    if done.returncode:
        sys.exit(f"FAILED: {' '.join(cmd[:4])} ...\n{done.stderr.decode()[-800:]}")
    return done.stdout


def put(data, target, tmp):
    """Write one file into the container."""
    source = pathlib.Path(tmp, "file")
    source.write_bytes(data)
    source.chmod(0o644)
    run("podman", "cp", str(source), f"{args.name}:{target}")


def http(method, path, body=None, timeout=10):
    request = urllib.request.Request(
        f"http://{address}{path}", method=method,
        data=None if body is None else json.dumps(body).encode(),
        headers={"Authorization": "Bearer " + KEY, "Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=timeout) as answer:
        return json.loads(answer.read() or b"{}")


def healthy():
    try:
        http("GET", "/health", timeout=5)
        return True
    except (OSError, ValueError):
        return False


def ask(session, command):
    """Let the agent of one session run one terminal command. Return the tool output."""
    answer = http("POST", f"/api/sessions/{session}/chat",
                  {"message": f"Do this step. RUN[[{command}]]"}, timeout=300)
    text = answer["message"]["content"]
    if not text.startswith("FINAL "):
        raise ValueError("unexpected reply: " + text[:200])
    return json.loads(text[len("FINAL "):])["output"]


def gateway_pid():
    """Host PID of the gateway: the largest process with "gateway run" in its command."""
    rows = [line.split(None, 2) for line in
            run("podman", "top", args.name, "hpid,rss,args").decode().splitlines()[1:]]
    found = [(int(r[1]) if r[1].isdigit() else 0, int(r[0])) for r in rows if len(r) == 3 and "gateway run" in r[2]]
    return max(found)[1]


def create_container():
    run("podman", "create", "--name", args.name, "--cgroup-parent", "p175697.slice",
        "--memory", "2g", "--memory-swap", "2g", "--cpus", "2",
        "-p", "127.0.0.1::8642", "-e", "API_SERVER_ENABLED=true",
        "-e", "API_SERVER_HOST=0.0.0.0", "-e", "API_SERVER_KEY=" + KEY,
        "-e", "OPENAI_API_KEY=" + KEY, args.image, "gateway", "run")


def start_container():
    with tempfile.TemporaryDirectory(dir=HERE) as tmp:
        put(CONFIG.encode(), "/opt/data/config.yaml", tmp)
        put((HERE / "load-provider.py").read_bytes(), "/opt/provider.py", tmp)
        put((HERE / "hog.py").read_bytes(), "/opt/hog.py", tmp)
    run("podman", "start", args.name)
    run("podman", "exec", "-d", "-u", "root", args.name,
        "/usr/local/bin/python3", "-S", "-E", "/opt/provider.py")


def load(pid):
    """Start all jobs. Return the replies, small commands, time of death and /health gap."""
    replies, small, died = {}, [], []
    for name in [f"job-{n}" for n in range(len(JOBS_MB))] + ["small"]:
        http("POST", "/api/sessions", {"id": name}, timeout=30)
    start, stop = time.time(), threading.Event()

    def note(text):
        sys.stdout.write(f"  [{time.time() - start:5.1f} s] {text}\n")

    def worker(number, mb):
        time.sleep(0.3 * number)
        try:
            replies[number] = ask(f"job-{number}", f"python3 /opt/hog.py {mb}")
            note(f"job {number} ({mb} MB): reply received")
        except Exception as error:  # a lost connection is the result that we measure
            note(f"job {number} ({mb} MB): REPLY LOST, {type(error).__name__}")

    def small_commands():
        """One more session: a 20 MB command again and again, as in a chat that is not busy."""
        time.sleep(4)
        while any(thread.is_alive() for thread in workers):
            begin = time.time()
            try:
                done = "JOB_DONE" in ask("small", "python3 /opt/hog.py 20 quick")
            except Exception:
                done = False
            small.append((done, time.time() - begin))
            time.sleep(1.5)

    def watch():
        while os.path.exists(f"/proc/{pid}"):
            if stop.wait(0.1):
                return
        died.append(time.time() - start)
        note("the gateway process is gone")

    workers = [threading.Thread(target=worker, args=item) for item in enumerate(JOBS_MB)]
    for thread in workers:
        thread.start()
    for target in (watch, small_commands):
        threading.Thread(target=target, daemon=True).start()
    last_ok, gap = time.time(), 0.0
    while True:
        ok, now = healthy(), time.time()
        if ok:
            gap, last_ok = max(gap, now - last_ok), now
        busy = any(thread.is_alive() for thread in workers)
        if now - start > 50 and not busy and (ok or now - start > 150):
            stop.set()
            return replies, small, died, gap if ok else None
        time.sleep(0.5)


def main():
    global address
    print("image:", args.image)
    start_container()
    address = run("podman", "port", args.name, "8642/tcp").decode().split()[0]
    revision = run("podman", "inspect", "-f",
                   '{{index .Config.Labels "org.opencontainers.image.revision"}}', args.name)
    print("revision:", revision.decode().strip())
    print("waiting for the gateway (1 to 2 minutes)")
    begin = time.time()
    while not healthy():
        if time.time() - begin > 300:
            logs = subprocess.run(["podman", "logs", "--tail", "30", args.name], stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT)
            sys.exit("STOP: the gateway did not start\n" + logs.stdout.decode())
        time.sleep(1)

    http("POST", "/api/sessions", {"id": "no-load"}, timeout=30)
    score = ask("no-load", "cat /proc/self/oom_score_adj").strip()
    time.sleep(20)  # let the start-up work end
    pid = gateway_pid()
    gateway_score = pathlib.Path(f"/proc/{pid}/oom_score_adj").read_text().strip()
    print(f"load: {len(JOBS_MB)} sessions, one job each, {sum(JOBS_MB)} MB in total, "
          "and one session with small commands")
    replies, small, died, gap = load(pid)

    inside = lambda path: run("podman", "exec", args.name, "cat", path).decode()
    kills = int(dict(line.split() for line in
                     inside("/sys/fs/cgroup/memory.events").splitlines())["oom_kill"])
    jobs = [json.loads(line) for line in inside("/tmp/jobs.jsonl").splitlines()]
    scores = [job["score"] for job in jobs if job["mb"] != 20]
    finished = sum("JOB_DONE" in text for text in replies.values())
    killed = sum("Killed" in text for text in replies.values())
    print("\n=== RESULT:", args.image, "===")
    booted = subprocess.run(["podman", "exec", args.name, "test", "-d", "/run/systemd/system"]).returncode == 0
    print("systemd in image:   ", "yes" if booted else "no (/run/systemd/system is absent)")
    print("gateway:            ", f"DIED {died[0]:.1f} s after the load start" if died else "SURVIVED")
    print("replies lost:       ", f"{len(JOBS_MB) - len(replies)} of {len(JOBS_MB)}")
    print("replies received:   ", f"{finished} with a finished job, {killed} with a killed job")
    print("small commands:     ", f"{sum(done for done, _ in small)} of {len(small)} completed, "
          f"slowest {max((s for done, s in small if done), default=0):.1f} s")
    print("OOM kills:          ", kills if kills else
          "0 (memory did not run out, this run proves nothing: use --sessions 9)")
    print("longest /health gap:", "no answer at the end" if gap is None else f"{gap:.1f} s")
    print("oom_score_adj:      ", f"gateway {gateway_score}, command without load {score}, "
          f"{len(scores)} load jobs {scores}")


create_container()  # it stops here when the name is in use, so it removes only its own container
try:
    main()
finally:
    subprocess.run(["podman", "rm", "-f", "-v", args.name], capture_output=True)
