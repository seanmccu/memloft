"""A stand-in for the model: a small server that answers Claude's Messages API and an OpenAI-style API with a fixed
answer, so the live test runs without a model, such as in CI. memloft consolidate's question gets an answer in the shape
it asks for, which settles each conflict by keeping both versions.

Every PASS and FAIL is about what memloft does, so it holds with the stand-in. What only a model can do, the yes and no
lines, means nothing with it."""

import http.server
import json
import re
import threading
import time
import urllib.parse
from typing import Any

NAME = "stand-in"
ANSWER = "OK."
# memloft consolidate's question starts with this
CONSOLIDATING = "You are consolidating the memories"
# The tool Claude Code gives the model for the answer that --json-schema asks for
STRUCTURED = "StructuredOutput"


def _text(message: dict[str, Any]) -> str:
    """A message's text, from a text or a list of parts."""
    content = message.get("content")
    if isinstance(content, str):
        return content
    return "\n".join(str(part.get("text", "")) for part in content or [] if isinstance(part, dict))


def consolidation(messages: list[dict[str, Any]]) -> str | None:
    """memloft consolidate's question, if one of the user's messages is it."""
    asked = (_text(message) for message in messages if message.get("role") == "user")
    return next((text for text in asked if CONSOLIDATING in text), None)


def settle(question: str) -> dict[str, list[dict[str, str | None]]]:
    """An answer to memloft consolidate's question, in the shape its JSON Schema asks for: each conflict's two versions
    one after the other in the file, and the second version deleted."""
    files: dict[str, str] = {}
    for line in question.splitlines():
        if line.startswith('{"path": '):  # each file it is shown, as JSON
            shown = json.loads(line)
            files[shown["path"]] = shown["content"]
    listed = question.partition("\nConflicts:\n")[2].partition("\n\n")[0]
    changes: list[dict[str, str | None]] = []
    for second, first in re.findall(r"^- (.+) \(with (.+)\)$", listed, re.MULTILINE):
        both = files.get(first, "").rstrip("\n") + "\n" + files.get(second, "")
        changes.append({"path": first, "content": both, "reason": "The stand-in keeps both versions."})
        changes.append({"path": second, "content": None, "reason": "It is in the first file now."})
    return {"changes": changes}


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
                messages = asked.get("messages") or []
                offered = {tool.get("name") for tool in asked.get("tools") or [] if isinstance(tool, dict)}
                last = messages[-1].get("content") if messages else None
                returned = isinstance(last, list) and any(
                    isinstance(part, dict) and part.get("type") == "tool_result" for part in last
                )
                block: dict[str, Any] = {"type": "text", "text": ANSWER}
                # Claude Code with --json-schema has the model call a tool with the answer, then answer its result
                if STRUCTURED in offered and not returned:
                    question = consolidation(messages)
                    if question is None:
                        unknown.append("a structured answer to something other than memloft consolidate")
                    else:
                        block = {"type": "tool_use", "id": f"toolu_{time.time_ns()}", "name": STRUCTURED}
                        block["input"] = settle(question)
                tool = block["type"] == "tool_use"
                stop = "tool_use" if tool else "end_turn"
                message = {
                    "id": f"msg_{time.time_ns()}",
                    "type": "message",
                    "role": "assistant",
                    "model": model,
                    "content": [block],
                    "stop_reason": stop,
                    "stop_sequence": None,
                    "usage": usage,
                }
                if not asked.get("stream"):
                    self._json(message)
                    return
                if tool:
                    start = block | {"input": {}}
                    delta = {"type": "input_json_delta", "partial_json": json.dumps(block["input"])}
                else:
                    start, delta = block | {"text": ""}, {"type": "text_delta", "text": block["text"]}
                self._events(
                    [
                        ("message_start", {"type": "message_start", "message": message | {"content": []}}),
                        ("content_block_start", {"type": "content_block_start", "index": 0, "content_block": start}),
                        ("content_block_delta", {"type": "content_block_delta", "index": 0, "delta": delta}),
                        ("content_block_stop", {"type": "content_block_stop", "index": 0}),
                        (
                            "message_delta",
                            {
                                "type": "message_delta",
                                "delta": {"stop_reason": stop},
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
                # Copilot CLI asks for memloft consolidate's answer in the text
                question = consolidation(asked.get("messages") or [])
                answer = ANSWER if question is None else json.dumps(settle(question))
                if not asked.get("stream"):
                    choice = {"index": 0, "message": {"role": "assistant", "content": answer}, "finish_reason": "stop"}
                    self._json(base | {"object": "chat.completion", "choices": [choice], "usage": usage})
                    return
                chunk = base | {"object": "chat.completion.chunk"}
                delta = {"role": "assistant", "content": answer}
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
