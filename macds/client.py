"""
Driver Station network client: acts like the FTC Driver Station app toward the Robot Controller.

Timing mirrors the real DS (SDK 12.0 SendOnceRunnable / PeerDiscoveryManager):
  * PeerDiscovery once per second
  * Heartbeat every 100 ms (the RC echoes it back -> ping + robot state)
  * Gamepads every 40 ms, and immediately when they change
  * Commands re-sent every 200 ms until acknowledged (max 10 attempts)
The RC drops the DS (and stops the running OpMode) after 2 s without packets.
"""

from __future__ import annotations

import json
import os
import socket
import threading
import time
from dataclasses import dataclass, field

from . import robocol as rc
from .robocol import GamepadState

GAMEPAD_STALE_AFTER = 0.25    # s without a fresh controller snapshot -> send neutral (UI frozen)
GAMEPAD_PERIOD = 0.040        # s, same as the real DS
GAMEPAD_MIN_GAP = 0.008       # s, rate limit for "send on change"
HEARTBEAT_PERIOD = 0.100
DISCOVERY_PERIOD = 1.0
COMMAND_RETRY = 0.200
COMMAND_MAX_ATTEMPTS = 10
CONNECTION_TIMEOUT = 2.0


def _local_timezone_id() -> str:
    try:
        path = os.path.realpath("/etc/localtime")
        if "zoneinfo/" in path:
            return path.split("zoneinfo/", 1)[1]
    except OSError:
        pass
    return "UTC"


@dataclass
class OpModeInfo:
    name: str
    flavor: str   # TELEOP / AUTONOMOUS / UTILITY / SYSTEM
    group: str


@dataclass
class AssignedGamepad:
    """One controller bound to user 1 or 2, as produced by the UI thread."""
    state: GamepadState
    gamepad_id: int
    gamepad_type: int
    changed_at_ms: int


@dataclass
class _PendingCommand:
    cmd: rc.Command
    attempts: int = 0
    last_sent: float = 0.0


@dataclass
class RobotStatus:
    connected: bool = False
    another_ds_connected: bool = False
    protocol_mismatch: str = ""
    ping_ms: float | None = None
    robot_state: int = -1
    active_opmode: str = rc.STOP_OPMODE_NAME
    opmode_running: bool = False
    opmodes: list = field(default_factory=list)
    telemetry_lines: list = field(default_factory=list)
    system_error: str = ""
    system_warning: str = ""
    battery: str = ""
    toast: str = ""
    toast_time: float = 0.0
    rc_sdk: str = ""
    error: str = ""


