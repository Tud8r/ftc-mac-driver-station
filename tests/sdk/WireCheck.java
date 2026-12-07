import com.qualcomm.robotcore.hardware.Gamepad;
import com.qualcomm.robotcore.robocol.Command;
import com.qualcomm.robotcore.robocol.Heartbeat;
import com.qualcomm.robotcore.robocol.PeerDiscovery;
import com.qualcomm.robotcore.robocol.RobocolConfig;
import com.qualcomm.robotcore.robocol.TelemetryMessage;
import com.qualcomm.robotcore.robot.RobotState;
import org.firstinspires.ftc.robotcore.internal.ui.GamepadUser;

import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.lang.reflect.Field;

/**
 * Runs the real FTC SDK (RobotCore) serialization code on the JVM so the Python
 * implementation in macds/robocol.py can be checked byte-for-byte.
 * Reads commands on stdin, one per line, prints one result line per command.
 */
public class WireCheck {
    static byte[] fromHex(String s) {
        byte[] out = new byte[s.length() / 2];
        for (int i = 0; i < out.length; i++) out[i] = (byte) Integer.parseInt(s.substring(2 * i, 2 * i + 2), 16);
        return out;
    }

    static String hex(byte[] b) {
        StringBuilder sb = new StringBuilder();
        for (byte x : b) sb.append(String.format("%02x", x));
        return sb.toString();
    }

    static Object field(Object o, String name) throws Exception {
        Class<?> c = o.getClass();
        while (c != null) {
            try {
                Field f = c.getDeclaredField(name);
                f.setAccessible(true);
                return f.get(o);
            } catch (NoSuchFieldException e) {
                c = c.getSuperclass();
            }
        }
        throw new NoSuchFieldException(name);
    }

    public static void main(String[] args) throws Exception {
        BufferedReader in = new BufferedReader(new InputStreamReader(System.in, "UTF-8"));
        String line;
        while ((line = in.readLine()) != null) {
            line = line.trim();
            if (line.isEmpty()) continue;
            String[] p = line.split(" ", 2);
            String arg = p.length > 1 ? p[1] : "";
            switch (p[0]) {
                case "VERSION":
                    System.out.println("robocol=" + RobocolConfig.ROBOCOL_VERSION + " port=" + RobocolConfig.PORT_NUMBER);
                    break;
                case "PARSE_GAMEPAD": {
                    Gamepad g = new Gamepad();
                    g.fromByteArray(fromHex(arg));
                    System.out.printf("id=%d user=%s type=%s lx=%.3f ly=%.3f rx=%.3f ry=%.3f lt=%.3f rt=%.3f "
                                    + "a=%b b=%b x=%b y=%b lb=%b rb=%b du=%b dd=%b dl=%b dr=%b start=%b back=%b guide=%b "
                                    + "lsb=%b rsb=%b touchpad=%b cross=%b circle=%b options=%b ltp=%b seq=%d%n",
                            g.getGamepadId(), g.getUser(), g.type, g.left_stick_x, g.left_stick_y, g.right_stick_x,
                            g.right_stick_y, g.left_trigger, g.right_trigger, g.a, g.b, g.x, g.y, g.left_bumper,
                            g.right_bumper, g.dpad_up, g.dpad_down, g.dpad_left, g.dpad_right, g.start, g.back,
                            g.guide, g.left_stick_button, g.right_stick_button, g.touchpad, g.cross, g.circle,
                            g.options, g.left_trigger_pressed, g.getSequenceNumber());
                    break;
                }
                case "PARSE_COMMAND": {
                    Command c = new Command("x");
                    c.fromByteArray(fromHex(arg));
                    System.out.printf("name=%s extra=%s ack=%b ts=%d seq=%d%n", c.getName(),
                            c.isAcknowledged() ? "-" : c.getExtra(), c.isAcknowledged(), field(c, "mTimestamp"),
                            c.getSequenceNumber());
                    break;
                }
                case "PARSE_HEARTBEAT": {
                    Heartbeat h = new Heartbeat();
                    h.fromByteArray(fromHex(arg));
                    System.out.printf("ts=%d state=%d t0=%d t1=%d t2=%d tz=%s seq=%d%n", h.getTimestamp(),
                            h.getRobotState(), h.t0, h.t1, h.t2, h.getTimeZoneId(), h.getSequenceNumber());
                    break;
                }
                case "PARSE_PEER": {
                    PeerDiscovery pd = PeerDiscovery.forReceive();
                    pd.fromByteArray(fromHex(arg));
                    System.out.printf("type=%s month=%s-%02d major=%d minor=%d seq=%d%n", pd.getPeerType(),
                            field(pd, "sdkBuildYear"), (Byte) field(pd, "sdkBuildMonth"), pd.getSdkMajorVersion(),
                            pd.getSdkMinorVersion(), pd.getSequenceNumber());
                    break;
                }
                case "MAKE_GAMEPAD": {
                    Gamepad g = new Gamepad();
                    g.setGamepadId(7);
                    g.setUser(GamepadUser.TWO);
                    g.setTimestamp(123456789L);
                    g.left_stick_x = 0.25f; g.left_stick_y = -1f; g.right_stick_x = 0.5f; g.right_stick_y = 0.125f;
                    g.left_trigger = 0.75f; g.right_trigger = 1f;
                    g.a = true; g.y = true; g.dpad_left = true; g.start = true; g.right_bumper = true;
                    g.left_stick_button = true; g.touchpad = true;
                    g.type = Gamepad.Type.SONY_PS4_SUPPORTED_BY_KERNEL;
                    System.out.println(hex(g.toByteArray()));
                    break;
                }
                case "MAKE_COMMAND": {
                    Command c = new Command("CMD_NOTIFY_INIT_OP_MODE", "Drive TeleOp ü");
                    System.out.println(hex(c.toByteArray()) + " " + field(c, "mTimestamp"));
                    c.acknowledge();
                    System.out.println(hex(c.toByteArray()));
                    break;
                }
                case "MAKE_HEARTBEAT": {
                    Heartbeat h = Heartbeat.createWithTimeStamp();
                    h.setTimeZoneId("Europe/Bucharest");
                    h.setRobotState(RobotState.RUNNING);
                    h.t0 = 1000; h.t1 = 2000; h.t2 = 3000;
                    System.out.println(hex(h.toByteArray()) + " " + h.getTimestamp());
                    break;
                }
                case "MAKE_TELEMETRY": {
                    TelemetryMessage t = new TelemetryMessage();
                    t.setTag("");
                    t.setSorted(false);
                    t.setRobotState(RobotState.RUNNING);
                    t.addData("\u0000Ɓ", "second line");
                    t.addData("\u0000ƀ", "Heading: 90.0");
                    t.addData("$Robot$Battery$Level$", "12.71 V");
                    t.addData("speed", 0.5f);
                    System.out.println(hex(t.toByteArray()));
                    break;
                }
                default:
                    System.out.println("ERR unknown " + p[0]);
            }
            System.out.flush();
        }
    }
}
