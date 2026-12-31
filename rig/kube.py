#!/usr/bin/env python3
"""Real Kubernetes scenarios: kind on rootless podman, the node capped at 6 GB with no swap.

  kube.py up                  create the cluster and load the three images
  kube.py k1 ARM RUN          pod limit 2Gi, 9 memory jobs in the gateway pod (Burstable)
  kube.py k2 ARM RUN QOS      idle execute_code kernels, then ANOTHER pod takes node memory
                              QOS of the gateway pod: guaranteed or burstable
  kube.py down
"""
import json
import os
import pathlib
import subprocess
import sys
import time

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent
RUNS = ROOT / "runs"
CLUSTER = "p175697"
NODE = CLUSTER + "-control-plane"
NODE_IMAGE = "docker.io/kindest/node:v1.37.0"
KEY = "not-a-real-key-" + "x" * 20
ENV = dict(os.environ, KIND_EXPERIMENTAL_PROVIDER="podman", KUBECONFIG=str(ROOT / "kubeconfig"),
           PATH=f"{ROOT / 'bin'}:{os.environ['PATH']}", TMPDIR=str(ROOT / "tmp"))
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


def sh(*cmd, check=True, timeout=900, data=None):
    done = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, input=data, env=ENV)
    if check and done.returncode:
        sys.exit(f"FAILED: {' '.join(cmd)[:200]}\n{done.stdout[-1500:]}\n{done.stderr[-2500:]}")
    return done.stdout


def kubectl(*args, check=True, timeout=900, data=None):
    return sh("kubectl", *args, check=check, timeout=timeout, data=data)


def up():
    (ROOT / "tmp").mkdir(exist_ok=True)
    # Longer kubeadm time limits: the host is busy. --retain keeps the node's logs when it fails.
    (ROOT / "tmp" / "kind.yaml").write_text(
        "kind: Cluster\napiVersion: kind.x-k8s.io/v1alpha4\nkubeadmConfigPatches:\n- |\n"
        "  kind: InitConfiguration\n  timeouts:\n    controlPlaneComponentHealthCheck: 20m0s\n"
        "    kubeletHealthCheck: 15m0s\n    kubernetesAPICall: 10m0s\n")
    sh("systemd-run", "--user", "--scope", "--quiet", "--slice=p175697.slice", "-p", "Delegate=yes",
       "kind", "create", "cluster", "--name", CLUSTER, "--image", NODE_IMAGE, "--wait", "15m", "--retain",
       "--config", str(ROOT / "tmp" / "kind.yaml"), timeout=3600)
    sh("podman", "update", "--memory", "6g", "--memory-swap", "6g", NODE)
    ident = sh("podman", "inspect", "-f", "{{.Id}}", NODE).strip()
    sh("systemctl", "--user", "set-property", "--runtime", f"libpod-{ident}.scope", "CPUWeight=idle", check=False)
    archive = str(ROOT / "tmp" / "images.tar")
    sh("podman", "save", "--multi-image-archive", "-o", archive,
       "localhost/p175697-plain:M", "localhost/p175697-plain:O", "localhost/p175697-plain:N", timeout=1500)
    sh("kind", "load", "image-archive", archive, "--name", CLUSTER, timeout=1500)
    os.remove(archive)
    files = [f"--from-file={name}={HERE / name}" for name in ("provider.py", "client.py", "drive.py", "hog.py", "other.py")]
    kubectl("create", "configmap", "rig", *files)
    kubectl("create", "configmap", "cfg", f"--from-literal=config.yaml={CONFIG}")
    print(kubectl("version"), kubectl("get", "nodes", "-o", "wide"))
    print("node cap:", sh("podman", "exec", NODE, "cat", "/sys/fs/cgroup/memory.max").strip(),
          "swap:", sh("podman", "exec", NODE, "cat", "/sys/fs/cgroup/memory.swap.max").strip())


