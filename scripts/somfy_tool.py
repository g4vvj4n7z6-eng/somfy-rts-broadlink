"""Command-line helper for Somfy RTS through a Broadlink RM4 Pro (run next to somfy.py).

  python somfy_tool.py new <remote> [state.json]          create a remote with a random address, counter 1
  python somfy_tool.py send <remote> <up|down|stop|prog> [state.json]   next code, all 16 keys
  python somfy_tool.py probe <remote> <cmd> <rolling> [state.json]       EXPLICIT old code, state untouched
  python somfy_tool.py decode <base64 packet>             decode a learned RM4 capture of a Somfy remote

Needs RMB_HOST (RM4 IP) for send/probe. `probe` is safe for motors that already heard newer codes:
they ignore it. It exists to find a motor whose counter fell more than ~100 codes behind.
"""
from __future__ import annotations

import base64
import json
import os
import secrets
import sys
import time
from pathlib import Path

import somfy

FRAMES = 4
GAP_S = 0.2


def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def save(path: Path, state: dict) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2), encoding="utf-8")
    tmp.replace(path)


def transmit(cmd: str, rolling: int, address: int) -> None:
    import broadlink  # only needed when actually sending

    dev = broadlink.hello(os.environ["RMB_HOST"], timeout=5)
    dev.auth()
    frames = somfy.PROG_FRAMES if cmd == "prog" else FRAMES
    for nibble in range(16):
        pulses = somfy.rm4_style_pulses(somfy.build_frame(cmd, rolling, address, 0xA0 | nibble), frames)
        dev.send_data(somfy.rm4_rf_packet(pulses))
        time.sleep(sum(pulses) / 1_000_000 + GAP_S)


def main(argv: list[str]) -> None:
    if len(argv) < 2:
        raise SystemExit(__doc__)
    action = argv[0]
    if action == "decode":
        for frame in somfy.decode_frames(base64.b64decode(argv[1])):
            print({k: hex(v) if k in ("key", "address") else v for k, v in frame.items()})
        return
    remote = argv[1]
    default_state = Path("somfy_state.json")
    if action == "new":
        path = Path(argv[2]) if len(argv) > 2 else default_state
        state = load(path)
        if remote in state:
            raise SystemExit(f"{remote} already exists; never reset a paired remote's counter")
        save(path, {**state, remote: {"address": secrets.randbelow(0xFFFFFF - 0x100000) + 0x100000, "rolling": 1}})
        print(f"created {remote}; now hold PROG on a paired remote until the blind jogs, then: send {remote} prog")
        return
    if action == "send":
        cmd = argv[2]
        path = Path(argv[3]) if len(argv) > 3 else default_state
        state = load(path)
        entry = state[remote]
        rolling = entry["rolling"]
        save(path, {**state, remote: {**entry, "rolling": rolling + 1}})  # saved BEFORE sending
        transmit(cmd, rolling, entry["address"])
        print(f"{remote} {cmd} #{rolling}")
        return
    if action == "probe":
        cmd, rolling = argv[2], int(argv[3])
        path = Path(argv[4]) if len(argv) > 4 else default_state
        transmit(cmd, rolling, load(path)[remote]["address"])
        print(f"{remote} {cmd} #{rolling} (explicit, state untouched)")
        return
    raise SystemExit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
