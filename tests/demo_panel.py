"""Observe the ordinary Stream --demo entry without changing the child window."""
import ctypes
import json


def check(ok, message):
    if not ok:
        raise ValueError(message)


def configure_hidden(state):
    """Start shown on purpose. Only the player can persist the transition."""
    path = state / "settings.json"
    settings = json.loads(path.read_bytes())
    settings.update(close_start=True, auto_full=False, open_end=False)
    path.write_text(json.dumps(settings), encoding="utf-8")


def client_size(proc):
    # Query only the test child's window. Do not move, focus or capture it.
    user = ctypes.WinDLL("user32", use_last_error=True)
    handle = ctypes.c_void_p
    user.FindWindowExW.argtypes = [handle, handle, ctypes.c_wchar_p, ctypes.c_wchar_p]
    user.FindWindowExW.restype = handle
    hwnd = None
    owner = ctypes.c_ulong()
    while True:
        hwnd = user.FindWindowExW(None, hwnd, "BloodCueStreamWindow", None)
        check(hwnd and proc.poll() is None, "No live Stream test window")
        window = handle(hwnd)
        if user.GetWindowThreadProcessId(window, ctypes.byref(owner)) and owner.value == proc.pid:
            break
    check(user.IsWindowVisible(window) and not user.IsIconic(window), "Stream window not visible")
    # Use the same physical client coordinates as the per-monitor-aware child.
    user.SetThreadDpiAwarenessContext.argtypes = [handle]
    user.SetThreadDpiAwarenessContext.restype = handle
    previous = user.SetThreadDpiAwarenessContext(-4)
    check(previous, "Cannot read DPI-aware Stream geometry")
    try:
        rect = (ctypes.c_long * 4)()
        check(user.GetClientRect(window, ctypes.byref(rect)), "Cannot read Stream client size")
        dpi = user.GetDpiForWindow(window)
        check(proc.poll() is None and user.GetWindowThreadProcessId(window, ctypes.byref(owner))
              and owner.value == proc.pid, "Stream test window changed")
        return rect[2] - rect[0], rect[3] - rect[1], dpi
    finally:
        check(user.SetThreadDpiAwarenessContext(previous), "Cannot restore thread DPI context")


class DemoPanel:
    """Observe saved live model state on both builds, including uninstrumented main."""
    checkpoints = (1500, 3500, 5500)

    def __init__(self, state, *, hidden=True):
        self.state, self.hidden = state, hidden
        self.size, self.times = None, []
        panel, settings = self.files()
        # The legacy reproduction explicitly starts hidden and must reopen.
        check(panel.get("show") is hidden and "width" not in panel
              and settings.get("close_start", False) is hidden and "speed" not in settings
              and settings.get("offline") is True and settings.get("muted") is True,
              "Missing fresh Stream demo sentinel")

    def files(self):
        return tuple(json.loads((self.state / name).read_bytes())
                     for name in ("catalog-panel.json", "settings.json"))

    def readback(self):
        panel, settings = self.files()
        # width and speed are not in the input documents. A missing save, a
        # stale input or an ignored close_start cannot satisfy this check.
        check(panel.get("version") == 1 and panel.get("width") == 340
              and panel.get("show") is (not self.hidden)
              and settings.get("version") == 1 and settings.get("speed") == 200
              and settings.get("offline") is True and settings.get("comments") is True
              and settings.get("fps") == 60 and settings.get("close_start") is self.hidden
              and settings.get("auto_full") is False and settings.get("open_end") is False,
              "Stream demo did not save the expected live panel state")

    def tick(self, proc, row):
        n = len(self.times)
        elapsed = int(row["elapsed_ms"])
        if n == len(self.checkpoints) or elapsed < self.checkpoints[n]:
            return
        check(elapsed < self.checkpoints[n]+1000 and row["paused"] == "false"
              and row["rate_pct"] == "200", "Missed a playing Stream panel checkpoint")
        size = client_size(proc)
        width, height, dpi = size
        # Core window_layout uses prefs.show above the 545 DIP drawer threshold.
        check(48 <= dpi <= 960 and width*96 >= 545*dpi and height > 0
              and self.size in (None, size), "Stream client resized or in narrow drawer mode")
        self.readback()
        self.size = size
        self.times.append(elapsed)

    def finish(self):
        check(len(self.times) == len(self.checkpoints), "Missing live Stream panel observations")
        self.readback()
        width, height, dpi = self.size
        return dict(client_width_px=width, client_height_px=height, client_dpi=dpi,
                    panel_live_checks=len(self.times), panel_show=int(not self.hidden),
                    panel_exit_checked=1)


def no_panel_layer(displays):
    check(displays and all(r.get("panel_disabled") == "false" and
          all(r.get(k) == "0" for k in ("panel_width", "panel_height", "panel_copies", "panel_reuses"))
          for r in displays), "Unexpected or unverified panel layer in a control")
