"""Zugzwang Stockfish server.

A tiny web service that lets the Roblox game "Zugzwang" ask Stockfish for a move.
Roblox cannot run Stockfish itself, so the game server sends the position here.

Endpoints
  GET  /health          -> {"ok": true, "engine": "Stockfish 19", "workers": 2}
  POST /move            -> {"ok": true, "bestmove": "e2e4"}
       body: {"fen": "...", "elo": 2500, "movetime": 1000}
       elo 1320..3190 limits the strength (UCI_Elo); 0 or missing = full strength.
       movetime in milliseconds, 50..3000.
       Header "Authorization: Bearer <API_KEY>" is required when API_KEY is set.

Settings (environment variables)
  PORT            port to listen on (default 8080; hosting services set this)
  API_KEY         shared secret; the Roblox game sends it with every request
  STOCKFISH_PATH  path to the Stockfish program (default: "stockfish")
  WORKERS         how many Stockfish processes run side by side (default 2)
  HASH_MB         hash table per process in MB (default 32)

Only the Python standard library is used. Stockfish is GPL-3 licensed (see bin/Copying.txt).
"""

import hmac
import json
import os
import queue
import re
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = int(os.environ.get("PORT", "8080"))
API_KEY = os.environ.get("API_KEY", "")
STOCKFISH_PATH = os.environ.get("STOCKFISH_PATH", "stockfish")
WORKERS = max(1, int(os.environ.get("WORKERS", "2")))
HASH_MB = max(1, int(os.environ.get("HASH_MB", "32")))

ELO_MIN, ELO_MAX = 1320, 3190
FEN_RE = re.compile(r"^[pnbrqkPNBRQK1-8/]{15,71} [wb] (-|[KQkq]{1,4}) (-|[a-h][36])( \d{1,3} \d{1,4})?$")
MOVE_RE = re.compile(r"^[a-h][1-8][a-h][1-8][qrbn]?$")


class Engine:
    """One Stockfish process, used by one request at a time."""

    def __init__(self):
        self.proc = None
        self.lines = queue.Queue()
        self.name = "Stockfish"
        self.start()

    def start(self):
        self.proc = subprocess.Popen(
            [STOCKFISH_PATH],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            bufsize=1,
        )
        self.lines = queue.Queue()
        threading.Thread(target=self._reader, args=(self.proc, self.lines), daemon=True).start()
        self.send("uci")
        for line in self.until("uciok", 10):
            if line.startswith("id name "):
                self.name = line[8:].strip()
        self.send("setoption name Threads value 1")
        self.send(f"setoption name Hash value {HASH_MB}")
        self.ready()

    @staticmethod
    def _reader(proc, lines):
        for line in proc.stdout:
            lines.put(line.rstrip("\n"))
        lines.put(None)

    def send(self, cmd):
        self.proc.stdin.write(cmd + "\n")
        self.proc.stdin.flush()

    def until(self, prefix, timeout):
        """Yield lines until one starts with prefix (that line is yielded too)."""
        end = time.monotonic() + timeout
        while True:
            left = end - time.monotonic()
            if left <= 0:
                raise TimeoutError(f"no '{prefix}' from engine")
            line = self.lines.get(timeout=left)
            if line is None:
                raise RuntimeError("engine stopped")
            yield line
            if line.startswith(prefix):
                return

    def ready(self):
        self.send("isready")
        for _ in self.until("readyok", 10):
            pass

    def bestmove(self, fen, elo, movetime):
        if elo:
            self.send("setoption name UCI_LimitStrength value true")
            self.send(f"setoption name UCI_Elo value {elo}")
        else:
            self.send("setoption name UCI_LimitStrength value false")
        self.send("ucinewgame")
        self.ready()
        self.send(f"position fen {fen}")
        self.send(f"go movetime {movetime}")
        for line in self.until("bestmove", movetime / 1000 + 10):
            if line.startswith("bestmove"):
                parts = line.split()
                return parts[1] if len(parts) > 1 else None
        return None

    def restart(self):
        try:
            self.proc.kill()
        except Exception:
            pass
        self.start()


pool = queue.Queue()
for _ in range(WORKERS):
    pool.put(Engine())
ENGINE_NAME = pool.queue[0].name


def find_move(fen, elo, movetime):
    try:
        engine = pool.get(timeout=15)
    except queue.Empty:
        return None, "busy"
    try:
        move = engine.bestmove(fen, elo, movetime)
        if move in (None, "(none)", "0000") or not MOVE_RE.match(move):
            return None, "nomove"
        return move, None
    except Exception:
        engine.restart()
        return None, "engine"
    finally:
        pool.put(engine)


class Handler(BaseHTTPRequestHandler):
    server_version = "ZugzwangStockfish/1.0"

    def log_message(self, fmt, *args):  # keep the console quiet
        pass

    def reply(self, code, data):
        body = json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path in ("/", "/health"):
            self.reply(200, {"ok": True, "engine": ENGINE_NAME, "workers": WORKERS})
        else:
            self.reply(404, {"ok": False, "error": "not found"})

    def do_POST(self):
        if self.path != "/move":
            return self.reply(404, {"ok": False, "error": "not found"})
        if API_KEY:
            got = self.headers.get("Authorization", "")
            if not hmac.compare_digest(got.encode(), f"Bearer {API_KEY}".encode()):
                return self.reply(401, {"ok": False, "error": "unauthorized"})
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0 or length > 1024:
            return self.reply(400, {"ok": False, "error": "bad request"})
        try:
            data = json.loads(self.rfile.read(length))
            fen = str(data.get("fen", "")).strip()
            elo = int(data.get("elo") or 0)
            movetime = int(data.get("movetime") or 1000)
        except (ValueError, TypeError, AttributeError):
            return self.reply(400, {"ok": False, "error": "bad request"})
        if not FEN_RE.match(fen) or fen.split()[0].count("/") != 7:
            return self.reply(400, {"ok": False, "error": "bad fen"})
        if elo:
            elo = min(ELO_MAX, max(ELO_MIN, elo))
        movetime = min(3000, max(50, movetime))
        move, err = find_move(fen, elo, movetime)
        if not move:
            return self.reply(503 if err in ("busy", "engine") else 200, {"ok": False, "error": err})
        self.reply(200, {"ok": True, "bestmove": move})


if __name__ == "__main__":
    print(f"{ENGINE_NAME} server on port {PORT} ({WORKERS} workers, key {'set' if API_KEY else 'NOT set'})", flush=True)
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
