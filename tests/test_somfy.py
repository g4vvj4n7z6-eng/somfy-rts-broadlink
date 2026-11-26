import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import somfy  # noqa: E402

ADDRESS = 0x123456


@pytest.mark.parametrize("cmd", ["up", "down", "stop"])
def test_generated_packet_round_trips(cmd):
    packet = somfy.rm4_packet(cmd, 2455, ADDRESS, 0xA1)
    assert packet[:2] == b"\xb0\xc0"
    assert somfy.carrier_khz(packet) == 433_420
    frames = somfy.decode_frames(packet)
    assert len(frames) == somfy.RM4_FRAMES
    assert {(f["cmd"], f["rolling"], f["address"], f["key"], f["checksum_ok"]) for f in frames} == {
        (somfy.COMMANDS[cmd], 2455, ADDRESS, 0xA1, True)
    }


@pytest.mark.parametrize("nibble", range(16))
def test_every_key_nibble_round_trips(nibble):
    frame = somfy.build_frame("down", 77, ADDRESS, 0xA0 | nibble)
    packet = somfy.rm4_rf_packet(somfy.rm4_style_pulses(frame, 4))
    decoded = somfy.decode_frames(packet)
    assert len(decoded) == 4
    assert all(f["key"] == 0xA0 | nibble and f["checksum_ok"] and f["rolling"] == 77 for f in decoded)


def test_prog_is_a_short_press():
    assert len(somfy.decode_frames(somfy.rm4_packet("prog", 1, ADDRESS))) == somfy.PROG_FRAMES


def test_length_field_covers_carrier_and_timings():
    packet = somfy.rm4_packet("up", 1, ADDRESS)
    assert int.from_bytes(packet[2:4], "little") == len(packet) - 4


def test_custom_carrier_is_written_to_bytes_4_to_7():
    packet = somfy.rm4_rf_packet([500, 500], carrier_khz=433_300)
    assert somfy.carrier_khz(packet) == 433_300


def test_unscramble_inverts_obfuscation():
    frame = somfy.build_frame("up", 0x1234, ADDRESS, 0xA7)
    plain = somfy.unscramble(frame)
    assert plain[0] == 0xA7
    assert plain[2:4] == b"\x12\x34"
    assert int.from_bytes(plain[4:7], "big") == ADDRESS
