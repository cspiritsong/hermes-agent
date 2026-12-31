"""Scripted OpenAI-compatible provider. There is no model.

RUN[[command]] in the last user message gives one `terminal` call, RUNPY[[code]] one `execute_code`
call. After the tool result the answer is "FINAL " plus that result. WAIT[[n]] holds that answer n s.
"""
import http.server
import itertools
import json
import re
import time

RUN = re.compile(r"RUN\[\[(.+?)\]\]", re.S)
RUNPY = re.compile(r"RUNPY\[\[(.+?)\]\]", re.S)
WAIT = re.compile(r"WAIT\[\[(\d+)\]\]")
call_ids = itertools.count(1)


def text_of(message):
    content = message.get("content") or ""
    if isinstance(content, str):
        return content
    return " ".join(part.get("text", "") for part in content if isinstance(part, dict))


def decide(body):
    say = lambda text: ({"role": "assistant", "content": text}, "stop")
    messages = body.get("messages", [])
    users = [i for i, m in enumerate(messages) if m.get("role") == "user"]
    if not body.get("tools") or not users:
        return say("ok")  # a helper call, for example for a session title
    asked = text_of(messages[users[-1]])
    shell, code = RUN.findall(asked), RUNPY.findall(asked)
    if not shell and not code:
        return say("ok")
    results = [text_of(m) for m in messages[users[-1]:] if m.get("role") == "tool"]
    if results:
        wait = WAIT.search(asked)
        if wait:
            time.sleep(int(wait[1]))
        return say("FINAL " + results[-1])
    if code:
        name, arguments = "execute_code", {"code": code[-1]}
    else:
        name, arguments = "terminal", {"command": shell[-1], "timeout": 180}
    call = {"name": name, "arguments": json.dumps(arguments)}
    return {"role": "assistant", "content": None, "tool_calls": [
        {"id": f"call_{next(call_ids)}", "type": "function", "function": call}]}, "tool_calls"


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, content_type, data):
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        model = {"id": "fake-model", "object": "model", "context_length": 128000}
        self.reply("application/json", json.dumps({"object": "list", "data": [model]}).encode())

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        message, finish = decide(body)
        base = {"id": "fake", "created": int(time.time()), "model": "fake-model"}
        usage = {"prompt_tokens": 100, "completion_tokens": 10, "total_tokens": 110}
        if not body.get("stream"):
            choice = {"index": 0, "message": message, "finish_reason": finish}
            answer = {**base, "object": "chat.completion", "choices": [choice], "usage": usage}
            return self.reply("application/json", json.dumps(answer).encode())
        if message.get("tool_calls"):
            message["tool_calls"] = [{"index": 0, **message["tool_calls"][0]}]
        events = ""
        for delta, reason in ((message, None), ({}, finish)):
            choice = {"index": 0, "delta": delta, "finish_reason": reason}
            chunk = {**base, "object": "chat.completion.chunk", "choices": [choice]}
            if reason:
                chunk["usage"] = usage
            events += f"data: {json.dumps(chunk)}\n\n"
        self.reply("text/event-stream", (events + "data: [DONE]\n\n").encode())


http.server.ThreadingHTTPServer(("127.0.0.1", 18999), Handler).serve_forever()
