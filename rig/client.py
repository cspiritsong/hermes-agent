"""client.py: talk to the gateway from inside the container. Prints one JSON line.

  client.py health
  client.py turn SESSION MESSAGE
"""
import json
import sys
import urllib.request

KEY = "not-a-real-key-" + "x" * 20


def call(method, path, body=None, timeout=600):
    request = urllib.request.Request(
        "http://127.0.0.1:8642" + path, method=method, data=None if body is None else json.dumps(body).encode(),
        headers={"Authorization": "Bearer " + KEY, "Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=timeout) as answer:
        return json.loads(answer.read() or b"{}")


try:
    if sys.argv[1] == "health":
        call("GET", "/health", timeout=5)
        print(json.dumps({"ok": True}))
    else:
        try:
            call("POST", "/api/sessions", {"id": sys.argv[2]}, timeout=60)
        except urllib.error.HTTPError:
            pass  # the session exists
        text = call("POST", f"/api/sessions/{sys.argv[2]}/chat", {"message": sys.argv[3]})["message"]["content"]
        print(json.dumps({"ok": text.startswith("FINAL "), "text": text[:600]}))
except Exception as error:  # a lost connection is a result
    print(json.dumps({"ok": False, "text": f"{type(error).__name__}: {error}"[:300]}))
