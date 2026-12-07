"""
Reads game controllers through SDL2's GameController API (via pygame-ce).

SDL maps Xbox, PlayStation (DS4 / DualSense), Switch Pro, 8BitDo, Logitech and many generic
pads onto one standard layout, so gamepad1.a is always the bottom face button, etc.

Assignment works like the real Driver Station: hold START and press A to make a
controller gamepad1, START + B for gamepad2.
"""

from __future__ import annotations

import json
import queue
import time

import pygame
from pygame._sdl2 import controller as sdlc

from .client import AssignedGamepad
from .robocol import (BUTTON_BITS, GamepadState, TYPE_LOGITECH_F310,
                      TYPE_SONY_PS4_SUPPORTED_BY_KERNEL, TYPE_XBOX_360)

_AXIS_MAX = 32767.0
_TOUCHPAD_BUTTON = 20  # SDL_CONTROLLER_BUTTON_TOUCHPAD

_BUTTONS = {
    "a": pygame.CONTROLLER_BUTTON_A,
    "b": pygame.CONTROLLER_BUTTON_B,
    "x": pygame.CONTROLLER_BUTTON_X,
    "y": pygame.CONTROLLER_BUTTON_Y,
    "back": pygame.CONTROLLER_BUTTON_BACK,
    "guide": pygame.CONTROLLER_BUTTON_GUIDE,
    "start": pygame.CONTROLLER_BUTTON_START,
    "left_stick_button": pygame.CONTROLLER_BUTTON_LEFTSTICK,
    "right_stick_button": pygame.CONTROLLER_BUTTON_RIGHTSTICK,
    "left_bumper": pygame.CONTROLLER_BUTTON_LEFTSHOULDER,
    "right_bumper": pygame.CONTROLLER_BUTTON_RIGHTSHOULDER,
    "dpad_up": pygame.CONTROLLER_BUTTON_DPAD_UP,
    "dpad_down": pygame.CONTROLLER_BUTTON_DPAD_DOWN,
    "dpad_left": pygame.CONTROLLER_BUTTON_DPAD_LEFT,
    "dpad_right": pygame.CONTROLLER_BUTTON_DPAD_RIGHT,
}


def _deadzone(v: float, dz: float) -> float:
    v = max(-1.0, min(1.0, v))
    if abs(v) < dz:
        return 0.0
    out = (abs(v) - dz) / (1.0 - dz)
    return round(out if v > 0 else -out, 3)


def _guess_type(name: str) -> int:
    n = name.lower()
    if any(s in n for s in ("ps4", "ps5", "dualshock", "dualsense", "sony", "wireless controller")):
        return TYPE_SONY_PS4_SUPPORTED_BY_KERNEL
    if "logitech" in n and ("f310" in n or "dual action" in n):
        return TYPE_LOGITECH_F310
    return TYPE_XBOX_360


class Pad:
    def __init__(self, ctrl, instance_id: int):
        self.ctrl = ctrl
        self.instance_id = instance_id
        self.name = getattr(ctrl, "name", None) or "Controller"
        self.gamepad_type = _guess_type(self.name)
        self.state = GamepadState()
        self.changed_at_ms = int(time.monotonic() * 1000)
        self.has_touchpad = True

    def read(self, stick_dz: float, trigger_dz: float) -> GamepadState:
        c = self.ctrl
        ax = lambda a: c.get_axis(a) / _AXIS_MAX
        buttons = {k: False for k in BUTTON_BITS}
        for name, b in _BUTTONS.items():
            buttons[name] = bool(c.get_button(b))
        if self.has_touchpad:
            try:
                buttons["touchpad"] = bool(c.get_button(_TOUCHPAD_BUTTON))
            except (ValueError, pygame.error):
                self.has_touchpad = False
        state = GamepadState(
            left_stick_x=_deadzone(ax(pygame.CONTROLLER_AXIS_LEFTX), stick_dz),
            left_stick_y=_deadzone(ax(pygame.CONTROLLER_AXIS_LEFTY), stick_dz),
            right_stick_x=_deadzone(ax(pygame.CONTROLLER_AXIS_RIGHTX), stick_dz),
            right_stick_y=_deadzone(ax(pygame.CONTROLLER_AXIS_RIGHTY), stick_dz),
            left_trigger=_deadzone(ax(pygame.CONTROLLER_AXIS_TRIGGERLEFT), trigger_dz),
            right_trigger=_deadzone(ax(pygame.CONTROLLER_AXIS_TRIGGERRIGHT), trigger_dz),
            buttons=buttons,
        )
        if state != self.state:
            self.state = state
            self.changed_at_ms = int(time.monotonic() * 1000)
        return state


