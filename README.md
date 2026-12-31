# Tests for hermes-agent PR 175697

Scripts that show which process the Linux kernel stops when memory runs out, with a real Hermes gateway and a
scripted model. No API key and no real user data. Throwaway containers only.

Three arms: **M** = `main` at `f14083810cb` (the pinned official image), **O** = M plus the first version of the
PR (`0937fdca5`), **N** = M plus the current PR (`6b43cca5f`).

## Requirements

Linux with cgroup v2, rootless `podman`, Python 3.9 or later. For Kubernetes also `kind` and `kubectl` (on `PATH`
or in `./bin`). About 25 GB of free disk. Run it on a test machine: the tests use all the memory of their own
containers.

## Build

    git clone https://github.com/NousResearch/hermes-agent && cd hermes-agent
    git fetch origin pull/175697/head 0937fdca56e0968819666e42d57abc5aabdd270a && cd ..
    bash prepare.sh hermes-agent     # merges each PR head onto the main revision of the image
    bash build.sh                    # six images, localhost/p175697-*

## Run

systemd is PID 1 of a 2 GB container. The gateway service is installed by `hermes gateway install --system`.

    for a in M O N; do python3 rig/rig.py prep $a; done
    python3 rig/rig.py s N 1    # another service takes the memory: does the gateway survive?
    python3 rig/rig.py t N 1    # the same for a CLI in a terminal (its own user scope)
    python3 rig/rig.py j N 1    # a job inside the gateway unit takes the memory

2 GB container without systemd, 9 sessions at once:

    python3 rig/load.py --sessions 9 --image localhost/p175697-plain:N

The same container type with a shortage outside it (a 2 GB systemd slice holds it and another container):

    python3 rig/host.py N 1

Real Kubernetes (kind, the node capped at 6 GB):

    python3 rig/kube.py up
    python3 rig/kube.py k2 N 1 guaranteed    # another pod takes node memory (also: burstable)
    python3 rig/kube.py k1 N 1               # the pod's own limit: 9 memory jobs
    python3 rig/kube.py single               # then: kubelet singleProcessOOMKill: true
    python3 rig/kube.py k3 N 1 burstable     # (also: guaranteed)
    python3 rig/kube.py down

Each run writes a JSON file to `runs/`. A run counts only when the kernel stopped at least one process
(`"valid": true`).

## Results

`SUMMARY.txt` has the counts. `results/` has one file for each numbered run (31 December 2026, Fedora-based
host, kernel 7.3, 12 processors, Kubernetes 1.37). A run that could not give a result (the host or the control
plane was too slow, or the script had a fault) was repeated. Trial runs (number 0) are not included.

## Limits

- The systemd machine is a container with systemd as PID 1, not a virtual machine.
- A rootless kind node cannot give a pod a negative `oom_score_adj`. A Guaranteed pod gets 200 there, not -997.
- `kube.py` stops the CoreDNS and local-path pods: their high scores would only add unrelated kills.

