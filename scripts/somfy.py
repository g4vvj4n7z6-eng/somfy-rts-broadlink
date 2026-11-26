"""Somfy RTS frames for the Broadlink RM4 Pro: decode a learned press, build new ones.

Somfy RTS uses rolling codes, so a replayed press is ignored. Instead the RM4 acts as a
NEW remote (own address, own counter) that is paired once with PROG. Frame layout:
key | cmd<<4 + checksum | rolling code (2 bytes, big-endian) | address (3 bytes), each byte
XOR-ed with the previous one, sent as Manchester at 640 us per half-bit (rising edge = 1).
"""
from __future__ import annotations

import base64

UNIT_US = 269 / 8192 * 1000  # one Broadlink RF tick = 32.84 us
HALF_US = 640
SW_SYNC_HIGH_US = 4550
COMMANDS = {"stop": 0x1, "up": 0x2, "down": 0x4, "prog": 0x8}


# ---- Broadlink packet <-> pulse list ------------------------------------------

RM4_BYTE1 = 0xC0
SOMFY_CARRIER_KHZ = 433_420
SOMFY_TYPE = 0xB0  # RM4 Pro first byte for a 433.42 MHz packet


def is_rm4_rf(packet: bytes) -> bool:
    """RM4 Pro RF packets: type, 0xC0, length, then the carrier in kHz (bytes 4-7)."""
    khz = int.from_bytes(packet[4:8], "little")
    return packet[1] == RM4_BYTE1 and 300_000 <= khz <= 950_000


def carrier_khz(packet: bytes) -> int | None:
    return int.from_bytes(packet[4:8], "little") if is_rm4_rf(packet) else None


def packet_pulses(packet: bytes) -> list[int]:
    """Pulse lengths in microseconds, starting with a HIGH pulse."""
    length = int.from_bytes(packet[2:4], "little")
    start = 8 if is_rm4_rf(packet) else 4
    body, pulses, i = packet[start : 4 + length], [], 0
    while i < len(body):
        if body[i] == 0:
            pulses.append(int.from_bytes(body[i + 1 : i + 3], "big"))
            i += 3
        else:
            pulses.append(body[i])
            i += 1
    return [round(p * UNIT_US) for p in pulses]


def pulses_packet(pulses_us: list[int], header: int, repeats: int) -> bytes:
    body = bytearray()
    for us in pulses_us:
        ticks = max(1, round(us / UNIT_US))
        body += bytes([ticks]) if ticks < 256 else b"\x00" + ticks.to_bytes(2, "big")
    return bytes([header, repeats]) + len(body).to_bytes(2, "little") + bytes(body)


def rm4_rf_packet(pulses_us: list[int], carrier_khz: int = SOMFY_CARRIER_KHZ,
                  type_byte: int = SOMFY_TYPE) -> bytes:
    """RM4 Pro RF packet: the device transmits on the carrier written in bytes 4-7."""
    body = bytearray(carrier_khz.to_bytes(4, "little"))
    for us in pulses_us:
        ticks = max(1, round(us / UNIT_US))
        body += bytes([ticks]) if ticks < 256 else b"\x00" + ticks.to_bytes(2, "big")
    return bytes([type_byte, RM4_BYTE1]) + len(body).to_bytes(2, "little") + bytes(body)


# ---- frame bytes ------------------------------------------------------------

def checksum(frame: bytes) -> int:
    c = 0
    for b in frame:
        c ^= b ^ (b >> 4)
    return c & 0xF


def build_frame(cmd: str, rolling: int, address: int, key: int = 0xA7) -> bytes:
    raw = bytearray([key, COMMANDS[cmd] << 4, rolling >> 8 & 0xFF, rolling & 0xFF,
                     address >> 16 & 0xFF, address >> 8 & 0xFF, address & 0xFF])
    raw[1] |= checksum(raw)
    for i in range(1, 7):  # obfuscation
        raw[i] ^= raw[i - 1]
    return bytes(raw)


def unscramble(frame: bytes) -> bytes:
    plain = bytearray(frame)
    for i in range(6, 0, -1):
        plain[i] ^= frame[i - 1]
    return bytes(plain)


# ---- decode a learned press ---------------------------------------------------

def decode(packet: bytes) -> dict:
    pulses = packet_pulses(packet)
    # level timeline: (start_us, end_us, level)
    spans, t = [], 0
    for idx, us in enumerate(pulses):
        spans.append((t, t + us, idx % 2 == 0))
        t += us
    sync = next(s for s in spans if s[2] and 4000 < s[1] - s[0] < 6000)
    start = sync[1] + HALF_US  # software sync low, then data

    def level(at: float) -> bool:
        return next(s[2] for s in spans if s[0] <= at < s[1])

    bits = []
    for n in range(56):
        first = level(start + n * 2 * HALF_US + HALF_US / 2)
        second = level(start + n * 2 * HALF_US + 3 * HALF_US / 2)
        bits.append(1 if (not first and second) else 0)
    frame = bytes(int("".join(map(str, bits[i : i + 8])), 2) for i in range(0, 56, 8))
    plain = unscramble(frame)
    return {
        "key": plain[0],
        "cmd": plain[1] >> 4,
        "checksum_ok": checksum(plain[:1] + bytes([plain[1] & 0xF0]) + plain[2:]) == plain[1] & 0xF,
        "rolling": int.from_bytes(plain[2:4], "big"),
        "address": int.from_bytes(plain[4:7], "big"),
    }


