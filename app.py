"""Local-only browser UI for CS:GO scene recording."""

import argparse
import json
import os
import signal
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from director import Director
from argparse import ArgumentTypeError
from probe import HEADER, decode_field, identifier


UI = Path(__file__).with_name("index.html")


def demo_info(project):
    root = Path(project["server_root"]).expanduser().resolve()
    name = identifier(project["demo"])
    expected_map = identifier(project["map"])
    path = root / "csgo" / (name + ".dem")
    with path.open("rb") as file:
        header = file.read(HEADER.size)
    if len(header) != HEADER.size:
        raise ValueError("Demo header is incomplete")
    magic, protocol, network, server, client, map_name, game, seconds, ticks, frames, signon = HEADER.unpack(header)
    import math
    if magic != b"HL2DEMO\0" or decode_field(game) != "csgo" or decode_field(map_name) != expected_map:
        raise ValueError("Not a CS:GO Source 1 demo for this scene/map")
    if not math.isfinite(seconds) or seconds <= 0 or ticks <= 0 or frames <= 0 or signon <= 0:
        raise ValueError("Demo header has invalid playback metadata")
    return {"path": str(path), "size": path.stat().st_size, "map": expected_map,
            "seconds": round(seconds, 2), "ticks": ticks, "protocol": protocol,
            "warning": "Header check only. Open the .dem in CS:GO to confirm GOTV and POV."}


def save_project(data):
    root = Path(data["server_root"]).expanduser().resolve()
    map_name, name = identifier(data["map"]), identifier(data["demo"])
    client_app_id = int(data["client_app_id"])
    if client_app_id not in (730, 4465480):
        raise ValueError("Choose legacy 730 or standalone 4465480")
    project = Path(data["project_path"]).expanduser().resolve()
    if project.suffix.lower() != ".json":
        raise ValueError("Project path must end with .json")
    if project.is_relative_to(root):
        raise ValueError("Store the project outside the game/server folder")
    if not project.parent.is_dir():
        raise ValueError("Project directory does not exist")
    content = {"application": "vertexbest", "schema_version": 1, "server_root": str(root), "map": map_name, "demo": name, "client_app_id": client_app_id}
    if project.exists():
        existing = json.loads(project.read_text(encoding="utf-8"))
        if not isinstance(existing, dict):
            raise ValueError("Not a Vertexbest project")
        if existing.get("application") != "vertexbest" or existing.get("schema_version") != 1:
            raise ValueError("Refusing to overwrite a project not created by this app")
        content.update({k: v for k, v in existing.items() if k not in content})
    temp = project.with_name(project.name + ".tmp")
    if temp.exists():
        raise FileExistsError(f"Temporary file already exists: {temp}")
    try:
        with temp.open("x", encoding="utf-8") as file:
            json.dump(content, file, indent=2, ensure_ascii=False)
            file.write("\n")
        os.replace(temp, project)
    finally:
        temp.unlink(missing_ok=True)
    return content


class Handler(BaseHTTPRequestHandler):
    director = Director()
    lock = threading.Lock()

    def _send(self, status, payload):
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if self.headers.get("Host") != f"127.0.0.1:{self.server.server_port}":
            self._send(403, {"error": "Only local app requests are allowed"})
            return
        if urlparse(self.path).path == "/":
            raw = UI.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Security-Policy", "frame-ancestors 'none'")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)
        elif self.path == "/api/status":
            with self.lock:
                self._send(200, self.director.status())
        else:
            self._send(404, {"error": "Not found"})

    def do_POST(self):
        origin = self.headers.get("Origin")
        expected = f"http://127.0.0.1:{self.server.server_port}"
        if origin != expected or self.headers.get("Host") != f"127.0.0.1:{self.server.server_port}":
            self._send(403, {"error": "Only local app requests are allowed"})
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self._send(400, {"error": "Invalid request length"})
            return
        if size < 0 or size > 8192:
            self._send(413, {"error": "Request too large"})
            return
        try:
            data = json.loads(self.rfile.read(size))
            with self.lock:
                action = urlparse(self.path).path
                if action == "/api/load":
                    path = Path(data["project_path"]).expanduser().resolve()
                    project = json.loads(path.read_text(encoding="utf-8"))
                    if not isinstance(project, dict):
                        raise ValueError("Not a Vertexbest project")
                    if project.get("application") != "vertexbest" or project.get("schema_version") != 1:
                        raise ValueError("Not a Vertexbest project")
                    response = {"project": project}
                elif action == "/api/save":
                    response = {"project": save_project(data)}
                elif action == "/api/start":
                    project = save_project(data)
                    response = {"message": self.director.start(project["server_root"], project["map"], project["demo"], client_app_id=project["client_app_id"])}
                elif action == "/api/record":
                    response = {"message": self.director.record()}
                elif action == "/api/stop-record":
                    response = {"message": self.director.stop_record()}
                elif action == "/api/verify":
                    response = {"demo": demo_info(data)}
                elif action == "/api/stop":
                    response = {"message": self.director.stop()}
                else:
                    self._send(404, {"error": "Unknown action"})
                    return
            self._send(200, response)
        except (KeyError, ValueError, OSError, RuntimeError, ArgumentTypeError) as exc:
            self._send(400, {"error": str(exc)})

    def log_message(self, format, *args):
        pass


def main():
    parser = argparse.ArgumentParser(description="CS:GO scene director (local UI)")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    url = f"http://127.0.0.1:{server.server_port}"
    print(f"Director running at {url} (local only). Ctrl+C to close.", flush=True)
    webbrowser.open(url)
    def shutdown_signal(signum, frame):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, shutdown_signal)
    if hasattr(signal, "SIGHUP"):
        signal.signal(signal.SIGHUP, shutdown_signal)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if Handler.director.running:
            Handler.director.stop()
        server.server_close()


if __name__ == "__main__":
    main()
