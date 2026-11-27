"""Tiny stand-in for the Groq API so both implementations hit identical, zero-latency endpoints.

Serves the two routes main.py uses:
  POST /openai/v1/audio/transcriptions
  POST /openai/v1/chat/completions
"""
import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SEGMENTS = [
    {"id": i, "start": s, "end": e, "text": t}
    for i, (s, e, t) in enumerate(
        [
            (0.0, 2.1, "Hello and welcome."),
            (2.1, 4.0, "Today we are testing subtitles."),
            (4.0, 6.2, "The pipeline extracts audio first."),
            (6.2, 8.2, "Then it burns the subtitles in."),
        ]
    )
]
TEXT = " ".join(s["text"] for s in SEGMENTS)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def _send(self, payload):
        body = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        remaining = int(self.headers.get("Content-Length", 0))
        while remaining > 0:
            remaining -= len(self.rfile.read(min(remaining, 1 << 16)))

        if self.path.endswith("/audio/transcriptions"):
            self._send({"text": TEXT, "segments": SEGMENTS, "language": "en", "duration": 8.2})
        elif self.path.endswith("/chat/completions"):
            self._send(
                {
                    "id": "mock",
                    "object": "chat.completion",
                    "created": 0,
                    "model": "llama-3.3-70b-versatile",
                    "choices": [
                        {
                            "index": 0,
                            "finish_reason": "stop",
                            "message": {
                                "role": "assistant",
                                "content": "Merhaba ve hos geldiniz. Bugun altyazilari test ediyoruz.",
                            },
                        }
                    ],
                }
            )
        else:
            self.send_error(404)


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8765
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()
