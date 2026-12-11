# Elo Climb Stockfish server (Render free web service).
# Stockfish comes from the Debian package (GPL-3). Render sets PORT itself.
FROM python:3.13-slim
RUN apt-get update && apt-get install -y --no-install-recommends stockfish && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY server.py .
ENV STOCKFISH_PATH=/usr/games/stockfish \
    WORKERS=1 \
    HASH_MB=32 \
    PORT=10000
EXPOSE 10000
CMD ["python", "-u", "server.py"]
