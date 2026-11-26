---
name: somfy-rts-broadlink
description: Control Somfy RTS blinds, awnings and shades (Telis, Situo remotes, 433.42 MHz) from a Broadlink RM4 Pro, and fix them when they stop obeying. TRIGGER when the user wants Somfy blinds in Home Assistant / Homebridge / HomeKit through a Broadlink, says a learned Somfy button "worked once and never again", says only SOME blinds respond, one blind is left behind, blinds respond "1 time in 4", or asks how to pair a Broadlink as a Somfy remote. Includes a tested frame encoder, an HTTP bridge, a CLI, and the troubleshooting order that actually found the faults.
---

# Somfy RTS through a Broadlink RM4 Pro

Somfy RTS uses **rolling codes**: every press carries a counter, and a motor ignores any
counter it has already seen. So **learning a button in the Broadlink app and replaying it
works once, then never again.** The fix is to generate fresh frames with the next counter.
The RM4 Pro can transmit them, because you can write the carrier frequency into the packet.

Files in this skill:
- `scripts/somfy.py`: frame builder and decoder, plus RM4 Pro RF packet writer. No dependencies.
- `scripts/rmbridge.py`: a small HTTP bridge (`/somfy/<remote>/<up|down|stop>`) for Homebridge, Home Assistant or curl.
- `scripts/somfy_tool.py`: CLI: `new`, `send`, `probe` (explicit old code), `decode`.
- `tests/test_somfy.py`: run it with `pytest` before changing the encoder.

## Facts that cost days to learn

1. **Frame:** 7 bytes: `key | cmd<<4 + checksum | rolling (2 bytes BE) | address (3 bytes)`.
   Each byte is XOR-ed with the previous one, then sent as Manchester at ~640 µs per half-bit.
   Commands: stop/my=0x1, up=0x2, down=0x4, prog=0x8.
2. **RM4 Pro RF packet:** byte 0 = type (0xB0 for 433.42), byte 1 = 0xC0, bytes 2-3 = length,
   **bytes 4-7 = carrier in kHz, little-endian (433420)**. The device transmits on that carrier.
   On 433.92 (the RM4 default) Somfy motors do nothing.
3. **Don't trust the RM4's frequency sweep for Somfy** (it can report ~305 MHz). Learn with
   `find_rf_packet(frequency=433.42)`.
4. **The motors check the key nibble** (low 4 bits of byte 0, high nibble 0xA). The commonly
   copied `(rolling + offset) & 0xF` rule was right only about 1 time in 4. That shows up as
   "random" blinds that respond to some presses and not others. **Fix: send ONE rolling code
   under all 16 key nibbles** (16 short packets, ~13 s). Every motor accepts one of them, and
   only one code is used up. More repeats of the same frame, a wake-up pulse or other carriers
   (433.30-433.65) never helped.
5. **Send the whole 16-key sweep twice with the same code** (~26 s). A motor that missed the
   first sweep catches the second, and a motor that already moved ignores the repeat.
6. **Motor window ~100 codes ahead.** Never jump the counter by more than ~50. Save the next
   counter to disk **before** transmitting, so a crash can't reuse a code.
7. **Sharing an address with a physical remote:** if the bridge copies a Telis channel's
   address, the two share one counter on the motor and whichever is higher wins. The other
   one goes dead once it falls ~100 behind. A separate address paired with PROG avoids
   that. Pairing: hold PROG on an already-paired remote's **individual** channel until the
   blind jogs, then send `prog` from the new address within ~2 min. Pairing from a Telis
   "all" channel jogs the blind but does not add the remote.
8. **Never leave the RM4 in RF learning mode** (e.g. a listener thread that watches the
   physical remote). In that mode its Somfy sends silently fail while other RF still works.
9. **Long commands need long client timeouts:** use 60 s, not the 5-10 s default.

## When ONE blind is left behind: check in this order

Use a camera if you can't see the room yourself. A phone on a stand taking a still every
10-20 s, compared region by region, is enough. Don't trust anyone's report of "it didn't
move" from another room.

1. **Can the motor move at all? Use its OWN channel on the physical remote.** Press down.
   If nothing happens even there, it's not the bridge, so go to step 2.
2. **Lost position (most likely when it ignores only DOWN while it sits at the top).**
   The motor thinks it's already at its lower limit, so it ignores DOWN from every remote.
   **Send UP, let it rest ~1-2 min, then DOWN.** Pressing up/down a few times on its own
   channel does the same. This was the real cause after hours of radio and counter tests.
   It looks exactly like a reception problem.
3. **Counter behind by more than the window?** Use `somfy_tool.py probe <remote> down <n>`
   with OLD codes, stepping back by 30 (state untouched; motors that are up to date ignore
   them). If one moves the blind, its counter was behind; the next normal send works again.
4. **Key nibble:** make sure every send covers all 16 keys (fact 4).
5. **Only then** look at the carrier (433.30-433.65), the RM4's position, or interference.
6. **Thermal cut-out:** after many runs in a row a motor stops for 10-20 min. Rest motors
   ~2 min between test movements; one full travel takes ~40 s.

## Setup

```bash
pip install broadlink==0.19.0
cd scripts
python somfy_tool.py new blinds                     # random address, counter 1 -> somfy_state.json
# hold PROG on a paired remote's individual channel until the blind jogs, then within 2 minutes:
RMB_HOST=<rm4-ip> python somfy_tool.py send blinds prog
RMB_HOST=<rm4-ip> python somfy_tool.py send blinds down
```

Bridge (Docker, host network, binds to 127.0.0.1 only):

```bash
RMB_TOKEN=$(openssl rand -hex 24) RMB_HOST=<rm4-ip> RMB_DATA=$PWD python scripts/rmbridge.py
curl -X POST -H "Authorization: Bearer $RMB_TOKEN" http://127.0.0.1:3008/somfy/blinds/down
```

`/status` returns the last direction sent per remote. RTS gives no feedback, so a HomeKit
or Home Assistant cover should poll this and show it as the state. Keep the state file in
one place only: two machines sending from two copies of the counter will clash.