def manifest(arm, qos):
    image = f"localhost/p175697-plain:{arm}"
    memory = {"limits": {"memory": "2Gi"}, "requests": {"memory": "512Mi"}}
    side = {"limits": {"memory": "256Mi", "cpu": "1"}, "requests": {"memory": "256Mi", "cpu": "1"}}
    if qos == "guaranteed":
        memory = {"limits": {"memory": "2Gi", "cpu": "2"}, "requests": {"memory": "2Gi", "cpu": "2"}}
    rig = {"name": "rig", "mountPath": "/rig"}
    env = [{"name": k, "value": v} for k, v in (("API_SERVER_ENABLED", "true"), ("API_SERVER_HOST", "127.0.0.1"),
                                                ("API_SERVER_KEY", KEY), ("OPENAI_API_KEY", KEY))]
    return {"apiVersion": "v1", "kind": "Pod", "metadata": {"name": "hermes"}, "spec": {
        "initContainers": [{"name": "cfg", "image": image, "imagePullPolicy": "Never", "resources": side,
                            "command": ["/bin/sh", "-c", "cp /cfg/config.yaml /data/config.yaml && chmod -R a+rwX /data"],
                            "volumeMounts": [{"name": "cfg", "mountPath": "/cfg"}, {"name": "data", "mountPath": "/data"}]}],
        "containers": [
            {"name": "hermes", "image": image, "imagePullPolicy": "Never", "args": ["gateway", "run"], "env": env,
             "resources": memory, "volumeMounts": [rig, {"name": "data", "mountPath": "/opt/data"}]},
            {"name": "provider", "image": image, "imagePullPolicy": "Never", "resources": side,
             "command": ["/usr/local/bin/python3", "-S", "-E", "/rig/provider.py"], "volumeMounts": [rig]}],
        "volumes": [{"name": "rig", "configMap": {"name": "rig"}}, {"name": "cfg", "configMap": {"name": "cfg"}},
                    {"name": "data", "emptyDir": {}}]}}


def other_pod(megabytes):
    res = {"limits": {"memory": "5600Mi", "cpu": "1"}, "requests": {"memory": "5600Mi", "cpu": "1"}}
    return {"apiVersion": "v1", "kind": "Pod", "metadata": {"name": "other"}, "spec": {
        "restartPolicy": "Never", "containers": [
            {"name": "other", "image": "localhost/p175697-plain:M", "imagePullPolicy": "Never", "resources": res,
             "command": ["/usr/local/bin/python3", "/rig/other.py", str(megabytes), "2"],
             "volumeMounts": [{"name": "rig", "mountPath": "/rig"}]}],
        "volumes": [{"name": "rig", "configMap": {"name": "rig"}}]}}


def node_shortfall():
    """MB that the other workload needs so that the node is about 150 MB short, not more."""
    stat = sh("podman", "exec", NODE, "cat", "/sys/fs/cgroup/memory.stat")
    held = dict(line.split() for line in stat.splitlines())
    used = (int(held["anon"]) + int(held["kernel"]) + int(held["shmem"])) // (1024 * 1024)
    return used, 6144 - used + 150


def inside(script, container="hermes", check=False, timeout=600):
    return kubectl("exec", "hermes", "-c", container, "--", "sh", "-c", script, check=check, timeout=timeout)


def drive(*args, timeout=900):
    out = kubectl("exec", "hermes", "-c", "provider", "--", "/usr/local/bin/python3", "/rig/drive.py", *args,
                  check=False, timeout=timeout).strip()
    return json.loads(out.splitlines()[-1]) if out else None


def status():
    out = ""
    for _ in range(40):  # after a node shortage the API server can be slow or restarting
        out = kubectl("get", "pod", "hermes", "-o", "json", check=False, timeout=120)
        if out:
            break
        time.sleep(5)
    if not out:
        return {}
    pod = json.loads(out)
    one = next((c for c in pod["status"].get("containerStatuses", []) if c["name"] == "hermes"), {})
    return {"restarts": one.get("restartCount"), "last": one.get("lastState"), "state": one.get("state"),
            "qos": pod["status"].get("qosClass")}


