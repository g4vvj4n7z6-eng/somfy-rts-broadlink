"""Local HTTP bridge: Somfy RTS blinds (and any learned IR/RF code) through a Broadlink RM4 Pro.

Listens on 127.0.0.1 only; every request needs the bearer token in RMB_TOKEN.

POST /somfy/<remote>/<up|down|stop>   Somfy RTS command with the next rolling code
POST /send/<name>[?times=2&gap_ms=1500]  learned code from codes.json ({"name": {"b64": "..."}})
POST /status                          last direction sent per remote, e.g. {"blinds": "down"}
POST /health                          RM4 reachable?

Environment: RMB_TOKEN (required), RMB_HOST (RM4 IP, required), RMB_PORT (default 3008),
RMB_DATA (folder holding somfy_state.json / codes.json / last.json, default /data).
"""
from __future__ import annotations

import base64
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import broadlink

import somfy

TOKEN = os.environ["RMB_TOKEN"]
HOST = os.environ["RMB_HOST"]
PORT = int(os.environ.get("RMB_PORT", "3008"))
DATA = Path(os.environ.get("RMB_DATA", "/data"))
CODES_PATH = DATA / "codes.json"
SOMFY_STATE = DATA / "somfy_state.json"
LAST_PATH = DATA / "last.json"
SOMFY_COMMANDS = {"up", "down", "stop"}

# The motors check the frame's key nibble (first byte 0xA?) and no simple formula predicts it.
# Sending ONE rolling code under all 16 key nibbles moves every motor and spends one code.
SOMFY_KEYS = range(16)
SOMFY_FRAMES = 4      # RTS frames per packet (~0.6 s of radio)
SOMFY_GAP_S = 0.2     # silence after each packet's airtime
SOMFY_SWEEPS = 2      # whole sweep twice with the SAME code: a motor that missed the first gets a second chance
MAX_TIMES = 5
MAX_GAP_MS = 5000
LOCK = threading.Lock()  # the RM4 handles one command at a time


def rm4():
    dev = broadlink.hello(HOST, timeout=5)
    dev.auth()
    return dev


def read_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def write_json(path: Path, data: dict) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    tmp.replace(path)


def read_entry(remote: str) -> dict:
    return read_json(SOMFY_STATE)[remote]


def write_next(remote: str, next_rolling: int) -> None:
    """Save the next counter atomically; never lowers it."""
    state = read_json(SOMFY_STATE)
    entry = state[remote]
    write_json(SOMFY_STATE, {**state, remote: {**entry, "rolling": max(entry["rolling"], next_rolling)}})


def send_somfy(remote: str, cmd: str) -> int:
    """One rolling code under every key nibble. The counter is saved BEFORE sending, so a crash
    mid-send can never make the bridge reuse a code."""
    with LOCK:
        entry = read_entry(remote)
        rolling = entry["rolling"]
        write_next(remote, rolling + 1)
        if cmd in ("up", "down"):
            write_json(LAST_PATH, {**read_json(LAST_PATH), remote: cmd})
        dev = rm4()
        for _sweep in range(SOMFY_SWEEPS):
            for nibble in SOMFY_KEYS:
                frame = somfy.build_frame(cmd, rolling, entry["address"], 0xA0 | nibble)
                pulses = somfy.rm4_style_pulses(frame, SOMFY_FRAMES)
                dev.send_data(somfy.rm4_rf_packet(pulses))
                time.sleep(sum(pulses) / 1_000_000 + SOMFY_GAP_S)
    print(f"somfy {remote} {cmd} #{rolling}", flush=True)
    return rolling


def send_code(name: str, times: int, gap_ms: int) -> None:
    packet = base64.b64decode(read_json(CODES_PATH)[name]["b64"])
    with LOCK:
        dev = rm4()
        for i in range(times):
            if i:
                time.sleep(gap_ms / 1000)
            dev.send_data(packet)


def bounded(query: dict, key: str, default: int, low: int, top: int) -> int:
    try:
        return max(low, min(top, int(query.get(key, [default])[0])))
    except ValueError:
        return default


class Handler(BaseHTTPRequestHandler):
    def reply(self, code: int, body: dict) -> None:
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self) -> None:
        if self.headers.get("Authorization") != f"Bearer {TOKEN}":
            return self.reply(401, {"error": "unauthorized"})
        url = urlparse(self.path)
        parts = url.path.strip("/").split("/")
        try:
            if parts == ["health"]:
                with LOCK:
                    rm4()
                return self.reply(200, {"ok": True})
            if parts == ["status"]:
                return self.reply(200, read_json(LAST_PATH))
            if len(parts) == 3 and parts[0] == "somfy":
                remotes = read_json(SOMFY_STATE)
                if parts[1] not in remotes or parts[2] not in SOMFY_COMMANDS:
                    return self.reply(404, {"error": "use /somfy/<remote>/<up|down|stop>", "remotes": sorted(remotes)})
                code = send_somfy(parts[1], parts[2])
                return self.reply(200, {"ok": True, "sent": f"{parts[1]} {parts[2]}", "code": code})
            codes = read_json(CODES_PATH)
            if len(parts) != 2 or parts[0] != "send" or parts[1] not in codes:
                return self.reply(404, {"error": "use /send/<name>", "codes": sorted(codes)})
            query = parse_qs(url.query)
            times = bounded(query, "times", 1, 1, MAX_TIMES)
            send_code(parts[1], times, bounded(query, "gap_ms", 1500, 0, MAX_GAP_MS))
            return self.reply(200, {"ok": True, "sent": parts[1], "times": times})
        except Exception as exc:  # noqa: BLE001 - RM4 offline / timeout: report, keep serving
            print(f"error {self.path}: {exc}", flush=True)
            return self.reply(502, {"ok": False, "error": "RM4 not reachable or send failed"})

    def log_message(self, fmt: str, *args) -> None:
        print(f"{self.address_string()} {fmt % args}", flush=True)


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
