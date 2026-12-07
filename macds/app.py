"""
Mac Driver Station: window + main loop.

    python -m macds                     # Control Hub (192.168.43.1)
    python -m macds --robot 192.168.49.1   # phone Robot Controller (Wi-Fi Direct)
"""

from __future__ import annotations

import argparse
import os
import sys
import time

# Must be set before SDL starts: keep reading controllers when this window isn't focused
# (the reason the FTC Dashboard gamepad drops out when you click another window).
os.environ.setdefault("SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS", "1")
os.environ.setdefault("SDL_JOYSTICK_HIDAPI_PS4_RUMBLE", "1")
os.environ.setdefault("SDL_JOYSTICK_HIDAPI_PS5_RUMBLE", "1")
os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")

import pygame  # noqa: E402

from . import robocol as rc  # noqa: E402
from .client import DriverStationClient, RobotStatus  # noqa: E402
from .controllers import ControllerManager, Pad  # noqa: E402
from .macos import keep_app_awake  # noqa: E402
from .timer import Beeper, Countdown, format_time  # noqa: E402

BG = (22, 24, 29)
PANEL = (32, 35, 42)
PANEL_2 = (40, 44, 53)
BORDER = (55, 60, 72)
TEXT = (232, 234, 238)
DIM = (145, 151, 163)
GREEN = (46, 204, 113)
RED = (231, 76, 60)
ORANGE = (243, 156, 18)
BLUE = (59, 130, 246)
YELLOW = (241, 196, 15)

FLAVOR_TABS = [("TELEOP", "TeleOp"), ("AUTONOMOUS", "Autonomous"), ("UTILITY", "Utility")]


def _font(names: list[str], size: int, bold: bool = False) -> pygame.font.Font:
    for n in names:
        path = pygame.font.match_font(n, bold=bold)
        if path:
            return pygame.font.Font(path, size)
    return pygame.font.Font(None, size + 4)


