"""
Robocol: the UDP protocol the FTC Driver Station uses to talk to the Robot Controller.

Every layout here was read from the FTC SDK 12.0 RobotCore classes
(com.qualcomm.robotcore.robocol.* and com.qualcomm.robotcore.hardware.Gamepad).
All multi-byte values are big-endian (Java ByteBuffer default).

Every packet starts with a 5-byte header:
    byte  msgType
    short payloadSize
    short sequenceNumber
PeerDiscovery is the one exception (it has its own fixed 13-byte layout).
"""

from __future__ import annotations

import itertools
import struct
import threading
from dataclasses import dataclass, field

PORT = 20884
ROBOCOL_VERSION = 124

# --- message types (RobocolParsable.MsgType) -------------------------------
EMPTY = 0
HEARTBEAT = 1
GAMEPAD = 2
PEER_DISCOVERY = 3
COMMAND = 4
TELEMETRY = 5
KEEPALIVE = 6

# --- PeerDiscovery.PeerType ------------------------------------------------
PEER_NOT_SET = 0
PEER_PEER = 1
PEER_NOT_CONNECTED_DUE_TO_PREEXISTING_CONNECTION = 3

# --- RobotState ------------------------------------------------------------
ROBOT_STATES = {
    -1: "UNKNOWN",
    0: "NOT_STARTED",
    1: "INIT",
    2: "RUNNING",
    3: "STOPPED",
    4: "EMERGENCY_STOP",
}

# --- Gamepad.Type / LegacyType ordinals ------------------------------------
TYPE_UNKNOWN = 0
TYPE_LOGITECH_F310 = 1
TYPE_XBOX_360 = 2
TYPE_SONY_PS4 = 3
TYPE_SONY_PS4_SUPPORTED_BY_KERNEL = 4
_LEGACY_FOR_TYPE = {0: 0, 1: 1, 2: 2, 3: 3, 4: 3}

# Gamepad id the SDK treats as "no physical gamepad" (Dashboard only overrides those).
GAMEPAD_ID_UNASSOCIATED = -1

STOP_OPMODE_NAME = "$Stop$Robot$"

_HEADER = struct.Struct(">BHH")
HEADER_LENGTH = _HEADER.size  # 5

_seq_lock = threading.Lock()
_seq_counter = itertools.count()


def next_sequence_number() -> int:
    with _seq_lock:
        return next(_seq_counter) & 0xFFFF


def _frame(msg_type: int, payload: bytes, seq: int) -> bytes:
    return _HEADER.pack(msg_type, len(payload), seq & 0xFFFF) + payload


def parse_header(data: bytes) -> tuple[int, int, int]:
    """Returns (msgType, payloadSize, sequenceNumber)."""
    if len(data) < HEADER_LENGTH:
        raise ValueError(f"packet too short: {len(data)} bytes")
    return _HEADER.unpack_from(data, 0)


# ===========================================================================
# PeerDiscovery
# ===========================================================================
# byte  msgType (3)
# short payload size (always 10)
# byte  robocol version (124)
# byte  peer type
# short sequence number
# byte  sdk build month
# short sdk build year
# byte  sdk major version
# byte  sdk minor version
# byte  (unused, buffer is allocated as 13 bytes and the RC rejects anything shorter)
_PEER = struct.Struct(">BHBBHBhBBx")


@dataclass
class PeerDiscovery:
    peer_type: int = PEER_PEER
    sdk_build_month: int = 9
    sdk_build_year: int = 2026
    sdk_major: int = 12
    sdk_minor: int = 0
    robocol_version: int = ROBOCOL_VERSION
    seq: int = 0

    def encode(self) -> bytes:
        return _PEER.pack(
            PEER_DISCOVERY, 10, self.robocol_version, self.peer_type,
            self.seq & 0xFFFF, self.sdk_build_month, self.sdk_build_year,
            self.sdk_major, self.sdk_minor,
        )

    @classmethod
    def decode(cls, data: bytes) -> "PeerDiscovery":
        if len(data) < _PEER.size:
            raise ValueError(f"PeerDiscovery needs {_PEER.size} bytes, got {len(data)}")
        (_t, _size, version, peer_type, seq, month, year, major, minor) = _PEER.unpack_from(data, 0)
        return cls(peer_type, month, year, major, minor, version, seq)