# ---- encode a new press ---------------------------------------------------------

def frame_pulses(frame: bytes, first: bool) -> list[int]:
    """One RTS frame as alternating HIGH/LOW pulses (starts HIGH, ends LOW)."""
    levels: list[tuple[bool, int]] = []
    if first:
        levels += [(True, 9415), (False, 89565)]  # wake-up
    for _ in range(2 if first else 7):  # hardware sync
        levels += [(True, 4 * HALF_US), (False, 4 * HALF_US)]
    levels += [(True, SW_SYNC_HIGH_US), (False, HALF_US)]
    for byte in frame:
        for bit in range(7, -1, -1):
            one = byte >> bit & 1
            levels += [(not one, HALF_US), (bool(one), HALF_US)]
    levels.append((False, 30415))  # inter-frame gap
    merged: list[list] = []
    for lvl, us in levels:  # join equal neighbours so the list alternates
        if merged and merged[-1][0] == lvl:
            merged[-1][1] += us
        else:
            merged.append([lvl, us])
    if not merged[0][0]:
        merged.insert(0, [True, 1])
    return [us for _, us in merged]


def build_packet(cmd: str, rolling: int, address: int, header: int, frames: int = 4) -> bytes:
    frame = build_frame(cmd, rolling, address)
    pulses = frame_pulses(frame, first=True)
    for _ in range(frames - 1):
        pulses += frame_pulses(frame, first=False)
    return pulses_packet(pulses, header, repeats=0)


def b64(packet: bytes) -> str:
    return base64.b64encode(packet).decode()


# ---- encode in the RM4's own captured timing style -----------------------------
# Measured from a held Telis press recorded by an RM4 Pro at 433.42 MHz.
RM4_PREAMBLE_US = [10902, 7093, 2594, 2693, 2561, 2660]  # wake-up + 2 hardware syncs, as captured
RM4_HW_SYNC_US = (2610, 2640)
RM4_SW_SYNC_HIGH_US = 5040
RM4_HALF_US = {True: 661, False: 688}
RM4_GAP_US = 28100
RM4_FRAMES = 12


def rm4_style_pulses(frame: bytes, frames: int = RM4_FRAMES) -> list[int]:
    levels: list[tuple[bool, int]] = []
    for n in range(frames):
        if n:
            levels += [(True, RM4_HW_SYNC_US[0]), (False, RM4_HW_SYNC_US[1])] * 7
        levels += [(True, RM4_SW_SYNC_HIGH_US), (False, RM4_HALF_US[False])]
        for byte in frame:
            for bit in range(7, -1, -1):
                one = bool(byte >> bit & 1)
                levels += [(not one, RM4_HALF_US[not one]), (one, RM4_HALF_US[one])]
        levels.append((False, RM4_GAP_US))
    merged: list[list] = []
    for lvl, us in levels:
        if merged and merged[-1][0] == lvl:
            merged[-1][1] += us
        else:
            merged.append([lvl, us])
    return RM4_PREAMBLE_US + [us for _, us in merged]


PROG_FRAMES = 4  # a short PROG tap; a long one can mean something else to the motor


def rm4_packet(cmd: str, rolling: int, address: int, key: int = 0xA8) -> bytes:
    frames = PROG_FRAMES if cmd == "prog" else RM4_FRAMES
    return rm4_rf_packet(rm4_style_pulses(build_frame(cmd, rolling, address, key), frames))


def decode_frames(packet: bytes) -> list[dict]:
    """Every RTS frame in an RM4 packet, decoded edge by edge (robust to the RM4's stretched pulses)."""
    pulses, found = packet_pulses(packet), []
    for i, us in enumerate(pulses):
        if not (i % 2 == 0 and 4000 < us < 6000):  # software sync (HIGH)
            continue
        halves: list[bool] = []
        for j in range(i + 1, len(pulses)):
            n = round(pulses[j] / 650)
            is_high = (j - i) % 2 == 0
            if n > 2:
                halves.append(is_high)
                break
            halves += [is_high] * n
        halves = halves[1:]  # drop the software-sync LOW half
        if len(halves) < 112:
            continue
        bits = [1 if (not halves[2 * k] and halves[2 * k + 1]) else 0 for k in range(56)]
        frame = bytes(int("".join(map(str, bits[k:k + 8])), 2) for k in range(0, 56, 8))
        plain = unscramble(frame)
        found.append({
            "key": plain[0],
            "cmd": plain[1] >> 4,
            "rolling": int.from_bytes(plain[2:4], "big"),
            "address": int.from_bytes(plain[4:7], "big"),
            "checksum_ok": checksum(plain[:1] + bytes([plain[1] & 0xF0]) + plain[2:]) == plain[1] & 0xF,
        })
    return found
