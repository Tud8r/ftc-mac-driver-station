"""Practice timer: phone-style countdown, and proof that it never touches the robot."""

import os
import sys
import time
import unittest

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

from macds.timer import Countdown, format_time  # noqa: E402


class TestCountdown(unittest.TestCase):
    def test_full_run(self):
        t = Countdown()
        self.assertTrue(t.idle)
        self.assertEqual(t.remaining(0), 120)
        self.assertEqual(t.toggle(0), "start")
        self.assertEqual(t.update(80), [])
        self.assertEqual(t.update(90.5), ["warn"])   # 29.5 s left
        self.assertEqual(t.update(100), [])          # warns once
        self.assertEqual(t.update(120), ["expire"])
        self.assertTrue(t.finished)
        self.assertEqual(t.remaining(130), 0)
        self.assertEqual(t.update(130), [])

    def test_pause_and_resume(self):
        t = Countdown()
        t.start(0)
        self.assertEqual(t.toggle(20), "pause")
        self.assertEqual(t.remaining(500), 100)      # frozen while paused
        self.assertEqual(t.update(500), [])
        self.assertEqual(t.toggle(1000), "resume")
        self.assertEqual(t.remaining(1010), 90)
        self.assertEqual(t.update(1075), ["warn"])   # 25 s left
        self.assertEqual(t.update(1099.9), [])
        self.assertEqual(t.update(1100), ["expire"])  # resumed at 1000 with 100 s left

    def test_reset_and_restart(self):
        t = Countdown()
        t.start(0)
        t.update(95)                                 # warned
        t.reset()
        self.assertTrue(t.idle)
        self.assertEqual(t.remaining(200), 120)
        t.start(200)
        self.assertEqual(t.update(291), ["warn"])    # warns again after reset
        t.update(320)
        self.assertTrue(t.finished)
        self.assertEqual(t.toggle(400), "start")     # Start after time's up restarts from the top
        self.assertEqual(t.remaining(400), 120)

    def test_custom_length(self):
        t = Countdown(duration=20)
        t.start(0)
        self.assertEqual(t.update(5), [])            # shorter than the 30 s cue: no warning
        self.assertEqual(t.update(20), ["expire"])

    def test_format(self):
        self.assertEqual([format_time(s) for s in (120, 119.2, 30, 9.01, 0)], ["2:00", "2:00", "0:30", "0:10", "0:00"])


class TestTimerLeavesRobotAlone(unittest.TestCase):
    def test_no_robot_commands(self):
        import pygame
        from macds.app import UI
        from macds.client import DriverStationClient
        from macds.controllers import ControllerManager
        from test_client import DS_PORT, RC_PORT, FakeRobot, wait_for

        pygame.init()
        screen = pygame.display.set_mode((1120, 720))
        robot = FakeRobot()
        client = DriverStationClient("127.0.0.1", port=RC_PORT, local_port=DS_PORT, log=lambda m: None)
        client.start()
        try:
            pads = ControllerManager(log=lambda m: None)
            ui = UI(screen, client, pads, "127.0.0.1", timer=Countdown(duration=0.4))
            ui.log = lambda m: None
            self.assertTrue(wait_for(lambda: len(client.snapshot().opmodes) == 2))
            client.start_opmode("Drive")
            self.assertTrue(wait_for(lambda: client.snapshot().opmode_running))

            ui.toggle_timer()                         # start
            end = time.monotonic() + 1.0
            while time.monotonic() < end:
                ui.tick(client.snapshot())
                ui.draw(client.snapshot())
                time.sleep(1 / 60)
            self.assertTrue(ui.timer.finished)
            time.sleep(0.3)
            self.assertTrue(client.snapshot().opmode_running, "timer must not stop the OpMode")
            self.assertEqual([c for c in robot.commands if c[0] != "CMD_REQUEST_OP_MODE_LIST"],
                             [("CMD_RUN_OP_MODE", "Drive")])

            client.stop_opmode()                      # starting/stopping OpModes doesn't touch the timer
            self.assertTrue(wait_for(lambda: not client.snapshot().opmode_running))
            ui.tick(client.snapshot())
            self.assertTrue(ui.timer.finished)
        finally:
            client.close(stop_opmode=False)
            robot.close()
            pygame.quit()


if __name__ == "__main__":
    unittest.main()
