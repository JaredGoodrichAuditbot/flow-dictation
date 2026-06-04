"""
Personal push-to-talk dictation for Windows.

Hold the hotkey (Right Ctrl by default), speak, release.
The audio is transcribed locally with Moonshine and pasted
wherever your text cursor is.

Runs on CPU - no GPU, no CUDA. Fully offline once the model is downloaded.

IMPORTANT: run this with *native Windows* Python, not WSL.
Global hotkeys, microphone capture and keystroke injection only
work from a real Windows process.
"""

import os
import sys
import time
import threading


def _ensure_streams():
    """Windowed (no-console) frozen builds have sys.stdout/stderr = None, so any
    print() would crash. Redirect them to the log file before anything prints."""
    if sys.stdout is not None and sys.stderr is not None:
        return
    try:
        base = (os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
                or os.path.expanduser("~"))
        folder = os.path.join(base, "Flow")
        os.makedirs(folder, exist_ok=True)
        stream = open(os.path.join(folder, "flow.log"), "a",
                      encoding="utf-8", buffering=1)
    except Exception:  # noqa: BLE001
        stream = open(os.devnull, "w")
    if sys.stdout is None:
        sys.stdout = stream
    if sys.stderr is None:
        sys.stderr = stream


_ensure_streams()

import numpy as np
import sounddevice as sd
import keyboard
import pyperclip
from moonshine_voice import Transcriber, get_model_for_language

from overlay import Overlay
from config import load_config, save_config

# ----------------------------- config ------------------------------------- #
HOTKEY = "right ctrl"     # hold this to record
LANGUAGE = "en"           # Moonshine language code (en, es, ja, ko, zh, ...)
SAMPLE_RATE = 16000       # mic capture rate; Moonshine resamples internally
PASTE_OUTPUT = True       # True = clipboard + Ctrl+V; False = type it out
ADD_TRAILING_SPACE = True # append a space after each dictation
MIN_SECONDS = 0.3         # ignore accidental taps shorter than this

# Selectable models (English). Each: key, menu label, Moonshine ModelArch int.
# Picked at runtime via the pill's right-click menu; saved to config.
MODELS = [
    ("tiny",   "Tiny  -  fastest",          0),
    ("base",   "Base  -  balanced",         1),
    ("small",  "Small  -  more accurate",   4),
    ("medium", "Medium  -  most accurate",  5),
]
_ARCH_BY_KEY = {k: a for (k, _l, a) in MODELS}
_LABEL_BY_KEY = {k: l for (k, l, _a) in MODELS}
DEFAULT_MODEL = "medium"  # most accurate out of the box; pick a faster one in the menu
# -------------------------------------------------------------------------- #


class Recorder:
    """Captures microphone audio while the hotkey is held."""

    def __init__(self, sample_rate):
        self.sample_rate = sample_rate
        self._frames = []
        self._stream = None
        self._lock = threading.Lock()

    def _callback(self, indata, frames, time_info, status):
        if status:
            print(f"[audio] {status}", file=sys.stderr)
        with self._lock:
            self._frames.append(indata.copy())

    def start(self):
        with self._lock:
            self._frames = []
        self._stream = sd.InputStream(
            samplerate=self.sample_rate,
            channels=1,
            dtype="float32",
            callback=self._callback,
        )
        self._stream.start()

    def stop(self):
        if self._stream is None:
            return np.empty(0, dtype=np.float32)
        self._stream.stop()
        self._stream.close()
        self._stream = None
        with self._lock:
            if not self._frames:
                return np.empty(0, dtype=np.float32)
            return np.concatenate(self._frames, axis=0).flatten()


def load_model(model_key):
    """Download (first use) and load the chosen Moonshine model."""
    arch = _ARCH_BY_KEY.get(model_key, _ARCH_BY_KEY[DEFAULT_MODEL])
    label = _LABEL_BY_KEY.get(model_key, model_key).split("  -  ")[0]
    print(f"Loading Moonshine '{label}' model for '{LANGUAGE}' "
          f"(downloads on first use)...")
    model_path, model_arch = get_model_for_language(LANGUAGE, arch)
    transcriber = Transcriber(model_path=model_path, model_arch=model_arch)
    print("Model ready.")
    return transcriber


def transcribe(model, audio):
    """Return text for a float32 mono waveform using Moonshine."""
    # Moonshine's offline API expects a plain list of float samples.
    samples = audio.astype(np.float32).tolist()
    transcript = model.transcribe_without_streaming(
        samples, sample_rate=SAMPLE_RATE, flags=0
    )
    text = " ".join(line.text for line in transcript.lines).strip()
    return text