class UI:
    def __init__(self, screen, client: DriverStationClient, pads: ControllerManager, robot_ip: str,
                 timer: Countdown | None = None):
        self.screen = screen
        self.client = client
        self.pads = pads
        self.robot_ip = robot_ip
        self.timer = timer or Countdown()
        self.beeper = Beeper()
        ui = ["helveticaneue", "helvetica", "arial"]
        mono = ["menlo", "sfmono", "monaco", "couriernew"]
        self.f_title = _font(ui, 18, bold=True)
        self.f = _font(ui, 15)
        self.f_b = _font(ui, 15, bold=True)
        self.f_s = _font(ui, 12)
        self.f_big = _font(ui, 22, bold=True)
        self.f_timer = _font(ui, 30, bold=True)
        self.f_mono = _font(mono, 14)
        self.tab = "TELEOP"
        self.selected: str | None = None
        self.scroll = 0
        self.clickables: list[tuple[pygame.Rect, callable]] = []
        self.log_lines: list[tuple[float, str]] = []
        self.start_error = ""

    # ------------------------------------------------------------------ helpers
    def log(self, msg: str) -> None:
        print(msg, flush=True)
        self.log_lines.append((time.monotonic(), msg))
        del self.log_lines[:-6]

    def text(self, s, pos, font=None, color=TEXT, max_w=None):
        font = font or self.f
        if max_w is not None and font.size(s)[0] > max_w:
            while s and font.size(s + "…")[0] > max_w:
                s = s[:-1]
            s += "…"
        surf = font.render(s, True, color)
        self.screen.blit(surf, pos)
        return surf.get_width()

    def panel(self, rect, title=None):
        pygame.draw.rect(self.screen, PANEL, rect, border_radius=10)
        pygame.draw.rect(self.screen, BORDER, rect, 1, border_radius=10)
        if title:
            self.text(title, (rect.x + 14, rect.y + 10), self.f_b, DIM)

    def button(self, rect, label, color, action, enabled=True, font=None):
        c = color if enabled else PANEL_2
        pygame.draw.rect(self.screen, c, rect, border_radius=10)
        font = font or self.f_big
        surf = font.render(label, True, TEXT if enabled else DIM)
        self.screen.blit(surf, surf.get_rect(center=rect.center))
        if enabled:
            self.clickables.append((rect, action))

    def pill(self, x, y, label, color, font=None):
        font = font or self.f_s
        w = font.size(label)[0] + 20
        r = pygame.Rect(x, y, w, 24)
        pygame.draw.rect(self.screen, color, r, border_radius=12)
        surf = font.render(label, True, (15, 15, 18) if color in (GREEN, YELLOW, ORANGE) else TEXT)
        self.screen.blit(surf, surf.get_rect(center=r.center))
        return w

    # ------------------------------------------------------------------ practice timer
    # Independent of the robot: it never starts, stops or changes an OpMode.
    def tick(self, st: RobotStatus) -> None:
        """Runs every frame: advances the practice timer and plays its cues."""
        for ev in self.timer.update(time.monotonic()):
            self.beeper.play(ev)
            if ev == "warn":
                self.pads.rumble_local(200, 200, 300)
                self.log(f"Timer: {int(self.timer.warn_at)} seconds left")
            elif ev == "expire":
                self.pads.rumble_local(255, 255, 700)
                self.log("Timer: time's up")

    def toggle_timer(self) -> None:
        ev = self.timer.toggle(time.monotonic())
        if ev == "start":
            self.beeper.play("start")
            self.log(f"Timer started: {format_time(self.timer.duration)}")
        elif ev == "resume":
            self.log("Timer resumed")
        elif ev == "pause":
            self.log(f"Timer paused at {format_time(self.timer.remaining(time.monotonic()))}")

    def reset_timer(self) -> None:
        if not self.timer.idle:
            self.timer.reset()
            self.log(f"Timer reset to {format_time(self.timer.duration)}")

    # ------------------------------------------------------------------ OpMode actions
    def visible_opmodes(self, st: RobotStatus):
        return [o for o in st.opmodes if o.flavor == self.tab]

    def primary_action(self, st: RobotStatus):
        """Returns (label, color, callable|None) for the big DS button."""
        active = st.active_opmode != rc.STOP_OPMODE_NAME
        if not st.connected:
            return "INIT", BLUE, None
        if active and st.opmode_running:
            return "STOP", RED, self.client.stop_opmode
        if active and (self.selected in (None, st.active_opmode)):
            name = st.active_opmode
            return "START", GREEN, lambda: self.client.start_opmode(name)
        if self.selected:
            name = self.selected
            return "INIT", BLUE, lambda: self.client.init_opmode(name)
        return "INIT", BLUE, None

    def on_key(self, ev, st: RobotStatus):
        if ev.key in (pygame.K_SPACE, pygame.K_ESCAPE):
            if st.active_opmode != rc.STOP_OPMODE_NAME:
                self.client.stop_opmode()
        elif ev.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
            _l, _c, action = self.primary_action(st)
            if action:
                action()
        elif ev.key in (pygame.K_UP, pygame.K_DOWN):
            ops = self.visible_opmodes(st)
            if ops:
                names = [o.name for o in ops]
                i = names.index(self.selected) if self.selected in names else -1
                i = max(0, min(len(names) - 1, i + (1 if ev.key == pygame.K_DOWN else -1)))
                self.selected = names[i]
        elif ev.key == pygame.K_TAB:
            tabs = [f for f, _ in FLAVOR_TABS if f != "UTILITY" or any(o.flavor == "UTILITY" for o in st.opmodes)]
            self.tab = tabs[(tabs.index(self.tab) + 1) % len(tabs)] if self.tab in tabs else tabs[0]
            self.scroll = 0
        elif ev.key == pygame.K_r:
            self.client.request_opmode_list()
        elif ev.key == pygame.K_t:
            self.toggle_timer()
        elif ev.key in (pygame.K_BACKSPACE, pygame.K_DELETE):
            self.reset_timer()

    def on_click(self, pos):
        for rect, action in reversed(self.clickables):
            if rect.collidepoint(pos):
                action()
                return

    def on_wheel(self, dy):
        self.scroll = max(0, self.scroll - dy * 30)

    # ------------------------------------------------------------------ drawing
    def draw(self, st: RobotStatus):
        self.clickables = []
        scr = self.screen
        W, H = scr.get_size()
        scr.fill(BG)

        # ---- header
        self.text("Mac Driver Station", (16, 15), self.f_title)
        x = 210
        if self.start_error:
            x += self.pill(x, 14, self.start_error, RED) + 8
        elif st.protocol_mismatch:
            x += self.pill(x, 14, "Robot SDK not supported", RED) + 8
        elif st.another_ds_connected:
            x += self.pill(x, 14, "Another Driver Station is connected — turn it off", ORANGE) + 8
        elif st.connected:
            ping = f" · {st.ping_ms:.0f} ms" if st.ping_ms is not None else ""
            x += self.pill(x, 14, f"Connected {self.robot_ip}{ping}", GREEN) + 8
        else:
            x += self.pill(x, 14, f"Searching for robot at {self.robot_ip} — join its Wi-Fi", RED) + 8
        if st.connected:
            if st.robot_state == 4:
                x += self.pill(x, 14, "EMERGENCY STOP — restart robot", RED) + 8
            elif st.opmode_running:
                x += self.pill(x, 14, "RUNNING", GREEN) + 8
            elif st.active_opmode != rc.STOP_OPMODE_NAME:
                x += self.pill(x, 14, "INIT", YELLOW) + 8
            else:
                x += self.pill(x, 14, "Stopped", PANEL_2) + 8
            if st.battery:
                x += self.pill(x, 14, f"Battery {st.battery}", PANEL_2) + 8
        if not self.timer.idle:
            left = self.timer.remaining(time.monotonic())
            if self.timer.finished:
                label, color = "Time's up", RED
            elif self.timer.paused:
                label, color = f"Timer {format_time(left)} (paused)", PANEL_2
            else:
                label, color = f"Timer {format_time(left)}", self._timer_color(left, BLUE)
            x += self.pill(x, 14, label, color) + 8

        top = 52
        left_w = min(380, int(W * 0.36))
        ctrl_h = 186
        # ---- OpMode list
        lst = pygame.Rect(12, top, left_w, H - top - ctrl_h - 24)
        self.panel(lst)
        self._draw_opmode_list(lst, st)
        # ---- controls
        ctl = pygame.Rect(12, H - ctrl_h - 12, left_w, ctrl_h)
        self._draw_controls(ctl, st)

        # ---- right side
        rx = left_w + 24
        rw = W - rx - 12
        gp_h = 244
        gp = pygame.Rect(rx, top, rw, gp_h)
        self.panel(gp)
        self._draw_gamepads(gp)
        tel = pygame.Rect(rx, top + gp_h + 12, rw, H - top - gp_h - 24)
        self.panel(tel)
        self._draw_telemetry(tel, st)

        # ---- toast
        if st.toast and time.monotonic() - st.toast_time < 4:
            surf = self.f.render(st.toast, True, TEXT)
            r = surf.get_rect(midbottom=(W // 2, H - 24)).inflate(28, 16)
            pygame.draw.rect(scr, (60, 64, 76), r, border_radius=10)
            scr.blit(surf, surf.get_rect(center=r.center))

    def _draw_opmode_list(self, rect, st: RobotStatus):
        has_util = any(o.flavor == "UTILITY" for o in st.opmodes)
        tabs = [(f, n) for f, n in FLAVOR_TABS if f != "UTILITY" or has_util]
        if self.tab not in [f for f, _ in tabs]:
            self.tab = "TELEOP"
        tw = (rect.w - 24) // len(tabs)
        for i, (flavor, label) in enumerate(tabs):
            r = pygame.Rect(rect.x + 12 + i * tw, rect.y + 12, tw - 6, 32)
            sel = flavor == self.tab
            pygame.draw.rect(self.screen, BLUE if sel else PANEL_2, r, border_radius=8)
            count = sum(1 for o in st.opmodes if o.flavor == flavor)
            s = self.f_b.render(f"{label} ({count})", True, TEXT if sel else DIM)
            self.screen.blit(s, s.get_rect(center=r.center))

            def pick(f=flavor):
                self.tab, self.scroll = f, 0
            self.clickables.append((r, pick))

        area = pygame.Rect(rect.x + 8, rect.y + 54, rect.w - 16, rect.h - 62)
        ops = self.visible_opmodes(st)
        if not st.connected:
            self.text("Not connected", (area.x + 8, area.y + 8), color=DIM)
            return
        if not st.opmodes:
            self.text("Waiting for OpMode list… (R to refresh)", (area.x + 8, area.y + 8), color=DIM)
            return
        rows = []
        last_group = None
        for o in ops:
            if o.group and o.group != last_group:
                rows.append(("group", o.group))
            last_group = o.group
            rows.append(("op", o))
        row_h = {"group": 24, "op": 34}
        total = sum(row_h[k] for k, _ in rows)
        self.scroll = max(0, min(self.scroll, max(0, total - area.h)))
        prev_clip = self.screen.get_clip()
        self.screen.set_clip(area)
        y = area.y - self.scroll
        for kind, item in rows:
            h = row_h[kind]
            if y + h >= area.y and y <= area.bottom:
                if kind == "group":
                    self.text(item.upper(), (area.x + 8, y + 6), self.f_s, DIM)
                else:
                    r = pygame.Rect(area.x, y, area.w, h - 2)
                    if item.name == self.selected:
                        pygame.draw.rect(self.screen, (37, 64, 115), r, border_radius=6)
                    if item.name == st.active_opmode:
                        pygame.draw.rect(self.screen, GREEN if st.opmode_running else YELLOW,
                                         (r.x, r.y + 6, 4, r.h - 12), border_radius=2)
                    self.text(item.name, (r.x + 14, r.y + 8), max_w=r.w - 24)

                    def choose(n=item.name):
                        self.selected = n
                    if r.clip(area).h > 0:
                        self.clickables.append((r.clip(area), choose))
            y += h
        self.screen.set_clip(prev_clip)

    def _draw_controls(self, rect, st: RobotStatus):
        self.panel(rect)
        active = st.active_opmode != rc.STOP_OPMODE_NAME
        if active:
            label = ("Running: " if st.opmode_running else "Initialized: ") + st.active_opmode
        else:
            label = f"Selected: {self.selected}" if self.selected else "Select an OpMode"

        self.text(label, (rect.x + 14, rect.y + 12), self.f_b, max_w=rect.w - 28)

        txt, color, action = self.primary_action(st)
        bw = rect.w - 28
        show_stop = active and not st.opmode_running
        if show_stop:
            bw = (rect.w - 38) * 2 // 3
        b = pygame.Rect(rect.x + 14, rect.y + 46, bw, 58)
        self.button(b, txt, color, action, enabled=action is not None)
        if show_stop:
            s = pygame.Rect(b.right + 10, b.y, rect.right - 14 - b.right - 10, 58)
            self.button(s, "STOP", RED, self.client.stop_opmode)

        self._draw_timer_row(pygame.Rect(rect.x + 14, b.bottom + 12, rect.w - 28, 38))

        self.text("Enter: INIT/START  ·  Space: STOP  ·  T: timer  ·  Delete: reset",
                  (rect.x + 14, rect.bottom - 26), self.f_s, DIM, max_w=rect.w - 28)

    def _draw_timer_row(self, row):
        """Phone-style practice timer: clock + Start/Pause/Resume + Reset. Doesn't touch the robot."""
        now = time.monotonic()
        t = self.timer
        left = t.remaining(now)
        if t.finished:
            blink = now - (t.finished_at or now) < 10 and int(now * 2) % 2
            color = PANEL_2 if blink else RED
        elif t.running:
            color = self._timer_color(left, TEXT)
        elif t.paused:
            color = TEXT
        else:
            color = DIM
        surf = self.f_timer.render(format_time(left), True, color)
        self.screen.blit(surf, surf.get_rect(midleft=(row.x, row.centery)))
        state = "time's up" if t.finished else "paused" if t.paused else "" if t.running else "practice timer"
        if state:
            self.text(state, (row.x + surf.get_width() + 10, row.centery - 8), self.f_s, DIM)

        reset = pygame.Rect(row.right - 76, row.y + 2, 76, row.h - 4)
        main = pygame.Rect(reset.x - 8 - 96, row.y + 2, 96, row.h - 4)
        main_label = "Pause" if t.running else "Resume" if t.paused else "Start"
        self.button(main, main_label, BORDER if t.running else BLUE, self.toggle_timer, font=self.f_b)
        self.button(reset, "Reset", BORDER, self.reset_timer, enabled=not t.idle, font=self.f_b)

    def _timer_color(self, left: float, normal):
        if left <= 10:
            return RED
        if left <= self.timer.warn_at:
            return YELLOW
        return normal

    def _draw_gamepads(self, rect):
        half = (rect.w - 36) // 2
        for i, user in enumerate((1, 2)):
            r = pygame.Rect(rect.x + 12 + i * (half + 12), rect.y + 12, half, rect.h - 52)
            pygame.draw.rect(self.screen, PANEL_2, r, border_radius=8)
            pad = self.pads.pad_for(user)
            self.text(f"gamepad{user}", (r.x + 12, r.y + 8), self.f_b)
            if pad is None:
                hint = "Hold START + " + ("A" if user == 1 else "B")
                self.text(hint, (r.x + 12, r.y + 34), color=DIM)
                self.text("on a controller to assign it", (r.x + 12, r.y + 56), self.f_s, DIM)
                continue
            self.text(pad.name, (r.x + 100, r.y + 10), self.f_s, DIM, max_w=r.w - 110)
            self._draw_pad_state(r, pad)
        names = [p.name + (" (gp1)" if self.pads.users[1] == iid else " (gp2)" if self.pads.users[2] == iid else "")
                 for iid, p in self.pads.pads.items()]
        line = "Controllers: " + (", ".join(names) if names else "none detected — connect one via USB or Bluetooth")
        self.text(line, (rect.x + 14, rect.bottom - 30), self.f_s, DIM, max_w=rect.w - 28)

    def _draw_pad_state(self, r, pad: Pad):
        s = pad.state
        cy = r.y + 78
        for j, (x, y, pressed) in enumerate(((s.left_stick_x, s.left_stick_y, s.buttons["left_stick_button"]),
                                              (s.right_stick_x, s.right_stick_y, s.buttons["right_stick_button"]))):
            cx = r.x + 46 + j * 84
            pygame.draw.circle(self.screen, BORDER, (cx, cy), 30, 2)
            pygame.draw.circle(self.screen, BLUE if pressed else TEXT, (int(cx + x * 26), int(cy + y * 26)), 7)
        for j, v in enumerate((s.left_trigger, s.right_trigger)):
            bx = r.x + 188 + j * 18
            pygame.draw.rect(self.screen, BORDER, (bx, cy - 30, 10, 60), 1, border_radius=3)
            h = int(58 * v)
            if h:
                pygame.draw.rect(self.screen, BLUE, (bx + 1, cy + 29 - h, 8, h), border_radius=2)
        rows = [
            [("LB", "left_bumper"), ("RB", "right_bumper"), ("Up", "dpad_up"), ("Down", "dpad_down"),
             ("Left", "dpad_left"), ("Right", "dpad_right"), ("LS", "left_stick_button"),
             ("RS", "right_stick_button")],
            [("A", "a"), ("B", "b"), ("X", "x"), ("Y", "y"), ("Back", "back"), ("Start", "start"),
             ("Guide", "guide"), ("Touchpad", "touchpad")],
        ]
        for ri, row in enumerate(rows):
            x, y = r.x + 12, r.bottom - 58 + ri * 26
            for label, key in row:
                w = self.f_s.size(label)[0] + 12
                if x + w > r.right - 8:
                    break
                on = s.buttons.get(key)
                cr = pygame.Rect(x, y, w, 22)
                pygame.draw.rect(self.screen, BLUE if on else PANEL, cr, border_radius=5)
                surf = self.f_s.render(label, True, TEXT if on else DIM)
                self.screen.blit(surf, surf.get_rect(center=cr.center))
                x += w + 4
        vx, mw = r.x + 230, r.right - r.x - 238
        if mw > 70:
            for k, line in enumerate((f"lx {s.left_stick_x:+.2f} ly {s.left_stick_y:+.2f}",
                                      f"rx {s.right_stick_x:+.2f} ry {s.right_stick_y:+.2f}",
                                      f"lt {s.left_trigger:.2f}  rt {s.right_trigger:.2f}")):
                self.text(line, (vx, cy - 28 + k * 19), self.f_s, DIM, max_w=mw)

    def _draw_telemetry(self, rect, st: RobotStatus):
        title = "Telemetry"
        if st.active_opmode != rc.STOP_OPMODE_NAME:
            title += f" — {st.active_opmode}"
        self.text(title, (rect.x + 14, rect.y + 10), self.f_b, DIM, max_w=rect.w - 28)
        y = rect.y + 38
        msgs = []
        if self.start_error:
            msgs.append((self.start_error, RED))
        if st.protocol_mismatch:
            msgs.append((st.protocol_mismatch, RED))
        if st.system_error:
            msgs.append((st.system_error, RED))
        if st.system_warning:
            msgs.append((st.system_warning, YELLOW))
        for m, c in msgs:
            for line in _wrap(m, self.f, rect.w - 28):
                self.text(line, (rect.x + 14, y), self.f, c)
                y += 20
        line_h = self.f_mono.get_linesize()
        bottom_reserved = 6 * 16 + 10
        for line in st.telemetry_lines:
            for sub in (line.split("\n") or [""]):
                if y + line_h > rect.bottom - bottom_reserved:
                    break
                self.text(sub, (rect.x + 14, y), self.f_mono, max_w=rect.w - 28)
                y += line_h
        # app log at the bottom
        ly = rect.bottom - bottom_reserved + 6
        pygame.draw.line(self.screen, BORDER, (rect.x + 12, ly - 6), (rect.right - 12, ly - 6))
        for _t, msg in self.log_lines[-6:]:
            self.text(msg, (rect.x + 14, ly), self.f_s, DIM, max_w=rect.w - 28)
            ly += 16


def _wrap(text: str, font, width: int) -> list[str]:
    out = []
    for para in text.split("\n"):
        words, line = para.split(" "), ""
        for w in words:
            cand = (line + " " + w).strip()
            if font.size(cand)[0] <= width or not line:
                line = cand
            else:
                out.append(line)
                line = w
        out.append(line)
    return out[:8]


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Drive an FTC robot from a Mac, like the Driver Station app.")
    p.add_argument("--robot", default="192.168.43.1",
                   help="Robot Controller IP (Control Hub: 192.168.43.1, phone RC: 192.168.49.1)")
    p.add_argument("--deadzone", type=float, default=0.08, help="joystick deadzone 0..1 (default 0.08)")
    p.add_argument("--auto-assign", action="store_true",
                   help="make the first controller gamepad1 without pressing START+A")
    p.add_argument("--timer-seconds", type=float, default=120.0,
                   help="practice timer length in seconds (default 120 = 2:00)")
    args = p.parse_args(argv)

    if sys.platform != "darwin":
        print("Mac Driver Station only runs on macOS for now.", file=sys.stderr)
        return 1

    keep_app_awake()
    pygame.init()
    pygame.display.set_caption("Mac Driver Station")
    screen = pygame.display.set_mode((1120, 720), pygame.RESIZABLE)

    client = DriverStationClient(args.robot)
    ui_holder = {}
    log = lambda m: ui_holder["ui"].log(m) if "ui" in ui_holder else print(m)
    client.log = log
    pads = ControllerManager(stick_deadzone=args.deadzone, auto_assign=args.auto_assign, log=log)
    ui = UI(screen, client, pads, args.robot, timer=Countdown(duration=args.timer_seconds))
    ui_holder["ui"] = ui
    client.on_rumble = pads.queue_rumble
    try:
        client.start()
        ui.log(f"Talking to {args.robot}:{rc.PORT} — waiting for the robot")
    except OSError as e:
        ui.start_error = f"Can't open UDP port {rc.PORT} ({e.strerror}). Is another copy running?"

    clock = pygame.time.Clock()
    frame = 0
    running = True
    while running:
        st = client.snapshot()
        for ev in pygame.event.get():
            if ev.type == pygame.QUIT:
                running = False
            elif ev.type in (pygame.CONTROLLERDEVICEADDED, pygame.CONTROLLERDEVICEREMOVED):
                pads.handle_event(ev)
            elif ev.type == pygame.KEYDOWN:
                if ev.key == pygame.K_q and ev.mod & pygame.KMOD_META:
                    running = False
                else:
                    ui.on_key(ev, st)
            elif ev.type == pygame.MOUSEBUTTONDOWN and ev.button == 1:
                ui.on_click(ev.pos)
            elif ev.type == pygame.MOUSEWHEEL:
                ui.on_wheel(ev.y)
        ui.tick(st)
        pads.update()
        client.set_gamepads(pads.assigned(1), pads.assigned(2))
        if frame % 2 == 0:  # poll controllers at 120 Hz, draw at 60 Hz
            ui.draw(st)
            pygame.display.flip()
        frame += 1
        clock.tick(120)

    client.close(stop_opmode=True)
    pygame.quit()
    return 0


if __name__ == "__main__":
    sys.exit(main())
