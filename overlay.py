"""
Floating always-on-top live status line for Flow.

Uses PySide6 for anti-aliased drawing and proper translucent, frameless window
rendering. The public Overlay API is intentionally kept compatible with the
old tkinter overlay used by flow.py.
"""

import math
import sys

from PySide6.QtCore import QObject, QPoint, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QActionGroup, QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QApplication, QMenu, QWidget


_THEME = {
    "loading": {
        "accent": QColor("#a78bfa"),
        "glow": QColor(167, 139, 250, 72),
    },
    "idle": {
        "accent": QColor("#050607"),
        "glow": QColor(255, 255, 255, 28),
    },
    "capturing": {
        "accent": QColor("#67e8f9"),
        "glow": QColor(103, 232, 249, 74),
    },
    "listening": {
        "accent": QColor("#f5f7fb"),
        "glow": QColor(255, 255, 255, 62),
    },
    "transcribing": {
        "accent": QColor("#f8d36b"),
        "glow": QColor(248, 211, 107, 82),
    },
    "pasting": {
        "accent": QColor("#22c55e"),
        "glow": QColor(34, 197, 94, 92),
    },
}


class _RootShim:
    def __init__(self, widget):
        self._widget = widget

    def destroy(self):
        self._widget.close()
        app = QApplication.instance()
        if app is not None:
            app.quit()


class _Bridge(QObject):
    state_changed = Signal(str)
    current_changed = Signal(str)
    level_changed = Signal(float)


