"""Stand-ins for the model, so the real Claude Code can run in tests without a sign-in, a network or any cost.

Server answers Claude Code's requests with what a test's script returns: text, tool calls, or a usage limit.
"""
import http.server
import json
import threading
import time


def say(text):
    return [{"type": "text", "text": text}]


def use(name, **arguments):
    return [{"type": "tool_use", "id": f"toolu_{time.time_ns()}", "name": "mcp__adm__" + name, "input": arguments}]


class Limit:
    def __init__(self, resets):
        self.resets = resets


def results(messages):
    """Every tool result so far, as text."""
    found = []
    for message in messages:
        for part in message["content"] if isinstance(message["content"], list) else []:
            if part.get("type") == "tool_result":
                content = part.get("content") or ""
                found.append(content if isinstance(content, str) else "\n".join(item.get("text", "") for item in content))
    return found


class Server:
    def __init__(self, script):
        """script(messages, request) returns content blocks or a Limit."""
        self.requests = []
        server = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_GET(self):
                self.send_error(404)

            def do_POST(self):
                request = json.loads(self.rfile.read(int(self.headers.get("content-length", 0))) or b"{}")
                if not self.path.startswith("/v1/messages") or "count_tokens" in self.path:
                    return self.send_error(404)
                server.requests.append(request)
                answer = script(request["messages"], request) if request.get("tools") else say("ok")
                if isinstance(answer, Limit):
                    body = json.dumps({"type": "error", "error": {"type": "rate_limit_error", "message": "limit"}}).encode()
                    self.send_response(429)
                    for name, value in {"status": "rejected", "reset": str(int(answer.resets)), "representative-claim": "five_hour",
                                        "overage-status": "rejected", "overage-disabled-reason": "out_of_credits"}.items():
                        self.send_header("anthropic-ratelimit-unified-" + name, value)
                    self.send_header("content-type", "application/json")
                    self.send_header("content-length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                self.send_response(200)
                self.send_header("content-type", "text/event-stream")
                self.end_headers()
                reason = "tool_use" if any(part["type"] == "tool_use" for part in answer) else "end_turn"
                events = [{"type": "message_start", "message": {"id": f"msg_{time.time_ns()}", "type": "message", "role": "assistant", "model": request["model"],
                                                                "content": [], "stop_reason": None, "stop_sequence": None, "usage": {"input_tokens": 1, "output_tokens": 1}}}]
                for index, part in enumerate(answer):
                    text = part["type"] == "text"
                    events += [{"type": "content_block_start", "index": index, "content_block": {**part, **({"text": ""} if text else {"input": {}})}},
                               {"type": "content_block_delta", "index": index, "delta": {"type": "text_delta", "text": part["text"]} if text
                                else {"type": "input_json_delta", "partial_json": json.dumps(part["input"])}},
                               {"type": "content_block_stop", "index": index}]
                events += [{"type": "message_delta", "delta": {"stop_reason": reason, "stop_sequence": None}, "usage": {"output_tokens": 1}}, {"type": "message_stop"}]
                for event in events:
                    self.wfile.write(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n".encode())
        self.http = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.http.daemon_threads = True
        threading.Thread(target=self.http.serve_forever, daemon=True).start()
        self.address = f"http://127.0.0.1:{self.http.server_port}"

    def close(self):
        self.http.shutdown()
        self.http.server_close()
