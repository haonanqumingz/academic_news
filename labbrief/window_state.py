"""Remember the desktop's normal bounds and its last non-minimized state."""

import logging

from labbrief import config_storage


def fit(bounds, areas, minimum):
    """Keep the title bar and controls visible. The first work area is the primary."""
    x, y, width, height = bounds

    def overlap(area):
        left, top, w, h = area
        return (max(0, min(x + width, left + w) - max(x, left))
                * max(0, min(y + height, top + h) - max(y, top)))

    area = max(areas, key=overlap)
    left, top, w, h = area
    visible = overlap(area)
    width = min(w, max(width, minimum[0]))
    height = min(h, max(height, minimum[1]))
    if not visible:
        x, y = left + (w - width) // 2, top + (h - height) // 2
    return (min(max(x, left), left + w - width),
            min(max(y, top), top + h - height), width, height)


def _load(path):
    try:
        record = config_storage.read(path)
    except Exception:
        # DPAPI failures and malformed files must never prevent a launch.
        logging.warning("Could not load window placement")
        return None
    if not isinstance(record, dict) or type(record.get("maximized")) is not bool:
        return None
    rect = record.get("bounds")
    if (isinstance(rect, list) and len(rect) == 4 and all(type(n) is int for n in rect)
            and rect[2] > 0 and rect[3] > 0):
        return record
    return None


class WindowState:
    def __init__(self, form, forms):
        self.form = form
        self.forms = forms
        self.path = config_storage.user_path("window", 1)
        self.saved = self.current = _load(self.path)
        self.minimum = form.MinimumSize.Width, form.MinimumSize.Height

    def restore(self):
        form = self.form
        state = self.forms.FormWindowState
        if form.WindowState == state.Minimized:
            form.WindowState = state.Normal
        if not self.current:
            return
        # Use native physical coordinates throughout. pywebview's x/y parameters
        # would scale a rectangle read from WinForms a second time.
        screens = sorted(self.forms.Screen.AllScreens, key=lambda screen: not screen.Primary)
        areas = [(r.X, r.Y, r.Width, r.Height) for r in (s.WorkingArea for s in screens)
                 if r.Width > 0 and r.Height > 0]
        if not areas:
            return
        x, y, w, h = fit(self.current["bounds"], areas, self.minimum)
        form.StartPosition = self.forms.FormStartPosition.Manual
        form.WindowState = state.Normal
        minimum = form.MinimumSize
        minimum.Width, minimum.Height = min(w, self.minimum[0]), min(h, self.minimum[1])
        form.MinimumSize = minimum
        form.SetBounds(x, y, w, h)
        if self.current["maximized"]:
            form.WindowState = state.Maximized

    def remember(self, closing=False):
        """Sample on the tray timer. Write once after motion stops or before hiding."""
        form = self.form
        state = self.forms.FormWindowState
        if form.Visible and form.WindowState != state.Minimized:
            maximized = form.WindowState == state.Maximized
            rect = form.RestoreBounds if maximized else form.Bounds
            if rect.Width > 0 and rect.Height > 0:
                value = {"bounds": [rect.X, rect.Y, rect.Width, rect.Height], "maximized": maximized}
                if value != self.current:
                    self.current = value
                    if not closing:
                        return
        if self.current != self.saved:
            try:
                config_storage.write(self.path, self.current)
            except (OSError, ValueError):
                logging.warning("Could not save window placement")
            # Avoid retrying failed writes every 400 ms. A later move retries.
            self.saved = self.current
