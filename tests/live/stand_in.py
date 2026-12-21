"""A stand-in for the model: a small server that answers Claude's Messages API and an OpenAI-style API with a fixed
answer, so the live test runs without a model, such as in CI.

Every PASS and FAIL is about what memloft does, so it holds with the stand-in. What only a model can do, the yes and no
lines, means nothing with it."""

import http.server
import json
import threading
import time
import urllib.parse
from typing import Any

NAME = "stand-in"
ANSWER = "OK."


class StandIn:
    def __init__(self) -> None:
        self.unknown: list[str] = []  # what it was asked that it has no answer to
        unknown = self.unknown

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args: Any) -> None:
                pass

            def do_GET(self) -> None:
                path = urllib.parse.urlsplit(self.path).path.rstrip("/")
                if path.endswith("/models"):
                    self._json({"object": "list", "data": [{"id": NAME, "object": "model", "owned_by": "memloft"}]})
                else:
                    self._unknown(path)

            def do_POST(self) -> None:
                path = urllib.parse.urlsplit(self.path).path.rstrip("/")
                body = self.rfile.read(int(self.headers.get("content-length") or 0))
                asked = json.loads(body or b"{}")
                if path.endswith("/messages/count_tokens"):
                    self._json({"input_tokens": 1})
                elif path.endswith("/messages"):
                    self._claude(asked)
                elif path.endswith("/chat/completions"):
                    self._openai(asked)
                else:
                    self._unknown(path)

            def _unknown(self, path: str) -> None:
                unknown.append(f"{self.command} {path}")
                self._json({"error": {"type": "not_found", "message": f"the stand-in has no {path}"}}, 404)

            def _json(self, answer: object, status: int = 200) -> None:
                data = json.dumps(answer).encode()
                self.send_response(status)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _events(self, events: list[tuple[str | None, object]]) -> None:
                """Server-sent events, each with its name if it has one."""
                data = b"".join(
                    (f"event: {name}\n" if name else "").encode()
                    + b"data: "
                    + (event.encode() if isinstance(event, str) else json.dumps(event).encode())
                    + b"\n\n"
                    for name, event in events
                )
                self.send_response(200)
                self.send_header("content-type", "text/event-stream")
                self.send_header("content-length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _claude(self, asked: dict[str, Any]) -> None:
                model = asked.get("model", NAME)
                usage = {"input_tokens": 1, "output_tokens": 1}
                message = {
                    "id": f"msg_{time.time_ns()}",
                    "type": "message",
                    "role": "assistant",
                    "model": model,
                    "content": [{"type": "text", "text": ANSWER}],
                    "stop_reason": "end_turn",
                    "stop_sequence": None,
                    "usage": usage,
                }
                if not asked.get("stream"):
                    self._json(message)
                    return
                self._events(
                    [
                        ("message_start", {"type": "message_start", "message": message | {"content": []}}),
                        (
                            "content_block_start",
                            {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
                        ),
                        (
                            "content_block_delta",
                            {
                                "type": "content_block_delta",
                                "index": 0,
                                "delta": {"type": "text_delta", "text": ANSWER},
                            },
                        ),
                        ("content_block_stop", {"type": "content_block_stop", "index": 0}),
                        (
                            "message_delta",
                            {
                                "type": "message_delta",
                                "delta": {"stop_reason": "end_turn"},
                                "usage": {"output_tokens": 1},
                            },
                        ),
                        ("message_stop", {"type": "message_stop"}),
                    ]
                )

            def _openai(self, asked: dict[str, Any]) -> None:
                model = asked.get("model", NAME)
                base = {"id": f"chatcmpl-{time.time_ns()}", "created": int(time.time()), "model": model}
                usage = {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}
                if not asked.get("stream"):
                    choice = {"index": 0, "message": {"role": "assistant", "content": ANSWER}, "finish_reason": "stop"}
                    self._json(base | {"object": "chat.completion", "choices": [choice], "usage": usage})
                    return
                chunk = base | {"object": "chat.completion.chunk"}
                delta = {"role": "assistant", "content": ANSWER}
                self._events(
                    [
                        (None, chunk | {"choices": [{"index": 0, "delta": delta, "finish_reason": None}]}),
                        (None, chunk | {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}),
                        (None, chunk | {"choices": [], "usage": usage}),
                        (None, "[DONE]"),
                    ]
                )

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{server.server_port}/v1"
        threading.Thread(target=server.serve_forever, daemon=True).start()
