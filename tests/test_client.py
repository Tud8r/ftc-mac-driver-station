"""
End-to-end test of DriverStationClient against a fake Robot Controller on localhost.
The fake behaves like the SDK's EventLoopManager: answers PeerDiscovery, echoes heartbeats,
acknowledges commands, and sends op mode list / init / run notifications.
"""

import os
import socket
import struct
import sys
import threading
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from macds import robocol as rc  # noqa: E402
from macds.client import AssignedGamepad, DriverStationClient  # noqa: E402

# Not 20990: that's fake_robot.py's port, and a Simulator app pointed at it would steal our telemetry.
RC_PORT, DS_PORT = 20970, 20971


def encode_telemetry(strings, state=2):
    payload = struct.pack(">qBbB", int(time.time() * 1000), 0, state, 0)
    payload += struct.pack(">B", len(strings))
    for k, v in strings:
        kb, vb = k.encode(), v.encode()
        payload += struct.pack(">H", len(kb)) + kb + struct.pack(">H", len(vb)) + vb
    payload += struct.pack(">B", 0)
    return struct.pack(">BHH", rc.TELEMETRY, len(payload), 1) + payload


class FakeRobot:
    def __init__(self):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("127.0.0.1", RC_PORT))
        self.sock.settimeout(0.05)
        self.peer = None
        self.busy = False  # True -> pretend another DS is connected
        self.greeted = False
        self.gamepads = []
        self.commands = []
        self.acks = []
        self.running = True
        self.t = threading.Thread(target=self.loop, daemon=True)
        self.t.start()

    def send(self, data):
        if self.peer:
            self.sock.sendto(data, self.peer)

    def notify(self, name, extra):
        self.send(rc.Command(name, extra, time.monotonic_ns(), seq=rc.next_sequence_number()).encode())

    def loop(self):
        while self.running:
            try:
                data, addr = self.sock.recvfrom(65535)
            except socket.timeout:
                continue
            except OSError:
                return
            self.peer = addr
            t = data[0]
            if t == rc.PEER_DISCOVERY:
                rc.PeerDiscovery.decode(data)  # must parse
                ptype = rc.PEER_NOT_CONNECTED_DUE_TO_PREEXISTING_CONNECTION if self.busy else rc.PEER_PEER
                self.send(rc.PeerDiscovery(peer_type=ptype, sdk_build_month=8, sdk_build_year=2026).encode())
                if not self.busy and not self.greeted:
                    # like the real RC: an idle robot reports $Stop$Robot$ as initialized *and running*
                    self.greeted = True
                    self.notify("CMD_NOTIFY_INIT_OP_MODE", rc.STOP_OPMODE_NAME)
                    self.notify("CMD_NOTIFY_RUN_OP_MODE", rc.STOP_OPMODE_NAME)
            elif t == rc.HEARTBEAT:
                hb = rc.Heartbeat.decode(data)
                hb.robot_state, hb.t1, hb.t2 = 2, 1, 2
                self.send(hb.encode())
            elif t == rc.GAMEPAD:
                self.gamepads.append(rc.decode_gamepad(data))
            elif t == rc.COMMAND:
                cmd = rc.Command.decode(data)
                if cmd.acknowledged:
                    self.acks.append(cmd.name)
                    continue
                self.send(cmd.make_ack().encode())
                self.commands.append((cmd.name, cmd.extra))
                if cmd.name == "CMD_REQUEST_OP_MODE_LIST":
                    self.notify("CMD_NOTIFY_OP_MODE_LIST",
                                '[{"flavor":"TELEOP","group":"$$$$$$$","name":"Drive"},'
                                '{"flavor":"AUTONOMOUS","group":"Left","name":"Auto L"}]')
                elif cmd.name == "CMD_INIT_OP_MODE":
                    self.notify("CMD_NOTIFY_INIT_OP_MODE", cmd.extra)
                elif cmd.name == "CMD_RUN_OP_MODE":
                    self.notify("CMD_NOTIFY_RUN_OP_MODE", cmd.extra)

    def close(self):
        self.running = False
        self.sock.close()
        self.t.join(1)


def wait_for(pred, timeout=3.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.01)
    return False


