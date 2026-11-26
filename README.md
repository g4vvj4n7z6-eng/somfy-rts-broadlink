# somfy-rts-broadlink

Control **Somfy RTS** blinds (Telis / Situo remotes, 433.42 MHz) from a **Broadlink RM4 Pro**,
and a Claude Code skill that knows how to fix them when they stop obeying.

Learned Somfy buttons work once and then never again because RTS uses rolling codes. This
repo generates fresh frames with the next counter and makes the RM4 Pro transmit them on
433.42 MHz.

What's here:
- `scripts/somfy.py`: RTS frame encoder/decoder plus the RM4 Pro RF packet format (carrier in bytes 4-7)
- `scripts/rmbridge.py`: a tiny token-protected HTTP bridge for Homebridge / Home Assistant
- `scripts/somfy_tool.py`: CLI to create a remote, pair it, send, probe old codes, decode captures
- `SKILL.md`: the hard-won facts and the troubleshooting order (also a Claude Code skill)

Key findings, all checked with a camera on real motors:
- The motors **check the key nibble**. Sending one rolling code under **all 16 key nibbles**
  turned "works 1 time in 4" into "works every time".
- Sending that sweep **twice with the same code** rescues a motor that missed the first.
- A blind that ignores DOWN while it's up has usually **lost its position**: send UP, then DOWN.

## Install as a Claude Code skill

```bash
git clone https://github.com/g4vvj4n7z6-eng/somfy-rts-broadlink ~/.claude/skills/somfy-rts-broadlink
```

## Tests

```bash
pip install pytest && pytest -q
```

MIT licensed. Not affiliated with Somfy or Broadlink.
