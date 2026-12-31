"""hog.py MB [quick]: stands in for a build or a data script.

It fills MB megabytes in 5 seconds and holds them for 25 seconds. With "quick" it does not wait.
"""
import json
import sys
import time

mb = int(sys.argv[1])
delay, fill, hold = (0, 0, 0) if "quick" in sys.argv else (2, 5, 25)
with open("/proc/self/oom_score_adj") as f:
    score = int(f.read())  # the score at the start, before this job uses memory
with open("/tmp/jobs.jsonl", "a") as f:
    f.write(json.dumps({"mb": mb, "score": score}) + "\n")
print(f"JOB_START mb={mb} oom_score_adj={score}", flush=True)
time.sleep(delay)

blocks = []
for _ in range(mb // 10):
    blocks.append(bytearray(b"\x5a") * (10 * 1024 * 1024))
    time.sleep(fill / (mb // 10))

end = time.time() + hold
while time.time() < end:  # touch each block again, as a working program does
    for block in blocks:
        block[0] = (block[0] + 1) % 256
    time.sleep(0.5)
print(f"JOB_DONE mb={mb}", flush=True)
