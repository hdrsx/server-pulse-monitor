#!/usr/bin/env python3
"""
Central de Servidores — Panel local para macOS.
Corre en 127.0.0.1:8888 sin dependencias externas.
"""

from __future__ import annotations

import concurrent.futures
import json
import os
import re
import socket
import ssl
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parent
DATA_FILE = BASE_DIR / "services.json"
INDEX_FILE = BASE_DIR / "index.html"
HOST = "127.0.0.1"
PORT = int(os.environ.get("CENTRAL_PORT", "8888"))


def load_data() -> dict[str, Any]:
    target = DATA_FILE if DATA_FILE.exists() else (BASE_DIR / "services.example.json")
    with target.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def save_data(data: dict[str, Any]) -> None:
    tmp_path = DATA_FILE.with_suffix(".json.tmp")
    with tmp_path.open("w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    tmp_path.replace(DATA_FILE)


def check_tcp(host: str, port: int, timeout: float = 1.6) -> dict[str, Any]:
    started = time.perf_counter()
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            elapsed_ms = round((time.perf_counter() - started) * 1000)
            return {"status": "online", "ms": elapsed_ms}
    except OSError:
        return {"status": "offline", "ms": None}


def check_http(url: str, timeout: float = 2.8) -> dict[str, Any]:
    started = time.perf_counter()
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE

    headers = {"User-Agent": "CentralServidoresMac/1.0"}
    req = urllib.request.Request(url, headers=headers, method="HEAD")
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
            elapsed_ms = round((time.perf_counter() - started) * 1000)
            code = getattr(resp, "status", 200)
            if 200 <= code < 400:
                return {"status": "online", "ms": elapsed_ms, "code": code}
            return {"status": "standby", "ms": elapsed_ms, "code": code}
    except urllib.error.HTTPError as err:
        elapsed_ms = round((time.perf_counter() - started) * 1000)
        # 401/403/405 mean the app is up (auth protected or HEAD disallowed)
        if err.code in (401, 403, 405):
            return {"status": "online", "ms": elapsed_ms, "code": err.code}
        if err.code == 404 or 500 <= err.code <= 599:
            return {"status": "standby", "ms": elapsed_ms, "code": err.code}
        return {"status": "online", "ms": elapsed_ms, "code": err.code}
    except Exception:
        # Retry once with GET in case HEAD is rejected abruptly
        try:
            req_get = urllib.request.Request(url, headers=headers, method="GET")
            with urllib.request.urlopen(req_get, timeout=timeout, context=ctx) as resp:
                elapsed_ms = round((time.perf_counter() - started) * 1000)
                return {"status": "online", "ms": elapsed_ms, "code": getattr(resp, "status", 200)}
        except urllib.error.HTTPError as err:
            elapsed_ms = round((time.perf_counter() - started) * 1000)
            if err.code in (401, 403, 405):
                return {"status": "online", "ms": elapsed_ms, "code": err.code}
            return {"status": "standby", "ms": elapsed_ms, "code": err.code}
        except Exception:
            return {"status": "offline", "ms": None}


def check_service(svc: dict[str, Any]) -> dict[str, Any]:
    check_host = svc.get("checkHost")
    check_port = svc.get("checkPort")
    if check_host and check_port:
        return check_tcp(str(check_host), int(check_port))

    target_url = svc.get("checkUrl") or svc.get("url", "")
    parsed = urllib.parse.urlparse(target_url)
    if parsed.scheme in ("http", "https"):
        # For direct local IPs with explicit port, TCP check is faster and avoids TLS errors
        if parsed.hostname and parsed.hostname.startswith("192.168.") and parsed.port:
            return check_tcp(parsed.hostname, parsed.port)
        return check_http(target_url)

    return {"status": "unknown", "ms": None}


def collect_statuses() -> dict[str, Any]:
    data = load_data()
    server_results: dict[str, Any] = {}
    service_results: dict[str, Any] = {}

    with concurrent.futures.ThreadPoolExecutor(max_workers=20) as pool:
        srv_futures = {}
        svc_futures = {}

        for srv in data.get("servers", []):
            srv_id = srv["id"]
            srv_futures[pool.submit(check_tcp, srv["ip"], 22, 1.4)] = srv_id
            for svc in srv.get("services", []):
                svc_futures[pool.submit(check_service, svc)] = svc["id"]

        for fut, srv_id in srv_futures.items():
            try:
                server_results[srv_id] = fut.result()
            except Exception:
                server_results[srv_id] = {"status": "offline", "ms": None}

        for fut, svc_id in svc_futures.items():
            try:
                service_results[svc_id] = fut.result()
            except Exception:
                service_results[svc_id] = {"status": "offline", "ms": None}

    return {
        "checkedAt": int(time.time()),
        "servers": server_results,
        "services": service_results,
    }


def validate_http_url(url: str) -> bool:
    parsed = urllib.parse.urlparse(url.strip())
    return parsed.scheme in ("http", "https") and bool(parsed.netloc)


def derive_port_label(url: str, custom_port: str = "") -> str:
    if custom_port.strip():
        return custom_port.strip().lstrip(":")
    parsed = urllib.parse.urlparse(url.strip())
    if parsed.port:
        return str(parsed.port)
    if parsed.scheme == "https":
        return "HTTPS"
    if parsed.scheme == "http":
        return "HTTP"
    return ""


class HubHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def send_json(self, payload: Any, status: int = HTTPStatus.OK) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def read_json_body(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0 or length > 262_144:
            return {}
        raw = self.rfile.read(length)
        return json.loads(raw.decode("utf-8"))

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        if path in ("/", "/index.html"):
            if not INDEX_FILE.exists():
                self.send_error(HTTPStatus.NOT_FOUND, "index.html no encontrado")
                return
            content = INDEX_FILE.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(content)))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(content)
            return

        if path == "/api/health":
            self.send_json({"ok": True, "port": PORT})
            return

        if path == "/api/config":
            self.send_json(load_data())
            return

        if path == "/api/status":
            self.send_json(collect_statuses())
            return

        self.send_error(HTTPStatus.NOT_FOUND, "Ruta no encontrada")

    def do_POST(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        try:
            body = self.read_json_body()
        except Exception:
            self.send_json({"error": "JSON inválido"}, HTTPStatus.BAD_REQUEST)
            return

        if path == "/api/service":
            server_id = str(body.get("serverId", "")).strip()
            name = str(body.get("name", "")).strip()
            url = str(body.get("url", "")).strip()
            if not server_id or not name or not validate_http_url(url):
                self.send_json(
                    {"error": "Indica servidor, nombre y una URL válida (http:// o https://)."},
                    HTTPStatus.BAD_REQUEST,
                )
                return

            data = load_data()
            target_server = next((s for s in data.get("servers", []) if s["id"] == server_id), None)
            if not target_server:
                self.send_json({"error": "Servidor no encontrado."}, HTTPStatus.NOT_FOUND)
                return

            alt_url = str(body.get("altUrl", "")).strip()
            if alt_url and not validate_http_url(alt_url):
                self.send_json({"error": "La URL alternativa debe empezar con http:// o https://."}, HTTPStatus.BAD_REQUEST)
                return

            parsed_url = urllib.parse.urlparse(url)
            new_svc: dict[str, Any] = {
                "id": f"svc-{uuid.uuid4().hex[:8]}",
                "name": name,
                "description": str(body.get("description", "")).strip(),
                "url": url,
                "port": derive_port_label(url, str(body.get("port", ""))),
                "category": str(body.get("category", "app")).strip() or "app",
                "isMasterPanel": bool(body.get("isMasterPanel", False)),
            }
            if alt_url:
                new_svc["altUrl"] = alt_url
                new_svc["altLabel"] = str(body.get("altLabel", "")).strip() or urllib.parse.urlparse(alt_url).netloc
            note = str(body.get("note", "")).strip()
            if note:
                new_svc["note"] = note
            if parsed_url.hostname and parsed_url.hostname.startswith("192.168.") and parsed_url.port:
                new_svc["checkHost"] = parsed_url.hostname
                new_svc["checkPort"] = parsed_url.port
            else:
                new_svc["checkUrl"] = url

            target_server.setdefault("services", []).append(new_svc)
            save_data(data)
            self.send_json({"ok": True, "service": new_svc, "config": data}, HTTPStatus.CREATED)
            return

        if path == "/api/open-terminal":
            server_id = str(body.get("serverId", "")).strip()
            data = load_data()
            srv = next((s for s in data.get("servers", []) if s["id"] == server_id), None)
            if not srv:
                self.send_json({"error": "Servidor no encontrado."}, HTTPStatus.NOT_FOUND)
                return

            ssh_alias = str(srv.get("sshAlias", "")).strip()
            ssh_cmd = f"ssh {ssh_alias}" if re.fullmatch(r"[A-Za-z0-9._-]+", ssh_alias) else str(srv.get("sshCommand", ""))
            if not re.fullmatch(r"ssh [A-Za-z0-9@._-]+", ssh_cmd):
                self.send_json({"error": "Comando SSH no permitido."}, HTTPStatus.BAD_REQUEST)
                return

            apple_script = (
                'tell application "Terminal"\n'
                '  activate\n'
                f'  do script "{ssh_cmd}"\n'
                'end tell'
            )
            try:
                subprocess.Popen(["osascript", "-e", apple_script])
                self.send_json({"ok": True, "command": ssh_cmd})
            except Exception as exc:
                self.send_json({"error": str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)
            return

        if path == "/api/open-smb":
            smb_url = str(body.get("url", "")).strip()
            data = load_data()
            allowed_smb = {
                share["url"]
                for srv in data.get("servers", [])
                for share in srv.get("smbShares", [])
            }
            if smb_url not in allowed_smb:
                self.send_json({"error": "Recurso SMB no registrado."}, HTTPStatus.BAD_REQUEST)
                return
            try:
                subprocess.Popen(["open", smb_url])
                self.send_json({"ok": True, "url": smb_url})
            except Exception as exc:
                self.send_json({"error": str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)
            return

        self.send_error(HTTPStatus.NOT_FOUND, "Ruta no encontrada")

    def do_PUT(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path != "/api/service":
            self.send_error(HTTPStatus.NOT_FOUND, "Ruta no encontrada")
            return

        try:
            body = self.read_json_body()
        except Exception:
            self.send_json({"error": "JSON inválido"}, HTTPStatus.BAD_REQUEST)
            return

        service_id = str(body.get("id", "")).strip()
        target_server_id = str(body.get("serverId", "")).strip()
        name = str(body.get("name", "")).strip()
        url = str(body.get("url", "")).strip()

        if not service_id or not target_server_id or not name or not validate_http_url(url):
            self.send_json(
                {"error": "Completa servidor, nombre y una URL válida (http:// o https://)."},
                HTTPStatus.BAD_REQUEST,
            )
            return

        alt_url = str(body.get("altUrl", "")).strip()
        if alt_url and not validate_http_url(alt_url):
            self.send_json({"error": "La URL alternativa debe empezar con http:// o https://."}, HTTPStatus.BAD_REQUEST)
            return

        data = load_data()
        found_svc = None
        origin_server = None
        for srv in data.get("servers", []):
            for idx, svc in enumerate(srv.get("services", [])):
                if svc["id"] == service_id:
                    found_svc = svc
                    origin_server = (srv, idx)
                    break
            if found_svc:
                break

        if not found_svc or not origin_server:
            self.send_json({"error": "Servicio no encontrado."}, HTTPStatus.NOT_FOUND)
            return

        dest_server = next((s for s in data.get("servers", []) if s["id"] == target_server_id), None)
        if not dest_server:
            self.send_json({"error": "Servidor destino no encontrado."}, HTTPStatus.NOT_FOUND)
            return

        parsed_url = urllib.parse.urlparse(url)
        updated: dict[str, Any] = {
            "id": service_id,
            "name": name,
            "description": str(body.get("description", "")).strip(),
            "url": url,
            "port": derive_port_label(url, str(body.get("port", ""))),
            "category": str(body.get("category", "app")).strip() or "app",
            "isMasterPanel": bool(body.get("isMasterPanel", False)),
        }
        if alt_url:
            updated["altUrl"] = alt_url
            updated["altLabel"] = str(body.get("altLabel", "")).strip() or urllib.parse.urlparse(alt_url).netloc
        note = str(body.get("note", "")).strip()
        if note:
            updated["note"] = note
        if parsed_url.hostname and parsed_url.hostname.startswith("192.168.") and parsed_url.port:
            updated["checkHost"] = parsed_url.hostname
            updated["checkPort"] = parsed_url.port
        else:
            updated["checkUrl"] = url

        orig_srv, orig_idx = origin_server
        if orig_srv["id"] == dest_server["id"]:
            orig_srv["services"][orig_idx] = updated
        else:
            orig_srv["services"].pop(orig_idx)
            dest_server.setdefault("services", []).append(updated)

        save_data(data)
        self.send_json({"ok": True, "service": updated, "config": data})

    def do_DELETE(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path != "/api/service":
            self.send_error(HTTPStatus.NOT_FOUND, "Ruta no encontrada")
            return

        params = urllib.parse.parse_qs(parsed.query)
        service_id = (params.get("id") or [""])[0].strip()
        if not service_id:
            self.send_json({"error": "Falta el id del servicio."}, HTTPStatus.BAD_REQUEST)
            return

        data = load_data()
        removed = False
        for srv in data.get("servers", []):
            before = len(srv.get("services", []))
            srv["services"] = [s for s in srv.get("services", []) if s["id"] != service_id]
            if len(srv["services"]) < before:
                removed = True
                break

        if not removed:
            self.send_json({"error": "Servicio no encontrado."}, HTTPStatus.NOT_FOUND)
            return

        save_data(data)
        self.send_json({"ok": True, "config": data})


def main() -> None:
    server = ThreadingHTTPServer((HOST, PORT), HubHandler)
    print(f"Central de Servidores escuchando en http://{HOST}:{PORT}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