class DriverStationClient:
    def __init__(self, robot_ip: str, port: int = rc.PORT, local_port: int = rc.PORT, log=print):
        self.robot_addr = (robot_ip, port)
        self.local_port = local_port
        self.log = log
        self.tz = _local_timezone_id()

        self.status = RobotStatus()
        self._lock = threading.RLock()
        self._sock: socket.socket | None = None
        self._running = False
        self._threads: list[threading.Thread] = []

        self._peer = rc.PeerDiscovery()
        self._got_peer_reply = False
        self._last_rx = 0.0
        self._pending: list[_PendingCommand] = []
        self._seen_commands: list[tuple[str, int]] = []

        # gamepad snapshot written by the UI thread
        self._gp_snapshot: dict[int, AssignedGamepad | None] = {1: None, 2: None}
        self._gp_snapshot_time = 0.0
        self._gp_last_sent: dict[int, tuple[float, GamepadState | None]] = {1: (0.0, None), 2: (0.0, None)}
        self._gp_neutral_until: dict[int, float] = {1: 0.0, 2: 0.0}
        self._gp_last_meta: dict[int, tuple[int, int]] = {1: (0, rc.TYPE_UNKNOWN), 2: (0, rc.TYPE_UNKNOWN)}
        self._wake = threading.Event()

        self.on_rumble = None  # callback(effect_json: str), called from the receive thread

    # ------------------------------------------------------------------ lifecycle
    def start(self) -> None:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("0.0.0.0", self.local_port))
        except OSError as e:
            self.status.error = f"Can't open UDP port {self.local_port}: {e}"
            raise
        s.settimeout(0.1)
        self._sock = s
        self._running = True
        for target, name in ((self._send_loop, "ds-send"), (self._recv_loop, "ds-recv")):
            t = threading.Thread(target=target, name=name, daemon=True)
            t.start()
            self._threads.append(t)

    def close(self, stop_opmode: bool = True) -> None:
        if not self._running:
            return
        try:
            if stop_opmode and self.status.connected and self.status.active_opmode != rc.STOP_OPMODE_NAME:
                cmd = rc.Command("CMD_INIT_OP_MODE", rc.STOP_OPMODE_NAME, time.monotonic_ns())
                for _ in range(3):
                    cmd.seq = rc.next_sequence_number()
                    self._send(cmd.encode())
                    time.sleep(0.02)
            # neutral gamepads so nothing keeps moving
            for user in (1, 2):
                gid, gtype = self._gp_last_meta[user]
                self._send(rc.encode_gamepad(GamepadState(), user=user, gamepad_id=gid,
                                             timestamp_ms=self._uptime_ms(), gamepad_type=gtype,
                                             seq=rc.next_sequence_number()))
        finally:
            self._running = False
            self._wake.set()
            for t in self._threads:
                t.join(timeout=1.0)
            if self._sock:
                self._sock.close()

    # ------------------------------------------------------------------ public API (UI thread)
    def set_gamepads(self, gp1: AssignedGamepad | None, gp2: AssignedGamepad | None) -> None:
        changed = False
        with self._lock:
            for user, gp in ((1, gp1), (2, gp2)):
                prev = self._gp_snapshot[user]
                if prev is not None and gp is None:
                    # controller went away: keep sending neutral for a second
                    self._gp_neutral_until[user] = time.monotonic() + 1.0
                if gp is not None:
                    self._gp_last_meta[user] = (gp.gamepad_id, gp.gamepad_type)
                if (prev is None) != (gp is None) or (gp is not None and not gp.state.same_as(prev.state)):
                    changed = True
                self._gp_snapshot[user] = gp
            self._gp_snapshot_time = time.monotonic()
        if changed:
            self._wake.set()

    def init_opmode(self, name: str) -> None:
        self.send_command("CMD_INIT_OP_MODE", name)

    def start_opmode(self, name: str) -> None:
        self.send_command("CMD_RUN_OP_MODE", name)

    def stop_opmode(self) -> None:
        self.send_command("CMD_INIT_OP_MODE", rc.STOP_OPMODE_NAME)

    def request_opmode_list(self) -> None:
        self.send_command("CMD_REQUEST_OP_MODE_LIST", "")

    def send_command(self, name: str, extra: str = "") -> None:
        cmd = rc.Command(name, extra, time.monotonic_ns())
        cmd.seq = rc.next_sequence_number()
        with self._lock:
            self._pending.append(_PendingCommand(cmd))
        self._wake.set()

    # ------------------------------------------------------------------ internals
    @staticmethod
    def _uptime_ms() -> int:
        return int(time.monotonic() * 1000)

    def _send(self, data: bytes) -> None:
        if not self._sock:
            return
        try:
            self._sock.sendto(data, self.robot_addr)
        except OSError:
            # "No route to host" etc. while not on the robot's Wi-Fi; keep trying
            pass

    def _send_loop(self) -> None:
        last_discovery = 0.0
        last_heartbeat = 0.0
        while self._running:
            now = time.monotonic()

            if now - last_discovery >= DISCOVERY_PERIOD:
                last_discovery = now
                self._peer.seq = rc.next_sequence_number()
                self._send(self._peer.encode())

            if now - last_heartbeat >= HEARTBEAT_PERIOD:
                last_heartbeat = now
                hb = rc.Heartbeat(timestamp=time.monotonic_ns(), robot_state=0,
                                  t0=int(time.time() * 1000), timezone=self.tz,
                                  seq=rc.next_sequence_number())
                self._send(hb.encode())

            self._send_gamepads(now)
            self._send_commands(now)

            with self._lock:
                connected = self._got_peer_reply and (now - self._last_rx) < CONNECTION_TIMEOUT
                if connected != self.status.connected:
                    self.status.connected = connected
                    if connected:
                        self.log("Connected to robot")
                        self.status.another_ds_connected = False
                    else:
                        self.log("Lost connection to robot")
                        self.status.ping_ms = None
                        self.status.opmode_running = False
                        self._got_peer_reply = False

            self._wake.wait(0.010)
            self._wake.clear()

    def _send_gamepads(self, now: float) -> None:
        with self._lock:
            snapshot = dict(self._gp_snapshot)
            stale = now - self._gp_snapshot_time > GAMEPAD_STALE_AFTER
        for user in (1, 2):
            gp = snapshot[user]
            if gp is None:
                if now < self._gp_neutral_until[user]:
                    gid, gtype = self._gp_last_meta[user]
                    state, gid, gtype, ts = GamepadState(), gid, gtype, self._uptime_ms()
                else:
                    continue
            else:
                state = GamepadState() if stale else gp.state
                gid, gtype, ts = gp.gamepad_id, gp.gamepad_type, gp.changed_at_ms

            last_time, last_state = self._gp_last_sent[user]
            changed = not state.same_as(last_state)
            due = now - last_time >= GAMEPAD_PERIOD
            if (changed and now - last_time >= GAMEPAD_MIN_GAP) or due:
                self._send(rc.encode_gamepad(state, user=user, gamepad_id=gid, timestamp_ms=ts,
                                             gamepad_type=gtype, seq=rc.next_sequence_number()))
                self._gp_last_sent[user] = (now, state)

    def _send_commands(self, now: float) -> None:
        with self._lock:
            pending = list(self._pending)
        done = []
        for p in pending:
            if p.attempts >= COMMAND_MAX_ATTEMPTS:
                self.log(f"Robot never acknowledged {p.cmd.name}")
                done.append(p)
                continue
            if p.cmd.acknowledged:
                self._send(p.cmd.encode())
                done.append(p)
            elif now - p.last_sent >= COMMAND_RETRY:
                p.attempts += 1
                p.last_sent = now
                self._send(p.cmd.encode())
        if done:
            with self._lock:
                self._pending = [p for p in self._pending if p not in done]

    def _recv_loop(self) -> None:
        while self._running:
            try:
                data, addr = self._sock.recvfrom(65535)
            except socket.timeout:
                continue
            except OSError:
                if not self._running:
                    return
                time.sleep(0.05)
                continue
            if addr[0] != self.robot_addr[0] or not data:
                continue
            try:
                self._handle_packet(data)
            except Exception as e:  # never let one bad packet kill the loop
                self.log(f"Bad packet (type {data[0]}): {e!r}")

    def _handle_packet(self, data: bytes) -> None:
        msg_type = data[0]
        now = time.monotonic()
        if msg_type == rc.PEER_DISCOVERY:
            self._on_peer_discovery(rc.PeerDiscovery.decode(data))
            return
        with self._lock:
            self._last_rx = now
        if msg_type == rc.HEARTBEAT:
            hb = rc.Heartbeat.decode(data)
            with self._lock:
                self.status.ping_ms = (time.monotonic_ns() - hb.timestamp) / 1e6
                self.status.robot_state = hb.robot_state
        elif msg_type == rc.COMMAND:
            self._on_command(rc.Command.decode(data))
        elif msg_type == rc.TELEMETRY:
            self._on_telemetry(rc.decode_telemetry(data))
        # KEEPALIVE / EMPTY / GAMEPAD: nothing to do

    def _on_peer_discovery(self, pd: rc.PeerDiscovery) -> None:
        with self._lock:
            if pd.robocol_version != rc.ROBOCOL_VERSION:
                self.status.protocol_mismatch = (
                    f"Robot uses Robocol v{pd.robocol_version}, this app speaks v{rc.ROBOCOL_VERSION} "
                    f"(SDK 11.1 and 12.0). Update robocol.py for the robot's SDK.")
                return
            if pd.peer_type == rc.PEER_NOT_CONNECTED_DUE_TO_PREEXISTING_CONNECTION:
                self.status.another_ds_connected = True
                return
            self.status.another_ds_connected = False
            self.status.protocol_mismatch = ""
            # Report the same SDK version/build as the robot so it shows no "apps mismatched" warning.
            self._peer.sdk_major, self._peer.sdk_minor = pd.sdk_major, pd.sdk_minor
            if 1 <= pd.sdk_build_month <= 12:
                self._peer.sdk_build_month, self._peer.sdk_build_year = pd.sdk_build_month, pd.sdk_build_year
            self.status.rc_sdk = f"{pd.sdk_major}.{pd.sdk_minor}"
            first = not self._got_peer_reply
            self._got_peer_reply = True
            self._last_rx = time.monotonic()
        if first:
            self.request_opmode_list()

    def _on_command(self, cmd: rc.Command) -> None:
        if cmd.acknowledged:
            with self._lock:
                self._pending = [p for p in self._pending
                                 if not (p.cmd.name == cmd.name and p.cmd.timestamp == cmd.timestamp)]
            return

        # acknowledge every command, and only act on each one once (the RC re-sends until acked)
        ack = cmd.make_ack()
        self._send(ack.encode())
        key = (cmd.name, cmd.timestamp)
        with self._lock:
            if key in self._seen_commands:
                return
            self._seen_commands.append(key)
            del self._seen_commands[:-64]

        name, extra = cmd.name, cmd.extra
        with self._lock:
            st = self.status
            if name == "CMD_NOTIFY_OP_MODE_LIST":
                st.opmodes = _parse_opmode_list(extra)
            elif name == "CMD_NOTIFY_INIT_OP_MODE":
                st.active_opmode = extra
                st.opmode_running = False
                if extra == rc.STOP_OPMODE_NAME:
                    st.telemetry_lines = []
            elif name == "CMD_NOTIFY_RUN_OP_MODE":
                st.active_opmode = extra
                # An idle robot reports $Stop$Robot$ as running when a DS connects; that isn't an OpMode running.
                st.opmode_running = extra != rc.STOP_OPMODE_NAME
            elif name == "CMD_NOTIFY_ROBOT_STATE":
                try:
                    st.robot_state = int(extra)
                except ValueError:
                    pass
            elif name in ("CMD_SHOW_TOAST", "CMD_SHOW_DIALOG"):
                st.toast = _message_from(extra)
                st.toast_time = time.monotonic()
        if name == "CMD_RUMBLE_EFFECT" and self.on_rumble:
            try:
                self.on_rumble(extra)
            except Exception as e:
                self.log(f"rumble failed: {e!r}")

    def _on_telemetry(self, t: rc.Telemetry) -> None:
        with self._lock:
            st = self.status
            lines = [(k, v) for k, v in t.strings if k.startswith("\0")]
            for k, v in t.strings:
                if k == "$System$Error$":
                    st.system_error = v
                elif k == "$System$Warning$":
                    st.system_warning = v
                elif k == "$System$None$":
                    st.system_error = st.system_warning = ""
                elif k == "$Robot$Battery$Level$":
                    st.battery = v
                elif not k.startswith("\0") and not k.startswith("$"):
                    lines.append((k, v))  # old-style telemetry key/value
            if lines:
                if len(lines) == 1 and lines[0] == ("\0", ""):
                    st.telemetry_lines = []
                else:
                    if t.is_sorted or all(k.startswith("\0") for k, _ in lines):
                        lines.sort(key=lambda kv: kv[0])
                    st.telemetry_lines = [v if k.startswith("\0") else f"{k}: {v}" for k, v in lines]
            st.robot_state = t.robot_state if t.robot_state >= 0 else st.robot_state

    def snapshot(self) -> RobotStatus:
        with self._lock:
            s = self.status
            return RobotStatus(**{**s.__dict__, "opmodes": list(s.opmodes),
                                  "telemetry_lines": list(s.telemetry_lines)})


def _parse_opmode_list(extra: str) -> list[OpModeInfo]:
    try:
        raw = json.loads(extra)
    except ValueError:
        return []
    out = []
    for m in raw:
        name = m.get("name", "")
        flavor = m.get("flavor", "TELEOP")
        if not name or flavor == "SYSTEM" or name == rc.STOP_OPMODE_NAME:
            continue
        group = m.get("group") or ""
        if group == "$$$$$$$":  # OpModeMeta.DefaultGroup = "no group"
            group = ""
        out.append(OpModeInfo(name, flavor, group))
    out.sort(key=lambda o: (o.group.lower(), o.name.lower()))
    return out


def _message_from(extra: str) -> str:
    try:
        obj = json.loads(extra)
        if isinstance(obj, dict):
            return str(obj.get("message") or obj.get("text") or obj.get("title") or extra)
    except ValueError:
        pass
    return extra