def emit(text):
    """Send the transcribed text to the focused application."""
    if not text:
        return
    if ADD_TRAILING_SPACE:
        text += " "
    if PASTE_OUTPUT:
        previous = _safe_clipboard_read()
        pyperclip.copy(text)
        keyboard.send("ctrl+v")
        # restore the user's old clipboard after the paste lands
        time.sleep(0.15)
        if previous is not None:
            pyperclip.copy(previous)
    else:
        keyboard.write(text, delay=0.005)


def _safe_clipboard_read():
    try:
        return pyperclip.paste()
    except Exception:  # noqa: BLE001
        return None


def main():
    cfg = load_config()
    if cfg.get("model") not in _ARCH_BY_KEY:
        cfg["model"] = DEFAULT_MODEL

    overlay = Overlay()
    recorder = Recorder(SAMPLE_RATE)
    ready = threading.Event()
    ctx = {"model": None, "recording": False, "started_at": 0.0,
           "model_key": cfg["model"]}

    # (Re)load a model on a worker thread so the overlay can animate "Loading...".
    def _load(model_key):
        ready.clear()
        overlay.set_state("loading")
        try:
            ctx["model"] = load_model(model_key)
            ctx["model_key"] = model_key
        except Exception as exc:  # noqa: BLE001 - fall back to a safe model
            print(f"  ! failed to load '{model_key}': {exc}")
            if model_key != DEFAULT_MODEL:
                print(f"  falling back to '{DEFAULT_MODEL}'")
                ctx["model"] = load_model(DEFAULT_MODEL)
                ctx["model_key"] = DEFAULT_MODEL
                cfg["model"] = DEFAULT_MODEL
                save_config(cfg)
        overlay.set_current(ctx["model_key"])
        ready.set()
        overlay.set_state("idle")
        print(f"\nReady [{ctx['model_key']}]. Hold [{HOTKEY}] to dictate. "
              f"Right-click the pill to change model.")

    def switch_model(model_key):
        if model_key == ctx["model_key"] and ready.is_set():
            return
        cfg["model"] = model_key
        save_config(cfg)
        threading.Thread(target=_load, args=(model_key,), daemon=True).start()

    overlay.set_menu(
        options=[(k, lbl) for (k, lbl, _a) in MODELS],
        on_select=switch_model,
        current=cfg["model"],
        on_quit=lambda: overlay.root.destroy(),
    )
    threading.Thread(target=_load, args=(cfg["model"],), daemon=True).start()

    def _process(audio):
        overlay.set_state("transcribing")
        try:
            t0 = time.time()
            text = transcribe(ctx["model"], audio)
            dt = time.time() - t0
            if text:
                print(f"  → {text!r}  ({dt:.1f}s)")
                emit(text)
            else:
                print("  (no speech detected)")
        except Exception as exc:  # noqa: BLE001 - never leave the pill stuck
            print(f"  ! transcription failed: {exc}")
        finally:
            overlay.set_state("idle")

    def on_event(event):
        if event.name != HOTKEY or not ready.is_set():
            return
        if event.event_type == "down" and not ctx["recording"]:
            ctx["recording"] = True
            ctx["started_at"] = time.time()
            print("\n● recording...", end="", flush=True)
            overlay.set_state("listening")
            recorder.start()
        elif event.event_type == "up" and ctx["recording"]:
            ctx["recording"] = False
            held = time.time() - ctx["started_at"]
            audio = recorder.stop()
            print(" done.", flush=True)
            if held < MIN_SECONDS or audio.size == 0:
                print("  (too short, ignored)")
                overlay.set_state("idle")
                return
            # Transcribe off the hotkey thread so the overlay stays responsive.
            threading.Thread(target=_process, args=(audio,), daemon=True).start()

    keyboard.hook(on_event)
    overlay.mainloop()  # blocks on the main thread; Ctrl+C exits


def _report_crash(text):
    """Write a crash to a log file and pop up a dialog (for windowed mode)."""
    log_path = None
    try:
        from config import _config_dir
        log_path = os.path.join(_config_dir(), "flow.log")
        with open(log_path, "a", encoding="utf-8") as f:
            f.write(text + "\n")
    except Exception:  # noqa: BLE001
        pass
    sys.stderr.write(text + "\n")
    try:
        import tkinter as tk
        from tkinter import messagebox
        root = tk.Tk()
        root.withdraw()
        messagebox.showerror(
            "Flow crashed",
            f"{text}\n\n" + (f"Saved to {log_path}" if log_path else ""),
        )
        root.destroy()
    except Exception:  # noqa: BLE001
        pass


if __name__ == "__main__":
    import traceback
    try:
        main()
    except KeyboardInterrupt:
        print("\nBye.")
    except Exception:  # noqa: BLE001 - log + show, don't vanish
        _report_crash(traceback.format_exc())
        try:
            input("Press Enter to close...")
        except Exception:  # noqa: BLE001
            pass
