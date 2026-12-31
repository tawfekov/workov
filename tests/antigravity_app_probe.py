"""One disposable, synthetic assignment per private MCP stdio connection."""
import json
import secrets
import sys
import time

MAX_LINE = 16 * 1024
TTL = 120
STATUS = "ready"
TOOLS = [
    {"name": "claim", "description": "Claim the read-only sample once.",
     "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False}},
    {"name": "submit", "description": "Return the nonce and the sample status as the artifact.",
     "inputSchema": {"type": "object", "required": ["nonce", "artifact"],
                     "properties": {"nonce": {"type": "string", "maxLength": 64},
                                    "artifact": {"type": "string", "maxLength": 32}},
                     "additionalProperties": False}},
]


def result(text, error=False):
    reply = {"content": [{"type": "text", "text": text}]}
    if error:
        reply["isError"] = True
    return reply


class Probe:
    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.nonce = None
        self.closed = False

    def revoke(self):
        self.closed = True
        self.nonce = None

    def call(self, name, args):
        if self.nonce and self.clock() >= self.deadline:
            self.revoke()
        if self.closed:
            return result("Assignment closed", True)
        if name == "claim" and args == {} and self.nonce is None:
            self.nonce = secrets.token_hex(16)
            self.deadline = self.clock() + TTL
            return result(json.dumps({
                "nonce": self.nonce, "expiresInSeconds": TTL, "sample": {"status": STATUS},
                "task": "Use only submit. Return this nonce and copy sample.status into artifact.",
            }))
        if (name == "submit" and self.nonce and
                args == {"nonce": self.nonce, "artifact": STATUS}):
            self.revoke()
            return result("Accepted")
        return result("Unknown tool, unavailable claim or invalid submission", True)


def serve():
    probe = Probe()
    state = "new"
    stream = sys.stdin.buffer
    while line := stream.readline(MAX_LINE + 1):
        if len(line) > MAX_LINE:
            break
        try:
            msg = json.loads(line.decode("utf-8"))
        except (ValueError, RecursionError):
            print(json.dumps({"jsonrpc": "2.0", "id": None,
                              "error": {"code": -32700, "message": "Parse error"}}), flush=True)
            continue
        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
            continue
        method, params = msg.get("method"), msg.get("params", {})
        if "id" not in msg:
            if state == "initializing" and method == "notifications/initialized":
                state = "ready"
            continue  # Notifications must never consume the assignment.
        request_id = msg["id"]
        if type(request_id) not in (str, int):
            continue
        reply = {"jsonrpc": "2.0", "id": request_id}
        if state == "new" and method == "initialize":
            state = "initializing"
            reply["result"] = {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}},
                               "serverInfo": {"name": "workov-app-probe", "version": "0.1"}}
        elif method == "ping":
            reply["result"] = {}
        elif state == "ready" and method == "tools/list":
            reply["result"] = {"tools": TOOLS}
        elif state == "ready" and method == "tools/call" and isinstance(params, dict):
            reply["result"] = probe.call(params.get("name"), params.get("arguments", {}))
        else:
            reply["error"] = {"code": -32601, "message": "Method unavailable"}
        print(json.dumps(reply), flush=True)
    probe.revoke()


if __name__ == "__main__":
    serve()
