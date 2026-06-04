"""
Floating always-on-top status pill for Flow.

Pure tkinter (stdlib) so it bundles into the exe with no extra deps.
Shows four states with animation:

  loading       -> soft pulsing dot,   "Loading model..."
  idle          -> dim mic dot,        "Hold Right Ctrl"
  listening     -> animated equalizer, "Listening..."
  transcribing  -> rotating spinner,   "Transcribing..."

set_state() is thread-safe: it only assigns a string that the animation
loop (running on the Tk main thread) reads each frame. Never call other Tk
methods from worker threads.
"""

import math
import tkinter as tk

# Windows uses this color as the transparent key so the pill has rounded,
# see-through corners. Picked to be unlikely to appear in the UI itself.
_TRANSPARENT_KEY = "#0a0b0c"

_THEME = {
    "loading":      {"text": "Loading model...", "accent": "#8b8fa3"},
    "idle":         {"text": "Hold Right Ctrl",  "accent": "#6b7280"},
    "capturing":    {"text": "Press key/mouse...", "accent": "#60a5fa"},
    "listening":    {"text": "Listening...",     "accent": "#3ddc84"},
    "transcribing": {"text": "Transcribing...",  "accent": "#f0b429"},
}

_PILL_BG = "#1e1e2e"
_TEXT_COLOR = "#e6e6ef"