# ===========================================================================
# Heartbeat (DS -> RC, echoed back by the RC with t1/t2/robotState filled in)
# ===========================================================================
# long timestamp (DS nanoTime; echoed back so we can compute ping)
# byte robotState
# long t0 (DS wall clock ms), long t1, long t2
# byte tz length, tz bytes (UTF-8 IANA zone id, e.g. "Europe/Bucharest")
_HB = struct.Struct(">qbqqqB")


@dataclass
class Heartbeat:
    timestamp: int = 0
    robot_state: int = 0
    t0: int = 0
    t1: int = 0
    t2: int = 0
    timezone: str = "UTC"
    seq: int = 0

    def encode(self) -> bytes:
        tz = self.timezone.encode("utf-8")[:127]
        payload = _HB.pack(self.timestamp, self.robot_state, self.t0, self.t1, self.t2, len(tz)) + tz
        return _frame(HEARTBEAT, payload, self.seq)

    @classmethod
    def decode(cls, data: bytes) -> "Heartbeat":
        _t, _size, seq = parse_header(data)
        ts, state, t0, t1, t2, tz_len = _HB.unpack_from(data, HEADER_LENGTH)
        start = HEADER_LENGTH + _HB.size
        tz = data[start:start + tz_len].decode("utf-8", "replace")
        return cls(ts, state, t0, t1, t2, tz, seq)


# ===========================================================================
# KeepAlive
# ===========================================================================
def encode_keepalive(seq: int) -> bytes:
    return _frame(KEEPALIVE, b"\x00", seq)


# ===========================================================================
# Command
# ===========================================================================
# long timestamp (identifies the command; acks echo it back)
# byte acknowledged
# short name length, name bytes
# (only if not acknowledged) short extra length, extra bytes


@dataclass
class Command:
    name: str
    extra: str = ""
    timestamp: int = 0
    acknowledged: bool = False
    seq: int = 0

    def encode(self) -> bytes:
        name = self.name.encode("utf-8")
        payload = struct.pack(">qBH", self.timestamp, 1 if self.acknowledged else 0, len(name)) + name
        if not self.acknowledged:
            extra = self.extra.encode("utf-8")
            payload += struct.pack(">H", len(extra)) + extra
        return _frame(COMMAND, payload, self.seq)

    @classmethod
    def decode(cls, data: bytes) -> "Command":
        _t, _size, seq = parse_header(data)
        off = HEADER_LENGTH
        timestamp, ack, name_len = struct.unpack_from(">qBH", data, off)
        off += 11
        name = data[off:off + name_len].decode("utf-8", "replace")
        off += name_len
        extra = ""
        if not ack:
            (extra_len,) = struct.unpack_from(">H", data, off)
            off += 2
            extra = data[off:off + extra_len].decode("utf-8", "replace")
        return cls(name, extra, timestamp, bool(ack), seq)

    def make_ack(self) -> "Command":
        return Command(self.name, "", self.timestamp, True, self.seq)


# ===========================================================================
# Gamepad (ROBOCOL_GAMEPAD_VERSION 5, 60-byte payload)
# ===========================================================================
_GP = struct.Struct(">BiqffffffibBBffff")
GAMEPAD_VERSION = 5

# Bit positions in the "buttons" int, from Gamepad.fromByteArray
BUTTON_BITS = {
    "touchpad_finger_1": 17,
    "touchpad_finger_2": 16,
    "touchpad": 15,
    "left_stick_button": 14,
    "right_stick_button": 13,
    "dpad_up": 12,
    "dpad_down": 11,
    "dpad_left": 10,
    "dpad_right": 9,
    "a": 8,
    "b": 7,
    "x": 6,
    "y": 5,
    "guide": 4,
    "start": 3,
    "back": 2,
    "left_bumper": 1,
    "right_bumper": 0,
}


