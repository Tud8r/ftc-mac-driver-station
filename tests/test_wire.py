"""
Checks macds/robocol.py against the real FTC SDK classes.

    .venv/bin/python -m unittest discover -s tests -v

The SDK checks compile tests/sdk/WireCheck.java against RobotCore-<ver>.aar from your Gradle
cache (it's there once Android Studio has synced the project) plus android.jar from the Android
SDK, then run it. Rerun them after updating the FTC SDK: if the protocol changed, they fail.
"""

import glob
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from macds import robocol as rc  # noqa: E402
from macds.client import _parse_opmode_list  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
SDK_VERSION = os.environ.get("FTC_SDK_VERSION", "12.0.0")


def _find_java_tools():
    jbr = "/Applications/Android Studio.app/Contents/jbr/Contents/Home/bin"
    for d in (jbr, os.path.join(os.environ.get("JAVA_HOME", ""), "bin")):
        if os.path.exists(os.path.join(d, "javac")):
            return os.path.join(d, "javac"), os.path.join(d, "java")
    javac, java = shutil.which("javac"), shutil.which("java")
    return (javac, java) if javac and java else (None, None)


def _find_inputs():
    aars = glob.glob(os.path.expanduser(
        f"~/.gradle/caches/modules-2/files-2.1/org.firstinspires.ftc/RobotCore/{SDK_VERSION}/*/RobotCore-{SDK_VERSION}.aar"))
    androids = sorted(glob.glob(os.path.expanduser("~/Library/Android/sdk/platforms/android-*/android.jar")))
    return (aars[0] if aars else None), (androids[-1] if androids else None)


class SdkHarness:
    proc = None

    @classmethod
    def start(cls):
        javac, java = _find_java_tools()
        aar, android_jar = _find_inputs()
        if not (javac and aar and android_jar):
            raise unittest.SkipTest(f"need javac, RobotCore {SDK_VERSION} in Gradle cache and android.jar")
        cls.tmp = tempfile.mkdtemp(prefix="wirecheck")
        classes = os.path.join(cls.tmp, "robotcore.jar")
        with zipfile.ZipFile(aar) as z, open(classes, "wb") as f:
            f.write(z.read("classes.jar"))
        cp = os.pathsep.join([classes, android_jar])
        r = subprocess.run([javac, "-nowarn", "-cp", cp, "-d", cls.tmp, os.path.join(HERE, "sdk", "WireCheck.java")],
                           capture_output=True, text=True)
        if r.returncode != 0:
            raise RuntimeError("WireCheck.java failed to compile:\n" + r.stderr)
        cls.proc = subprocess.Popen([java, "-cp", os.pathsep.join([cls.tmp, cp]), "WireCheck"],
                                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    text=True, encoding="utf-8")

    @classmethod
    def ask(cls, line, n=1):
        cls.proc.stdin.write(line + "\n")
        cls.proc.stdin.flush()
        out = [cls.proc.stdout.readline().rstrip("\n") for _ in range(n)]
        if any(not o for o in out):
            raise AssertionError("WireCheck crashed: " + cls.proc.stderr.read())
        return out if n > 1 else out[0]

    @classmethod
    def stop(cls):
        if cls.proc:
            cls.proc.stdin.close()
            cls.proc.wait(timeout=5)
            shutil.rmtree(cls.tmp, ignore_errors=True)


def kv(line):
    return dict(part.split("=", 1) for part in line.split(" "))


