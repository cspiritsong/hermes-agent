"""other.py MB [PARTS]: a program that is not Hermes takes MB megabytes in 10 MB steps and holds them,
in PARTS processes of equal size."""
import os
import sys
import time

parts = int(sys.argv[2]) if len(sys.argv) > 2 else 1
with open("/proc/self/oom_score_adj") as f:
    print(f"other program: oom_score_adj={f.read().strip()} megabytes={sys.argv[1]} parts={parts}", flush=True)
for _ in range(parts - 1):
    if os.fork() == 0:
        break
blocks = []
for _ in range(int(sys.argv[1]) // parts // 10):
    blocks.append(bytearray(b"\x5a") * (10 * 1024 * 1024))
    time.sleep(0.03)
while True:
    for block in blocks:
        block[0] = (block[0] + 1) % 256
    time.sleep(0.5)