class _OverlayWidget(QWidget):
    def __init__(self, width, height):
        super().__init__()
        self.W, self.H = width, height
        self.state = "loading"
        self.tick = 0
        self._drag_offset = QPoint()
        self._levels = [0.0] * 28
        self._target_level = 0.0
        self._menu = None
        self._menu_actions = {}
        self._hover = False

        self.setFixedSize(self.W, self.H)
        self.setWindowFlags(
            Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.Tool
        )
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setMouseTracking(True)

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._on_tick)
        self._timer.start(16)

    def _line_bounds(self):
        return 10, self.W - 44

    def place_bottom_center(self):
        screen = QApplication.primaryScreen().availableGeometry()
        x = screen.x() + (screen.width() - self.W) // 2
        y = screen.y() + screen.height() - self.H - 72
        self.move(x, y)

    def set_state(self, state):
        if state in _THEME:
            self.state = state
            if state not in ("loading", "listening", "transcribing", "pasting"):
                self._target_level = 0.0
                self._levels = [0.0] * len(self._levels)
            self.update()

    def set_current(self, key):
        action = self._menu_actions.get(key)
        if action is not None:
            action.setChecked(True)

    def set_level(self, level):
        self._target_level = max(0.0, min(1.0, float(level)))

    def build_menu(self, options, on_select, current=None, on_quit=None,
                   cleanup=None, on_cleanup_toggle=None,
                   learn_from_edits=None, on_learn_from_edits_toggle=None,
                   on_hotkey_capture=None):
        menu = QMenu(self)
        menu.setStyleSheet("""
            QMenu {
                background: rgba(18, 20, 23, 238);
                color: #f6f7f9;
                border: 1px solid rgba(255, 255, 255, 28);
                border-radius: 10px;
                padding: 7px;
            }
            QMenu::item {
                padding: 7px 26px 7px 12px;
                border-radius: 6px;
            }
            QMenu::item:selected {
                background: rgba(255, 255, 255, 22);
            }
            QMenu::separator {
                height: 1px;
                background: rgba(255, 255, 255, 24);
                margin: 7px 4px;
            }
        """)

        heading = QAction("Speech model", menu)
        heading.setEnabled(False)
        menu.addAction(heading)
        menu.addSeparator()

        group = QActionGroup(menu)
        group.setExclusive(True)
        self._menu_actions = {}
        for key, label in options:
            action = QAction(label, menu)
            action.setCheckable(True)
            action.setActionGroup(group)
            action.triggered.connect(lambda _checked=False, k=key: on_select(k))
            if key == current:
                action.setChecked(True)
            menu.addAction(action)
            self._menu_actions[key] = action

        if on_hotkey_capture is not None:
            menu.addSeparator()
            menu.addAction("Set push-to-talk shortcut...", on_hotkey_capture)

        if cleanup is not None:
            menu.addSeparator()
            action = QAction("Clean up text (grammar)", menu)
            action.setCheckable(True)
            action.setChecked(bool(cleanup))
            action.triggered.connect(lambda checked: on_cleanup_toggle(bool(checked)))
            menu.addAction(action)

        if learn_from_edits is not None:
            if cleanup is None:
                menu.addSeparator()
            action = QAction("Learn from edits", menu)
            action.setCheckable(True)
            action.setChecked(bool(learn_from_edits))
            action.triggered.connect(
                lambda checked: on_learn_from_edits_toggle(bool(checked))
            )
            menu.addAction(action)

        menu.addSeparator()
        menu.addAction("Quit Flow", on_quit or self.close)
        self._menu = menu

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and self._menu_button_rect().contains(event.position()):
            if self._menu is not None:
                self._menu.popup(event.globalPosition().toPoint())
            event.accept()
        elif event.button() == Qt.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()
        elif event.button() == Qt.RightButton:
            if self._menu is not None:
                self._menu.popup(event.globalPosition().toPoint())
            event.accept()

    def mouseMoveEvent(self, event):
        if event.buttons() & Qt.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()

    def enterEvent(self, event):
        self._hover = True
        self.update()
        event.accept()

    def leaveEvent(self, event):
        self._hover = False
        self.update()
        event.accept()

    def _on_tick(self):
        self.tick += 1
        if self.state == "listening":
            smoothed = self._levels[-1] * 0.35 + self._target_level * 0.65
            self._levels = self._levels[1:] + [smoothed]
        elif self.state in ("loading", "transcribing", "pasting"):
            self._levels = [
                0.05 + 0.22 * (math.sin(self.tick * 0.11 + i * 0.55) + 1) / 2
                for i, _ in enumerate(self._levels)
            ]
        else:
            return
        self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHints(
            QPainter.Antialiasing
            | QPainter.TextAntialiasing
            | QPainter.SmoothPixmapTransform
        )

        theme = _THEME[self.state]
        accent = theme["accent"]
        glow = theme["glow"]

        if self._hover:
            self._draw_hover_background(painter)
        self._draw_waveform(painter, accent, glow)
        if self._hover:
            self._draw_menu_dots(painter)

    def _menu_button_rect(self):
        return QRectF(self.W - 31, 7, 25, self.H - 14)

    def _draw_hover_background(self, painter):
        rect = QRectF(3, 7, self.W - 6, self.H - 14)
        path = QPainterPath()
        path.addRoundedRect(rect, 14, 14)
        painter.fillPath(path, QColor(6, 7, 8, 82))
        painter.setPen(QPen(QColor(255, 255, 255, 22), 1))
        painter.drawPath(path)

    def _draw_menu_dots(self, painter):
        rect = self._menu_button_rect()
        path = QPainterPath()
        path.addRoundedRect(rect, 10, 10)
        painter.fillPath(path, QColor(255, 255, 255, 14))
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(255, 255, 255, 150))
        cy = rect.center().y()
        for offset in (-5, 0, 5):
            painter.drawEllipse(QPoint(int(rect.center().x() + offset), int(cy)), 1.35, 1.35)

    def _draw_waveform(self, painter, accent, glow):
        baseline = self.H / 2
        start, end = self._line_bounds()
        width = end - start
        step = width / (len(self._levels) - 1)

        path = QPainterPath()
        for i, level in enumerate(self._levels):
            x = start + i * step
            amp = level * 11.0
            y = baseline + math.sin(self.tick * 0.10 + i * 0.46) * amp
            if i == 0:
                path.moveTo(x, y)
            else:
                path.lineTo(x, y)

        shadow_pen = QPen(QColor(0, 0, 0, 155), 9.5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        painter.setPen(shadow_pen)
        painter.drawPath(path)

        glow_pen = QPen(glow, 6.2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        painter.setPen(glow_pen)
        painter.drawPath(path)

        glass_pen = QPen(QColor(255, 255, 255, 58), 3.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        painter.setPen(glass_pen)
        painter.drawPath(path)

        line_pen = QPen(accent, 1.65, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        painter.setPen(line_pen)
        painter.drawPath(path)


class Overlay:
    def __init__(self, width=158, height=42):
        self.app = QApplication.instance() or QApplication(sys.argv[:1])
        self.widget = _OverlayWidget(width, height)
        self.root = _RootShim(self.widget)

        self._bridge = _Bridge()
        self._bridge.state_changed.connect(self.widget.set_state)
        self._bridge.current_changed.connect(self.widget.set_current)
        self._bridge.level_changed.connect(self.widget.set_level)

        self.widget.place_bottom_center()
        self.widget.show()

    def set_state(self, state):
        self._bridge.state_changed.emit(state)

    def set_menu(self, options, on_select, current=None, on_quit=None,
                 cleanup=None, on_cleanup_toggle=None,
                 learn_from_edits=None, on_learn_from_edits_toggle=None,
                 on_hotkey_capture=None):
        self.widget.build_menu(
            options, on_select, current=current, on_quit=on_quit,
            cleanup=cleanup, on_cleanup_toggle=on_cleanup_toggle,
            learn_from_edits=learn_from_edits,
            on_learn_from_edits_toggle=on_learn_from_edits_toggle,
            on_hotkey_capture=on_hotkey_capture,
        )

    def set_current(self, key):
        self._bridge.current_changed.emit(key)

    def set_hotkey(self, key, label):
        pass

    def set_level(self, level):
        self._bridge.level_changed.emit(float(level))

    def mainloop(self):
        self.app.exec()