@dataclass
class GamepadState:
    left_stick_x: float = 0.0
    left_stick_y: float = 0.0
    right_stick_x: float = 0.0
    right_stick_y: float = 0.0
    left_trigger: float = 0.0
    right_trigger: float = 0.0
    buttons: dict = field(default_factory=lambda: {k: False for k in BUTTON_BITS})
    touchpad_finger_1_x: float = 0.0
    touchpad_finger_1_y: float = 0.0
    touchpad_finger_2_x: float = 0.0
    touchpad_finger_2_y: float = 0.0

    def at_rest(self) -> bool:
        return (self.left_stick_x == 0 and self.left_stick_y == 0 and self.right_stick_x == 0
                and self.right_stick_y == 0 and self.left_trigger == 0 and self.right_trigger == 0)

    def same_as(self, other: "GamepadState | None") -> bool:
        return other is not None and self == other

    def button_bits(self) -> int:
        bits = 0
        for name, bit in BUTTON_BITS.items():
            if self.buttons.get(name):
                bits |= 1 << bit
        return bits


def encode_gamepad(state: GamepadState, *, user: int, gamepad_id: int, timestamp_ms: int,
                   gamepad_type: int, seq: int) -> bytes:
    payload = _GP.pack(
        GAMEPAD_VERSION,
        gamepad_id,
        timestamp_ms,
        state.left_stick_x, state.left_stick_y,
        state.right_stick_x, state.right_stick_y,
        state.left_trigger, state.right_trigger,
        state.button_bits(),
        user,
        _LEGACY_FOR_TYPE.get(gamepad_type, 0),
        gamepad_type,
        state.touchpad_finger_1_x, state.touchpad_finger_1_y,
        state.touchpad_finger_2_x, state.touchpad_finger_2_y,
    )
    assert len(payload) == 60
    return _frame(GAMEPAD, payload, seq)


def decode_gamepad(data: bytes) -> dict:
    """Decoder for tests / debugging."""
    _t, _size, seq = parse_header(data)
    (ver, gid, ts, lx, ly, rx, ry, lt, rt, bits, user, legacy, gtype,
     f1x, f1y, f2x, f2y) = _GP.unpack_from(data, HEADER_LENGTH)
    out = dict(version=ver, id=gid, timestamp=ts, left_stick_x=lx, left_stick_y=ly,
               right_stick_x=rx, right_stick_y=ry, left_trigger=lt, right_trigger=rt,
               user=user, legacy_type=legacy, type=gtype, seq=seq)
    for name, bit in BUTTON_BITS.items():
        out[name] = bool(bits & (1 << bit))
    return out


# ===========================================================================
# Telemetry (RC -> DS)
# ===========================================================================
@dataclass
class Telemetry:
    timestamp: int
    is_sorted: bool
    robot_state: int
    tag: str
    strings: list  # list[(key, value)] in transmission order
    numbers: list  # list[(key, float)]


def decode_telemetry(data: bytes) -> Telemetry:
    off = HEADER_LENGTH
    timestamp, is_sorted, state, tag_len = struct.unpack_from(">qBbB", data, off)
    off += 11
    tag = data[off:off + tag_len].decode("utf-8", "replace")
    off += tag_len
    (count,) = struct.unpack_from(">B", data, off)
    off += 1
    strings = []
    for _ in range(count):
        (klen,) = struct.unpack_from(">H", data, off)
        off += 2
        key = data[off:off + klen].decode("utf-8", "replace")
        off += klen
        (vlen,) = struct.unpack_from(">H", data, off)
        off += 2
        val = data[off:off + vlen].decode("utf-8", "replace")
        off += vlen
        strings.append((key, val))
    (count,) = struct.unpack_from(">B", data, off)
    off += 1
    numbers = []
    for _ in range(count):
        (klen,) = struct.unpack_from(">H", data, off)
        off += 2
        key = data[off:off + klen].decode("utf-8", "replace")
        off += klen
        (val,) = struct.unpack_from(">f", data, off)
        off += 4
        numbers.append((key, val))
    return Telemetry(timestamp, bool(is_sorted), state, tag, strings, numbers)
