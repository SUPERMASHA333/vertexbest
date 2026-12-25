"""Local CS:GO dedicated server lifecycle and Source RCON control."""

import os
import secrets
import signal
import socket
import struct
import subprocess
import sys
import time
from pathlib import Path

from probe import identifier


class RconError(RuntimeError):
    pass


def _read_packet(sock):
    length = _read_exact(sock, 4)
    size, = struct.unpack("<i", length)
    if not 10 <= size <= 1024 * 1024:
        raise RconError("Invalid RCON packet length")
    request_id, kind = struct.unpack("<ii", _read_exact(sock, 8))
    payload = _read_exact(sock, size - 8)
    if not payload.endswith(b"\0\0"):
        raise RconError("Invalid RCON packet terminator")
    return request_id, kind, payload[:-2].decode("utf-8", "replace")


def _read_exact(sock, count):
    result = bytearray()
    while len(result) < count:
        chunk = sock.recv(count - len(result))
        if not chunk:
            raise RconError("RCON connection closed")
        result.extend(chunk)
    return bytes(result)


def _send(sock, request_id, kind, value):
    body = struct.pack("<ii", request_id, kind) + value.encode("utf-8") + b"\0\0"
    sock.sendall(struct.pack("<i", len(body)) + body)


def rcon(port, password, command, timeout=2):
    with socket.create_connection(("127.0.0.1", port), timeout=timeout) as sock:
        sock.settimeout(timeout)
        _send(sock, 1, 3, password)
        for _ in range(3):
            request_id, kind, _ = _read_packet(sock)
            if kind == 2:
                if request_id != 1:
                    raise RconError("RCON authentication failed")
                break
        else:
            raise RconError("No RCON authentication response")
        _send(sock, 2, 2, command)
        _send(sock, 3, 2, "")  # Marker: a separate command response ends this response.
        chunks = []
        while True:
            request_id, kind, content = _read_packet(sock)
            if request_id == 3:
                break
            if request_id == 2 and kind == 0:
                chunks.append(content)
            elif request_id == -1:
                raise RconError("RCON authentication lost")
        return "".join(chunks)


class Director:
    def __init__(self):
        self.process = None
        self.password = None
        self.root = None
        self.port = 27015
        self.demo = None
        self.recording = False
        self.started_at = None

    @property
    def running(self):
        return self.process is not None and self.process.poll() is None

    def start(self, server_root, map_name, demo_name, port=27015, client_app_id=730):
        if self.running:
            raise ValueError("Server already running")
        map_name, demo_name = identifier(map_name), identifier(demo_name)
        root = Path(server_root).expanduser().resolve()
        if not (root / "csgo" / "cfg").is_dir():
            raise ValueError("Select a CS:GO dedicated server root containing csgo/cfg")
        executable = root / ("srcds.exe" if sys.platform == "win32" else "srcds_run")
        if not executable.is_file():
            raise ValueError(f"Dedicated CS:GO executable not found: {executable}")
        if client_app_id not in (730, 4465480):
            raise ValueError("Unsupported CS:GO client App ID")
        steam_inf = root / "csgo" / "steam.inf"
        if steam_inf.exists():
            for line in steam_inf.read_text(encoding="utf-8", errors="replace").splitlines():
                if line.lower().startswith("appid=") and line.split("=", 1)[1].strip() != str(client_app_id):
                    raise ValueError(f"Server steam.inf {line}; selected client App ID {client_app_id}. Match the server to your CS:GO client before starting.")
        if not 1024 <= int(port) <= 65535:
            raise ValueError("Port must be between 1024 and 65535")
        password = secrets.token_urlsafe(24)
        args = [str(executable), "-game", "csgo", "-console", "-usercon",
                "-ip", "127.0.0.1", "-port", str(port),
                "+sv_lan", "1", "+rcon_password", password,
                "+tv_enable", "1", "+tv_delay", "0", "+tv_maxclients", "0",
                "+bot_quota", "0", "+game_type", "0", "+game_mode", "0",
                "+map", map_name]
        if sys.platform != "win32":
            args.insert(1, "-norestart")
        env = os.environ.copy()
        if sys.platform == "linux" and (root / "bin" / "libgcc_s.so.1").exists():
            for library in ("/lib32/libgcc_s.so.1", "/usr/lib/i386-linux-gnu/libgcc_s.so.1"):
                if Path(library).is_file():
                    env["LD_PRELOAD"] = library + (" " + env["LD_PRELOAD"] if env.get("LD_PRELOAD") else "")
                    break
        self.process = subprocess.Popen(args, cwd=root, env=env, stdin=subprocess.DEVNULL,
                                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                        start_new_session=sys.platform != "win32")
        self.root, self.password, self.port, self.demo = root, password, int(port), demo_name
        self.recording = False
        self.started_at = time.monotonic()
        return f"Server starting (PID {self.process.pid}); GOTV enabled before map load."

    def command(self, value):
        if not self.running:
            raise RuntimeError("Server not running")
        return rcon(self.port, self.password, value)

    def status(self):
        if not self.running:
            return {"running": False, "recording": False,
                    "exit_code": self.process.returncode if self.process else None}
        try:
            reply = self.command("status")
            return {"running": True, "ready": True, "recording": self.recording,
                    "port": self.port, "status": reply[:1200]}
        except (OSError, RconError) as exc:
            return {"running": True, "ready": False, "recording": self.recording,
                    "port": self.port, "status": str(exc)}

    def record(self):
        if self.recording:
            raise ValueError("Already recording")
        path = self.root / "csgo" / (self.demo + ".dem") if self.root else None
        if path and path.exists():
            raise FileExistsError(f"Refusing to overwrite an existing demo: {path}. Choose a new name.")
        status = self.status()
        if not status.get("ready"):
            raise RuntimeError("Server not ready: " + status.get("status", "not running"))
        for command in ("mp_autoteambalance 0", "mp_limitteams 0", "bot_kick", "bot_add_t", "bot_add_ct"):
            self.command(command)
        reply = self.command("tv_record " + self.demo)
        if any(s in reply.lower() for s in ("not active", "failed", "error", "already recording")):
            raise RconError(reply)
        self.recording = True
        return reply or f"Recording {self.demo}.dem started; check server console if file does not appear."

    def stop_record(self):
        if not self.recording:
            raise ValueError("No active recording")
        reply = self.command("tv_stoprecord")
        self.recording = False
        path = self.root / "csgo" / (self.demo + ".dem")
        if not path.is_file():
            raise FileNotFoundError(f"No demo found at {path}; check server logs and GOTV status. {reply}")
        return str(path)

    def stop(self):
        if not self.running:
            raise ValueError("Server not running")
        error = None
        if self.recording:
            try:
                self.stop_record()
            except (OSError, RuntimeError, ValueError) as exc:
                error = exc
        try:
            self.command("quit")
            self.process.wait(timeout=5)
        except (OSError, RconError, subprocess.TimeoutExpired):
            if sys.platform != "win32":
                os.killpg(self.process.pid, signal.SIGTERM)
            else:
                self.process.terminate()
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                if sys.platform != "win32":
                    os.killpg(self.process.pid, signal.SIGKILL)
                else:
                    self.process.kill()
                self.process.wait(timeout=5)
        if sys.platform != "win32":
            try:
                os.killpg(self.process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        if error:
            raise RuntimeError(f"Server stopped, but demo finalization failed: {error}") from error
        return "Local server stopped"