def settled(before):
    """The pod's state once Kubernetes has counted an ended container, or once the gateway answers twice."""
    answered, now = 0, {}
    for _ in range(60):
        now = status()
        if (now.get("restarts") or 0) > (before.get("restarts") or 0) or "terminated" in (now.get("state") or {}):
            return now, True
        answered = answered + 1 if healthy() else 0
        if answered == 2:
            return now, False
        time.sleep(5)
    return now, None  # neither: the run says nothing about a restart


def healthy():
    return '"ok": true' in kubectl("exec", "hermes", "-c", "provider", "--", "/usr/local/bin/python3",
                                   "/rig/client.py", "health", check=False, timeout=30)


def node_kills():
    out = sh("podman", "exec", NODE, "cat", "/sys/fs/cgroup/memory.events", check=False)
    return int(dict(line.split() for line in out.splitlines()).get("oom_kill", 0))


def wait_for(what, seconds, label):
    end = time.time() + seconds
    while time.time() < end:
        if what():
            return True
        time.sleep(3)
    print("TIMEOUT waiting for", label)
    return False


def facts():
    script = ("echo oom_group=$(cat /sys/fs/cgroup/memory.oom.group); echo max=$(cat /sys/fs/cgroup/memory.max); "
              "test -d /run/systemd/system && echo systemd=yes || echo systemd=no; "
              "for p in /proc/[0-9]*; do c=$(tr '\\0' ' ' <$p/cmdline 2>/dev/null); case \"$c\" in "
              "*'gateway run'*|*kernel_runner*) echo \"proc score=$(cat $p/oom_score_adj) "
              "rss=$(awk '/VmRSS/{print int($2/1024)}' $p/status) $(echo \"$c\" | tail -c 60)\";; esac; done")
    return inside(script).splitlines()


def wait_ready():
    """The control plane can restart after a shortage on its node: wait until all of it is ready."""
    def ready():
        out = kubectl("get", "pods", "-n", "kube-system", "-o", "json", check=False, timeout=120)
        if not out:
            return False
        pods = json.loads(out)["items"]
        return bool(pods) and all(c["ready"] for p in pods for c in p["status"].get("containerStatuses", []))
    if not wait_for(ready, 1200, "the control plane"):
        sys.exit("INVALID: the control plane did not become ready")


def calm():
    """Remove the pods of the last run. A node that is still short of memory gets room first."""
    sh("podman", "update", "--memory", "10g", "--memory-swap", "10g", NODE)
    wait_ready()
    for space, name in (("kube-system", "coredns"), ("local-path-storage", "local-path-provisioner")):
        # Small pods with scores near 1000 that nothing here needs: they would only add kills.
        kubectl("-n", space, "scale", "deployment", name, "--replicas=0", check=False, timeout=600)
    delete = ("delete", "pod", "hermes", "other", "--ignore-not-found", "--grace-period=1", "--wait=true")
    for _ in range(5):
        kubectl(*delete, check=False, timeout=600)
        if not kubectl("get", "pods", "-o", "name", check=False, timeout=120).strip():
            break
        time.sleep(30)
        wait_ready()
    time.sleep(10)
    sh("podman", "update", "--memory", "6g", "--memory-swap", "6g", NODE)
    wait_ready()


def load_rig():
    """The pods read the rig from a ConfigMap: write it again, so that a changed file is the one that runs."""
    names = ("provider.py", "client.py", "drive.py", "hog.py", "other.py")
    text = kubectl("create", "configmap", "rig", *[f"--from-file={name}={HERE / name}" for name in names],
                   "--dry-run=client", "-o", "json")
    kubectl("apply", "-f", "-", data=text)