class TestAgainstSdk(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        SdkHarness.start()

    @classmethod
    def tearDownClass(cls):
        SdkHarness.stop()

    def test_protocol_version(self):
        self.assertEqual(SdkHarness.ask("VERSION"), f"robocol={rc.ROBOCOL_VERSION} port={rc.PORT}")

    def test_our_gamepad_parses_in_sdk(self):
        s = rc.GamepadState(left_stick_x=0.25, left_stick_y=-1.0, right_stick_x=0.5, right_stick_y=0.125,
                            left_trigger=0.75, right_trigger=0.0)
        for b in ("b", "x", "dpad_up", "dpad_right", "back", "guide", "left_bumper", "right_stick_button"):
            s.buttons[b] = True
        data = rc.encode_gamepad(s, user=1, gamepad_id=3, timestamp_ms=999, gamepad_type=rc.TYPE_XBOX_360, seq=42)
        self.assertEqual(len(data), 65)
        got = kv(SdkHarness.ask("PARSE_GAMEPAD " + data.hex()))
        self.assertEqual(got["id"], "3")
        self.assertEqual(got["user"], "ONE")
        self.assertEqual(got["type"], "XBOX_360")
        self.assertEqual((got["lx"], got["ly"], got["rx"], got["ry"], got["lt"], got["rt"]),
                         ("0.250", "-1.000", "0.500", "0.125", "0.750", "0.000"))
        expect_true = {"b", "x", "du", "dr", "back", "guide", "lb", "rsb", "circle", "ltp"}
        for k in ("a", "b", "x", "y", "lb", "rb", "du", "dd", "dl", "dr", "start", "back", "guide", "lsb", "rsb",
                  "touchpad", "cross", "circle", "options", "ltp"):
            self.assertEqual(got[k], "true" if k in expect_true else "false", k)
        self.assertEqual(got["seq"], "42")

    def test_sdk_gamepad_bytes_equal_ours(self):
        sdk = bytes.fromhex(SdkHarness.ask("MAKE_GAMEPAD"))
        s = rc.GamepadState(left_stick_x=0.25, left_stick_y=-1.0, right_stick_x=0.5, right_stick_y=0.125,
                            left_trigger=0.75, right_trigger=1.0)
        for b in ("a", "y", "dpad_left", "start", "right_bumper", "left_stick_button", "touchpad"):
            s.buttons[b] = True
        seq = rc.parse_header(sdk)[2]
        ours = rc.encode_gamepad(s, user=2, gamepad_id=7, timestamp_ms=123456789,
                                 gamepad_type=rc.TYPE_SONY_PS4_SUPPORTED_BY_KERNEL, seq=seq)
        self.assertEqual(ours.hex(), sdk.hex())

    def test_our_command_parses_in_sdk(self):
        cmd = rc.Command("CMD_INIT_OP_MODE", "Drive TeleOp ü", timestamp=1234567890123, seq=7)
        got = kv(SdkHarness.ask("PARSE_COMMAND " + cmd.encode().hex()).replace("Drive TeleOp ü", "DTü"))
        self.assertEqual((got["name"], got["extra"], got["ack"], got["ts"], got["seq"]),
                         ("CMD_INIT_OP_MODE", "DTü", "false", "1234567890123", "7"))
        got = kv(SdkHarness.ask("PARSE_COMMAND " + cmd.make_ack().encode().hex()))
        self.assertEqual((got["name"], got["ack"], got["ts"]), ("CMD_INIT_OP_MODE", "true", "1234567890123"))

    def test_sdk_command_decodes_and_ack_matches(self):
        first, ack = SdkHarness.ask("MAKE_COMMAND", 2)
        data, ts = first.split(" ")
        cmd = rc.Command.decode(bytes.fromhex(data))
        self.assertEqual((cmd.name, cmd.extra, cmd.acknowledged, cmd.timestamp),
                         ("CMD_NOTIFY_INIT_OP_MODE", "Drive TeleOp ü", False, int(ts)))
        # our ack of the RC's command must be exactly what the SDK itself would send
        self.assertEqual(cmd.make_ack().encode().hex(), ack)

    def test_our_heartbeat_parses_in_sdk(self):
        hb = rc.Heartbeat(timestamp=987654321, robot_state=0, t0=1764700000000, timezone="Europe/Bucharest", seq=9)
        got = kv(SdkHarness.ask("PARSE_HEARTBEAT " + hb.encode().hex()))
        self.assertEqual(got, {"ts": "987654321", "state": "0", "t0": "1764700000000", "t1": "0", "t2": "0",
                               "tz": "Europe/Bucharest", "seq": "9"})

    def test_sdk_heartbeat_decodes(self):
        data, ts = SdkHarness.ask("MAKE_HEARTBEAT").split(" ")
        hb = rc.Heartbeat.decode(bytes.fromhex(data))
        self.assertEqual((hb.timestamp, hb.robot_state, hb.t0, hb.t1, hb.t2, hb.timezone),
                         (int(ts), 2, 1000, 2000, 3000, "Europe/Bucharest"))

    def test_our_peer_discovery_parses_in_sdk(self):
        pd = rc.PeerDiscovery(peer_type=rc.PEER_PEER, sdk_build_month=9, sdk_build_year=2026, seq=300)
        data = pd.encode()
        self.assertEqual(len(data), 13)
        got = kv(SdkHarness.ask("PARSE_PEER " + data.hex()))
        self.assertEqual(got, {"type": "PEER", "month": "2026-09", "major": "12", "minor": "0", "seq": "300"})

    def test_sdk_telemetry_decodes(self):
        t = rc.decode_telemetry(bytes.fromhex(SdkHarness.ask("MAKE_TELEMETRY")))
        self.assertEqual(t.robot_state, 2)
        self.assertEqual(dict(t.strings), {"\0Ɓ": "second line", "\0ƀ": "Heading: 90.0",
                                           "$Robot$Battery$Level$": "12.71 V"})
        self.assertEqual(t.numbers, [("speed", 0.5)])


class TestPurePython(unittest.TestCase):
    def test_gamepad_roundtrip(self):
        s = rc.GamepadState(left_stick_x=-0.5, right_trigger=0.25)
        s.buttons["a"] = s.buttons["touchpad_finger_1"] = True
        d = rc.decode_gamepad(rc.encode_gamepad(s, user=1, gamepad_id=0, timestamp_ms=5, gamepad_type=2, seq=65535))
        self.assertEqual((d["left_stick_x"], d["right_trigger"], d["a"], d["b"], d["touchpad_finger_1"], d["seq"]),
                         (-0.5, 0.25, True, False, True, 65535))

    def test_opmode_list_parsing(self):
        extra = ('[{"flavor":"TELEOP","group":"Comp","name":"Drive","source":"ANDROID_STUDIO"},'
                 '{"flavor":"AUTONOMOUS","group":"$$$$$$$","name":"Auto Left"},'
                 '{"flavor":"SYSTEM","group":"","name":"$Stop$Robot$"}]')
        ops = _parse_opmode_list(extra)
        self.assertEqual([(o.name, o.flavor) for o in ops], [("Auto Left", "AUTONOMOUS"), ("Drive", "TELEOP")])


if __name__ == "__main__":
    unittest.main()
