"""drive.py, run in the provider container of the pod: concurrent turns against the gateway.

  drive.py cells N          N sessions, each leaves an idle execute_code kernel
  drive.py load             9 sessions, one memory job each, all at once
  drive.py one SESSION MSG
"""
import json
import os
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
JOBS_MB = [150, 200, 250, 300, 200, 250, 150, 300, 200]
CELL = ("x = bytearray(b'z') * (30 * 1024 * 1024); import os; "
        "print('KERNEL', os.getpid(), open('/proc/self/oom_score_adj').read().strip())")


def turn(session, message):
    out = subprocess.run([sys.executable, os.path.join(HERE, "client.py"), "turn", session, message],
                         capture_output=True, text=True).stdout.strip()
    return json.loads(out.splitlines()[-1]) if out else {"ok": False, "text": "no output"}


if sys.argv[1] == "one":
    print(json.dumps(turn(sys.argv[2], sys.argv[3])))
elif sys.argv[1] == "cells":
    print(json.dumps([turn(f"s{n}", f"Step. RUNPY[[{CELL}]]") for n in range(int(sys.argv[2]))]))
else:
    replies = {}

    def work(n, mb):
        time.sleep(0.3 * n)
        replies[n] = turn(f"job-{n}", f"Step. RUN[[python3 /rig/hog.py {mb}]]")

    threads = [threading.Thread(target=work, args=item) for item in enumerate(JOBS_MB)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    texts = [replies[n]["text"] for n in sorted(replies)]
    print(json.dumps({"replies": sum(replies[n]["ok"] for n in replies),
                      "finished": sum("JOB_DONE" in t for t in texts), "killed": sum("Killed" in t for t in texts),
                      "lost_sample": next((replies[n]["text"] for n in replies if not replies[n]["ok"]), "")}))
