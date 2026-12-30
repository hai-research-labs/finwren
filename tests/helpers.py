"""A deterministic embedder and a few passages, shared by several tests."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import select
import socket
import sys
import threading
from collections.abc import Callable, Sequence
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import numpy as np

from finsight.paths import PROJECT_ROOT
from finsight.rag.index import Chunk, Vector, tokenize


def load_script(name: str) -> Any:
    """A file of scripts/, which is not a package, as a module."""
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, PROJECT_ROOT / "scripts" / f"{name}.py")
        assert spec and spec.loader
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module  # dataclasses look it up here
        spec.loader.exec_module(module)
    return sys.modules[name]


# A deterministic embedder: bag of hashed words. Similar words -> similar vectors,
# good enough to test ranking logic without downloading a model.
class HashEmbedder:
    name = "hash-64"

    def _vec(self, text: str) -> Vector:
        v = np.zeros(64, dtype=np.float32)
        for tok in tokenize(text):
            v[int(hashlib.md5(tok.encode()).hexdigest(), 16) % 64] += 1.0
        n = np.linalg.norm(v)
        return v / n if n else v

    def embed_passages(self, texts: Sequence[str]) -> Vector:
        return np.stack([self._vec(t) for t in texts])

    def embed_query(self, text: str) -> Vector:
        return self._vec(text)


CHUNKS = [
    Chunk("a1", "AAPL", "Apple Inc.", 2023, "Item 7. MD&A", "iPhone net sales grew in fiscal 2023"),
    Chunk("a2", "AAPL", "Apple Inc.", 2023, "Item 1A. Risk Factors", "supply chain risk in Asia"),
    Chunk("m1", "MSFT", "MICROSOFT CORP", 2023, "Item 7. MD&A", "Azure cloud revenue grew 29%"),
    Chunk("m2", "MSFT", "MICROSOFT CORP", 2022, "Item 7. MD&A", "Azure cloud revenue grew 40%"),
]


class ModelServer:
    """Stands in for llama.cpp's server. With `hold` cleared it works until it may answer or the
    connection is closed, which is what a Stop does; `given_up` counts those. With `answer` it
    stands in for another provider: it makes the reply from the request, both as JSON."""

    def __init__(
        self, reply: str = "", answer: Callable[[dict[str, Any]], dict[str, Any]] | None = None
    ) -> None:
        self.hold, self.began = threading.Event(), threading.Event()
        self.hold.set()
        self.given_up = 0
        self.requests: list[tuple[str, dict[str, str], dict[str, Any]]] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.requests.append(
                    (self.path, {k.lower(): v for k, v in self.headers.items()}, body)
                )
                outer.began.set()
                while not outer.hold.wait(0.02):
                    readable, _, _ = select.select([self.connection], [], [], 0)
                    if readable and not self.connection.recv(1, socket.MSG_PEEK):
                        outer.given_up += 1
                        return
                own = {"content": reply, "tokens_evaluated": 9, "tokens_predicted": 3}
                data = json.dumps(answer(body) if answer else own)
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data.encode())

            def log_message(self, format: str, *args: Any) -> None:
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self._server.server_address[1]}"
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    def __enter__(self) -> ModelServer:
        return self

    def __exit__(self, *failure: object) -> None:
        self.hold.set()
        self._server.shutdown()
        self._server.server_close()