class TestClient(unittest.TestCase):
    def setUp(self):
        self.robot = FakeRobot()
        self.ds = DriverStationClient("127.0.0.1", port=RC_PORT, local_port=DS_PORT, log=lambda m: None)
        self.ds.start()

    def tearDown(self):
        self.ds.close(stop_opmode=False)
        self.robot.close()

    def feed(self, state, seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.ds.set_gamepads(AssignedGamepad(state, 4, rc.TYPE_XBOX_360, 1), None)
            time.sleep(1 / 120)

    def test_full_session(self):
        self.assertTrue(wait_for(lambda: self.ds.snapshot().connected), "never connected")
        self.assertTrue(wait_for(lambda: len(self.ds.snapshot().opmodes) == 2), "no op mode list")
        st = self.ds.snapshot()
        self.assertEqual([(o.name, o.group) for o in st.opmodes], [("Drive", ""), ("Auto L", "Left")])
        self.assertIsNotNone(st.ping_ms)
        self.assertEqual(st.robot_state, 2)
        self.assertIn("CMD_NOTIFY_OP_MODE_LIST", self.robot.acks)  # we acked the RC's command
        # the robot said $Stop$Robot$ is running: that's idle, not an OpMode running
        self.assertTrue(wait_for(lambda: "CMD_NOTIFY_RUN_OP_MODE" in self.robot.acks))
        self.assertFalse(self.ds.snapshot().opmode_running)

        # gamepad input reaches the robot, as gamepad1
        s = rc.GamepadState(left_stick_y=-1.0)
        s.buttons["a"] = True
        self.feed(s, 0.3)
        g = self.robot.gamepads[-1]
        self.assertEqual((g["user"], g["id"], g["left_stick_y"], g["a"]), (1, 4, -1.0, True))
        n = len(self.robot.gamepads)
        self.assertGreaterEqual(n, 7, "should send at least every 40 ms")

        # UI thread stalls -> robot gets neutral input, not the last stick position
        time.sleep(0.45)
        g = self.robot.gamepads[-1]
        self.assertEqual((g["left_stick_y"], g["a"]), (0.0, False))

        # INIT / START / STOP
        self.ds.init_opmode("Drive")
        self.assertTrue(wait_for(lambda: self.ds.snapshot().active_opmode == "Drive"))
        self.assertFalse(self.ds.snapshot().opmode_running)
        self.ds.start_opmode("Drive")
        self.assertTrue(wait_for(lambda: self.ds.snapshot().opmode_running))
        self.ds.stop_opmode()
        self.assertTrue(wait_for(lambda: self.ds.snapshot().active_opmode == rc.STOP_OPMODE_NAME))
        names = [c for c in self.robot.commands if c[0] != "CMD_REQUEST_OP_MODE_LIST"]
        self.assertEqual(names, [("CMD_INIT_OP_MODE", "Drive"), ("CMD_RUN_OP_MODE", "Drive"),
                                 ("CMD_INIT_OP_MODE", rc.STOP_OPMODE_NAME)], "each command processed once")

        # telemetry
        self.robot.send(encode_telemetry([("\0Ɓ", "line two"), ("\0ƀ", "line one"),
                                          ("$Robot$Battery$Level$", "12.8 V")]))
        self.assertTrue(wait_for(lambda: self.ds.snapshot().telemetry_lines == ["line one", "line two"]))
        self.assertEqual(self.ds.snapshot().battery, "12.8 V")

    def test_another_ds_connected(self):
        self.robot.busy = True
        self.assertTrue(wait_for(lambda: self.ds.snapshot().another_ds_connected, 2.5))
        self.assertFalse(self.ds.snapshot().connected)

    def test_close_stops_running_opmode(self):
        self.assertTrue(wait_for(lambda: self.ds.snapshot().connected))
        self.ds.init_opmode("Drive")
        self.assertTrue(wait_for(lambda: self.ds.snapshot().active_opmode == "Drive"))
        self.feed(rc.GamepadState(left_stick_x=0.5), 0.1)
        self.ds.close(stop_opmode=True)
        self.assertTrue(wait_for(lambda: ("CMD_INIT_OP_MODE", rc.STOP_OPMODE_NAME) in self.robot.commands, 1))
        self.assertEqual(self.robot.gamepads[-1]["left_stick_x"], 0.0)


if __name__ == "__main__":
    unittest.main()