class ControllerManager:
    def __init__(self, stick_deadzone: float = 0.08, trigger_deadzone: float = 0.02,
                 auto_assign: bool = False, log=print):
        sdlc.init()
        self.stick_dz = stick_deadzone
        self.trigger_dz = trigger_deadzone
        self.auto_assign = auto_assign
        self.log = log
        self.pads: dict[int, Pad] = {}
        self.users: dict[int, int | None] = {1: None, 2: None}
        self._rumble_q: queue.Queue = queue.Queue()
        self._rumble: dict[int, tuple[float, list, int]] = {}  # user -> (start, steps, applied idx)
        for i in range(sdlc.get_count()):
            self.open(i)

    # ---------------------------------------------------------------- hotplug
    def handle_event(self, ev) -> None:
        if ev.type == pygame.CONTROLLERDEVICEADDED:
            self.open(ev.device_index)
        elif ev.type == pygame.CONTROLLERDEVICEREMOVED:
            self._drop(ev.instance_id)

    def open(self, device_index: int) -> None:
        try:
            if not sdlc.is_controller(device_index):
                return
            ctrl = sdlc.Controller(device_index)
            iid = ctrl.as_joystick().get_instance_id()
        except (pygame.error, ValueError, IndexError):
            return
        if iid in self.pads:
            return
        pad = Pad(ctrl, iid)
        self.pads[iid] = pad
        self.log(f"Controller connected: {pad.name}")
        if self.auto_assign and self.users[1] is None:
            self.users[1] = iid

    def _drop(self, iid: int) -> None:
        pad = self.pads.pop(iid, None)
        if pad:
            self.log(f"Controller disconnected: {pad.name}")
        for u in (1, 2):
            if self.users[u] == iid:
                self.users[u] = None

    # ---------------------------------------------------------------- per frame
    def update(self) -> None:
        for iid, pad in list(self.pads.items()):
            try:
                if not pad.ctrl.attached():
                    self._drop(iid)
                    continue
                s = pad.read(self.stick_dz, self.trigger_dz)
            except pygame.error:
                self._drop(iid)
                continue
            if s.buttons["start"] and s.buttons["a"]:
                self._assign(1, iid)
            elif s.buttons["start"] and s.buttons["b"]:
                self._assign(2, iid)
        self._update_rumble()

    def _assign(self, user: int, iid: int) -> None:
        if self.users[user] == iid:
            return
        other = 2 if user == 1 else 1
        if self.users[other] == iid:
            self.users[other] = None
        self.users[user] = iid
        self.log(f"{self.pads[iid].name} -> gamepad{user}")

    def pad_for(self, user: int) -> Pad | None:
        iid = self.users[user]
        return self.pads.get(iid) if iid is not None else None

    def assigned(self, user: int) -> AssignedGamepad | None:
        pad = self.pad_for(user)
        if pad is None:
            return None
        return AssignedGamepad(pad.state, pad.instance_id, pad.gamepad_type, pad.changed_at_ms)

    # ---------------------------------------------------------------- rumble
    def queue_rumble(self, effect_json: str) -> None:
        """Called from the network thread with the SDK's RumbleEffect JSON."""
        self._rumble_q.put(effect_json)

    def rumble_local(self, large: int, small: int, duration_ms: int) -> None:
        """Rumble every assigned controller (used for match-timer cues). large/small: 0..255."""
        now = time.monotonic()
        for user in (1, 2):
            if self.pad_for(user):
                self._rumble[user] = (now, [(large, small, duration_ms)], -1)

    def _update_rumble(self) -> None:
        now = time.monotonic()
        while not self._rumble_q.empty():
            try:
                eff = json.loads(self._rumble_q.get_nowait())
                user = int(eff.get("user", 1))
                steps = [(int(s.get("large", 0)), int(s.get("small", 0)), int(s.get("duration", 0)))
                         for s in eff.get("steps", [])]
                self._rumble[user] = (now, steps, -1)
            except (ValueError, TypeError, AttributeError, queue.Empty):
                continue
        for user, (start, steps, applied) in list(self._rumble.items()):
            pad = self.pad_for(user)
            elapsed_ms = (now - start) * 1000
            idx, t = None, 0
            for i, (_l, _s, d) in enumerate(steps):
                if d < 0 or elapsed_ms < t + d:
                    idx = i
                    break
                t += d
            try:
                if idx is None:
                    if pad:
                        pad.ctrl.stop_rumble()
                    del self._rumble[user]
                elif idx != applied:
                    large, small, d = steps[idx]
                    if pad:
                        remaining = 0 if d < 0 else max(1, int(t + d - elapsed_ms))
                        pad.ctrl.rumble(large / 255.0, small / 255.0, remaining)
                    self._rumble[user] = (start, steps, idx)
            except pygame.error:
                del self._rumble[user]