class Overlay:
    def __init__(self, width=232, height=52):
        self.W, self.H = width, height
        self.state = "loading"
        self.hotkey_label = "Right Ctrl"
        self.tick = 0
        self._drag = (0, 0)

        self.root = tk.Tk()
        self.root.overrideredirect(True)          # no title bar / borders
        self.root.attributes("-topmost", True)    # stay above other windows
        self.root.config(bg=_TRANSPARENT_KEY)
        try:
            # Windows-only: makes the key color fully transparent (rounded look)
            self.root.attributes("-transparentcolor", _TRANSPARENT_KEY)
        except tk.TclError:
            pass

        self.canvas = tk.Canvas(
            self.root, width=self.W, height=self.H,
            bg=_TRANSPARENT_KEY, highlightthickness=0,
        )
        self.canvas.pack()

        self._place_bottom_center()

        self._menu = None
        self._menu_var = None

        # left button drags the pill; right button opens the menu
        self.canvas.bind("<Button-1>", self._on_press)
        self.canvas.bind("<B1-Motion>", self._on_move)
        self.canvas.bind("<Button-3>", self._popup_menu)

        self._animate()

    # ----------------------------- public API ---------------------------- #
    def set_state(self, state):
        """Thread-safe: just records the desired state."""
        if state in _THEME:
            self.state = state

    def set_menu(self, options, on_select, current=None, on_quit=None,
                 cleanup=None, on_cleanup_toggle=None,
                 on_hotkey_capture=None):
        """Build the right-click menu. Call once on the main thread.

        options: list of (key, label). on_select(key) fires on choice.
        current: the key to show as selected. on_quit: optional callback.
        cleanup: initial state of the text-cleanup toggle (bool), or None to
        omit it. on_cleanup_toggle(bool) fires when toggled.
        on_hotkey_capture: optional callback that arms capture of the next key
        or mouse-button press as the push-to-talk binding.
        """
        self._menu_var = tk.StringVar(value=current or (options[0][0] if options else ""))
        menu = tk.Menu(self.root, tearoff=0)
        menu.add_command(label="Speech model", state="disabled")
        menu.add_separator()
        for key, label in options:
            menu.add_radiobutton(
                label=label, value=key, variable=self._menu_var,
                command=lambda k=key: on_select(k),
            )
        if on_hotkey_capture is not None:
            menu.add_separator()
            menu.add_command(label="Set push-to-talk key...",
                             command=on_hotkey_capture)
        if cleanup is not None:
            menu.add_separator()
            self._cleanup_var = tk.BooleanVar(value=bool(cleanup))
            menu.add_checkbutton(
                label="Clean up text (grammar)",
                variable=self._cleanup_var,
                command=lambda: on_cleanup_toggle(self._cleanup_var.get()),
            )
        menu.add_separator()
        menu.add_command(label="Quit Flow",
                         command=on_quit or self.root.destroy)
        self._menu = menu

    def set_current(self, key):
        """Thread-safe: update which model shows as selected in the menu."""
        var = self._menu_var
        if var is not None:
            self.root.after(0, lambda: var.set(key))

    def set_hotkey(self, key, label):
        """Thread-safe: update idle text."""
        def _apply():
            self.hotkey_label = label

        self.root.after(0, _apply)

    def mainloop(self):
        self.root.mainloop()

    def _popup_menu(self, e):
        if self._menu is None:
            return
        try:
            self._menu.tk_popup(e.x_root, e.y_root)
        finally:
            self._menu.grab_release()

    # ----------------------------- placement ------------------------------ #
    def _place_bottom_center(self):
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        x = (sw - self.W) // 2
        y = sh - self.H - 70
        self.root.geometry(f"{self.W}x{self.H}+{x}+{y}")

    def _on_press(self, e):
        self._drag = (e.x, e.y)

    def _on_move(self, e):
        x = self.root.winfo_x() + (e.x - self._drag[0])
        y = self.root.winfo_y() + (e.y - self._drag[1])
        self.root.geometry(f"+{x}+{y}")

    # ----------------------------- drawing -------------------------------- #
    def _pill(self):
        """Draw the rounded stadium-shaped background."""
        h, w = self.H, self.W
        r = h // 2
        self.canvas.create_oval(0, 0, h, h, fill=_PILL_BG, outline="")
        self.canvas.create_oval(w - h, 0, w, h, fill=_PILL_BG, outline="")
        self.canvas.create_rectangle(r, 0, w - r, h, fill=_PILL_BG, outline="")

    def _indicator(self, cx, cy, accent):
        s = self.state
        if s == "listening":
            self._eq_bars(cx, cy, accent)
        elif s == "transcribing":
            self._spinner(cx, cy, accent)
        elif s == "loading":
            self._pulse_dot(cx, cy, accent)
        else:  # idle
            self.canvas.create_oval(cx - 5, cy - 5, cx + 5, cy + 5,
                                    fill=accent, outline="")

    def _eq_bars(self, cx, cy, accent):
        bars, bw, gap = 4, 4, 4
        total = bars * bw + (bars - 1) * gap
        x0 = cx - total / 2
        for i in range(bars):
            phase = self.tick * 0.35 + i * 0.9
            mag = (math.sin(phase) + 1) / 2          # 0..1
            bh = 6 + mag * 18
            x = x0 + i * (bw + gap)
            self.canvas.create_rectangle(
                x, cy - bh / 2, x + bw, cy + bh / 2,
                fill=accent, outline="", width=0,
            )

    def _spinner(self, cx, cy, accent):
        r = 11
        self.canvas.create_oval(cx - r, cy - r, cx + r, cy + r,
                                outline="#3a3a4d", width=3)
        start = (-self.tick * 9) % 360
        self.canvas.create_arc(
            cx - r, cy - r, cx + r, cy + r,
            start=start, extent=90, style=tk.ARC,
            outline=accent, width=3,
        )

    def _pulse_dot(self, cx, cy, accent):
        mag = (math.sin(self.tick * 0.2) + 1) / 2
        r = 4 + mag * 5
        self.canvas.create_oval(cx - r, cy - r, cx + r, cy + r,
                                fill=accent, outline="")

    def _animate(self):
        self.tick += 1
        self.canvas.delete("all")
        self._pill()

        theme = _THEME[self.state]
        text = theme["text"]
        if self.state == "idle":
            text = f"Hold {self.hotkey_label}"
        cy = self.H // 2
        self._indicator(self.H // 2, cy, theme["accent"])
        self.canvas.create_text(
            self.H + 6, cy, anchor="w",
            text=text, fill=_TEXT_COLOR,
            font=("Segoe UI", 11, "bold"),
        )
        self.root.after(40, self._animate)
