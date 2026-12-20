# Server Pulse Monitor — Zero-Dependency Python Multi-Node Dashboard

A lightweight, single-file Python 3 observability dashboard for monitoring self-hosted Linux servers, Docker services, Proxmox nodes, and web endpoints—complete with real-time HTTP/TCP latency probes, service grouping, and an interactive web UI with **zero third-party Python dependencies**.

## Key Features
- **Zero External Dependencies:** Built strictly on Python's standard library (`http.server.ThreadingHTTPServer`, `concurrent.futures`, `urllib`, `socket`).
- **Concurrent Health & Latency Probing:** Checks all configured HTTP(S) and raw TCP services in parallel, returning live status badges and response latency in milliseconds.
- **Self-Contained Web Dashboard (`index.html`):** Clean dark-mode UI to organize servers by node/role, manage service entries via JSON API, copy SSH commands, and trigger instant status refreshes.
- **Privacy-First Configuration:** Keeps your real infrastructure config (`services.json`) git-ignored while shipping an out-of-the-box `services.example.json` template.

## Quick Start
```bash
# Optional: create your own config from the example template
cp services.example.json services.json

# Run locally (defaults to 127.0.0.1:8888)
python3 server.py
```

Then open `http://127.0.0.1:8888` in your browser. Override the port with `CENTRAL_PORT=9000 python3 server.py`.

## Architecture
- `server.py` — Threaded HTTP server, concurrent HTTP/TCP health probe engine, and atomic JSON persistence (`services.json`).
- `index.html` — Single-file responsive dashboard UI.
- `services.example.json` — Sample multi-server topology configuration.

## License
MIT
