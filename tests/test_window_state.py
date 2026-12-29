"""Desktop window placement, without starting the app or opening the user's profile."""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

from labbrief import config_storage, store, window_state


def rect(x, y, width, height):
    return NS(X=x, Y=y, Width=width, Height=height)


class WindowStateTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        settings = patch.multiple(store, DATA=Path(tmp.name), PERSONAL=True)
        settings.start()
        self.addCleanup(settings.stop)
        self.main = NS(Primary=True, WorkingArea=rect(0, 0, 1920, 1040))
        self.left = NS(Primary=False, WorkingArea=rect(-1600, -100, 1600, 860))
        self.forms = NS(FormWindowState=NS(Normal=0, Minimized=1, Maximized=2),
                        FormStartPosition=NS(Manual=1), Screen=NS(AllScreens=[self.left, self.main]))
        self.window = NS(Visible=True, WindowState=0, MinimumSize=NS(Width=800, Height=550),
                         Bounds=rect(-1520, -30, 1160, 720), StartPosition=0)
        self.window.SetBounds = lambda *xywh: setattr(self.window, "Bounds", rect(*xywh))
        self.state = window_state.WindowState(self.window, self.forms)

    def reopen(self):
        self.window.Bounds = rect(0, 0, 800, 550)
        self.window.WindowState = 0
        self.state = window_state.WindowState(self.window, self.forms)
        self.state.restore()

    def test_negative_monitor_and_debounced_changes(self):
        with patch.object(config_storage, "write", wraps=config_storage.write) as save:
            self.state.remember()
            self.window.Bounds.X += 20
            self.state.remember()
            save.assert_not_called()
            self.state.remember()
            self.state.remember()
            save.assert_called_once()
        self.reopen()
        self.assertEqual(self.window.Bounds, rect(-1500, -30, 1160, 720))

    def test_maximized_hidden_and_minimized_preserve_normal_bounds(self):
        self.window.RestoreBounds = self.window.Bounds
        self.window.WindowState = 2
        self.window.Bounds = rect(-1608, -108, 1616, 876)
        self.state.remember(closing=True)
        self.window.Visible = False
        self.window.WindowState = 0
        self.state.remember(closing=True)
        self.reopen()
        self.assertEqual(self.window.WindowState, 2)
        self.assertEqual(self.window.Bounds, rect(-1520, -30, 1160, 720))
        self.window.Visible = True
        self.window.WindowState = 1
        self.window.Bounds = rect(-32000, -32000, 160, 30)
        self.state.remember(closing=True)
        self.state.restore()
        self.assertEqual(self.window.WindowState, 2)
        self.assertEqual(self.window.Bounds, rect(-1520, -30, 1160, 720))

    def test_unplugged_monitor_and_smaller_work_area(self):
        self.state.remember(closing=True)
        self.forms.Screen.AllScreens = [self.main]
        self.reopen()
        self.assertEqual(self.window.Bounds, rect(380, 160, 1160, 720))
        self.main.WorkingArea = rect(0, 40, 768, 480)
        self.state.restore()
        self.assertEqual(self.window.Bounds, rect(0, 40, 768, 480))
        self.assertEqual(self.window.MinimumSize, NS(Width=768, Height=480))

    def test_off_screen_and_oversized_bounds_are_clamped(self):
        fit = window_state.fit
        monitors = [(0, 40, 1920, 1040), (-1600, -100, 1600, 860)]
        self.assertEqual(fit((-1200, -140, 8000, 9000), monitors, (800, 550)), monitors[0])
        self.assertEqual(fit((-950, -130, 1024, 650), monitors, (800, 550)), (-1024, -100, 1024, 650))
        self.assertEqual(fit((1740, 800, 200, 120), monitors, (800, 550)), (1120, 530, 800, 550))

    def test_hidden_startup_and_bad_config_use_default(self):
        self.window.Visible = False
        self.state.remember(closing=True)
        self.assertFalse(self.state.path.exists())
        for val in [None, [], {}, {"bounds": [0, False, 0, 1], "maximized": True},
                    {"bounds": [0, 0, 1, 2], "maximized": "false"}]:
            with patch.object(config_storage, "read", return_value=val):
                self.reopen()
                self.assertEqual(self.window.StartPosition, 0)
        with patch.object(config_storage, "read", side_effect=OSError), self.assertLogs(level="WARNING"):
            self.reopen()
        self.assertEqual(self.window.StartPosition, 0)

    def test_failed_write_keeps_old_placement_and_app_running(self):
        self.state.remember(closing=True)
        self.window.Bounds.X += 10
        with patch.object(Path, "replace", side_effect=PermissionError), self.assertLogs(level="WARNING"):
            self.state.remember(closing=True)
        self.reopen()
        self.assertEqual(self.window.Bounds.X, -1520)