def start(arm, qos):
    calm()
    load_rig()
    kubectl("apply", "-f", "-", data=json.dumps(manifest(arm, qos)))
    if not wait_for(healthy, 900, "gateway health"):
        print(kubectl("describe", "pod", "hermes", check=False)[-2500:])
        print(kubectl("logs", "hermes", "-c", "hermes", "--tail=30", check=False))
        sys.exit("INVALID: the gateway did not start")
    time.sleep(15)


def k1(arm, qos="burstable"):
    start(arm, qos)
    score = drive("one", "no-load", "Step. RUN[[cat /proc/self/oom_score_adj]]")
    before_facts, before, kills = facts(), status(), node_kills()
    result = drive("load")
    time.sleep(30)
    after, ended = settled(before)
    return {"valid": node_kills() > kills and ended is not None, "command_without_load": score and score["text"][:120],
            "facts": before_facts, "before": before, "after": after, "load": result,
            "oom_kills": node_kills() - kills, "container_restarted": ended,
            "last_state": after.get("last"), "answers_after": healthy()}


def k2(arm, qos):
    start(arm, qos)
    cells = drive("cells", "4")
    before_facts, before, kills = facts(), status(), node_kills()
    used, megabytes = node_shortfall()
    kubectl("apply", "-f", "-", data=json.dumps(other_pod(megabytes)))
    killed = wait_for(lambda: node_kills() > kills, 900, "an OOM kill")
    time.sleep(30)
    after, ended = settled(before)
    other = kubectl("get", "pod", "other", "-o", "json", check=False, timeout=300)
    other_state = json.loads(other)["status"] if other else {}
    scores = sh("podman", "exec", NODE, "cat", "/sys/fs/cgroup/memory.events").split()
    result_events = dict(zip(scores[::2], scores[1::2]))
    total_kills = node_kills() - kills
    other_log = kubectl("logs", "other", check=False, timeout=300).strip()[:300]
    calm()
    return {"valid": killed and bool(cells) and all(c["ok"] for c in cells) and ended is not None, "qos": qos,
            "node_used_mb_before": used, "other_mb": megabytes, "other_log": other_log, "node_events": result_events,
            "first_reply": cells and cells[0]["text"][:160], "facts": before_facts, "before": before, "after": after,
            "oom_kills": total_kills, "container_restarted": ended,
            "last_state": after.get("last"), "other_phase": other_state.get("phase"),
            "other_state": [c.get("state") for c in other_state.get("containerStatuses", [])]}


def single():
    """Set the kubelet option singleProcessOOMKill on this test node, then wait for the node."""
    sh("podman", "exec", NODE, "sh", "-c", "grep -q '^singleProcessOOMKill' /var/lib/kubelet/config.yaml || "
       "echo 'singleProcessOOMKill: true' >> /var/lib/kubelet/config.yaml; systemctl restart kubelet")
    time.sleep(30)
    wait_ready()
    print("kubelet option:", sh("podman", "exec", NODE, "grep", "singleProcessOOMKill", "/var/lib/kubelet/config.yaml"))


def main():
    cmd = sys.argv[1]
    RUNS.mkdir(exist_ok=True)
    if cmd == "up":
        return up()
    if cmd == "down":
        return print(sh("kind", "delete", "cluster", "--name", CLUSTER, check=False))
    if cmd == "single":
        return single()
    arm, number = sys.argv[2], sys.argv[3]
    qos = sys.argv[4] if len(sys.argv) > 4 else "burstable"
    result = {"scenario": cmd.upper(), "arm": arm, "run": int(number)}
    result.update(k1(arm, qos) if cmd in ("k1", "k3") else k2(arm, qos))
    name = f"{cmd}-{arm}-{number}" + (f"-{qos}" if cmd != "k1" else "")
    (RUNS / f"{name}.json").write_text(json.dumps(result, indent=1))
    print("RESULT", json.dumps({k: v for k, v in result.items()
                                if k in ("scenario", "arm", "run", "qos", "valid", "container_restarted", "oom_kills",
                                         "load", "before", "other_phase", "node_used_mb_before", "other_mb")}))


main()
