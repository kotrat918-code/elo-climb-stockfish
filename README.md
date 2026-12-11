# Elo Climb Stockfish

Stockfish move server for the Roblox chess game "Elo Climb".

- `GET /health` shows whether the engine runs.
- `POST /move` with `{"fen": "...", "elo": 2000, "movetime": 1000}` and the header
  `Authorization: Bearer <API_KEY>` returns `{"ok": true, "bestmove": "e2e4"}`.

Set the environment variable `API_KEY` on the host. Stockfish is free software under the GPL-3
(https://stockfishchess.org); it is installed from the Debian package when the image is built.
