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
import mouse
import pyperclip

from overlay import Overlay
from config import load_config, save_config
from cleaner import TextCleaner

# ----------------------------- config ------------------------------------- #
HOTKEY = "right ctrl"     # default hold-to-record key
LANGUAGE = "en"           # Moonshine language code (en, es, ja, ko, zh, ...)
SAMPLE_RATE = 16000       # mic capture rate (16 kHz mono)
INPUT_DEVICE = None       # None = auto-detect mic; or set a sounddevice index/name
PASTE_OUTPUT = True       # True = clipboard + Ctrl+V; False = type it out
ADD_TRAILING_SPACE = True # append a space after each dictation
MIN_SECONDS = 0.3         # ignore accidental taps shorter than this
MIN_SPEECH_RMS = 0.006    # ignore near-silent holds before calling the model

# Selectable models, shown in the overlay's right-click menu. Two engines:
#   moonshine -> Moonshine ModelArch int (tiny/base/small/medium)
#   parakeet  -> onnx-asr model name (NVIDIA Parakeet, most accurate; punctuated)
# Each entry: key, menu label, engine, engine-specific parameter.
MODELS = [
    ("tiny",     "Moonshine Tiny  -  fastest",   "moonshine", 0),
    ("base",     "Moonshine Base",               "moonshine", 1),
    ("small",    "Moonshine Small",              "moonshine", 4),
    ("medium",   "Moonshine Medium",             "moonshine", 5),
    ("parakeet", "Parakeet  -  most accurate",   "parakeet",  "nemo-parakeet-tdt-0.6b-v2"),
]
_SPEC_BY_KEY = {k: {"label": l, "engine": e, "param": p} for (k, l, e, p) in MODELS}
SAFE_FALLBACK = "base"    # always-available light model if a choice fails to load
DEFAULT_MODEL = "parakeet"  # most accurate out of the box; pick a faster one in the menu

# -------------------------------------------------------------------------- #


def normalize_binding(value):
    """Return a typed binding string. Bare saved values are legacy keyboard keys."""
    if not isinstance(value, str) or not value:
        return f"key:{HOTKEY}"
    if value.startswith(("key:", "mouse:")):
        return value
    return f"key:{value}"


def binding_label(binding):
    """Return a readable label for keyboard keys and mouse buttons."""
    binding = normalize_binding(binding)
    kind, name = binding.split(":", 1)
    aliases = {
        "ctrl": "Ctrl",
        "alt": "Alt",
        "shift": "Shift",
        "esc": "Esc",
        "space": "Space",
        "enter": "Enter",
        "tab": "Tab",
        "backspace": "Backspace",
        "caps lock": "Caps Lock",
        "right ctrl": "Right Ctrl",
        "left ctrl": "Left Ctrl",
        "right alt": "Right Alt",
        "left alt": "Left Alt",
        "right shift": "Right Shift",
        "left shift": "Left Shift",
    }
    if kind == "mouse":
        mouse_aliases = {
            "left": "Left Mouse",
            "right": "Right Mouse",
            "middle": "Middle Mouse",
            "x": "Mouse Button 4",
            "x2": "Mouse Button 5",
        }
        return mouse_aliases.get(name, f"Mouse {name.replace('_', ' ').title()}")
    return aliases.get(name, name.replace("_", " ").title())


class Recorder:
    """Captures microphone audio while the hotkey is held."""

    def __init__(self, sample_rate, on_level=None):
        self.sample_rate = sample_rate
        self.on_level = on_level
        self._frames = []
        self._stream = None
        self._lock = threading.Lock()

    def _callback(self, indata, frames, time_info, status):
        if status:
            print(f"[audio] {status}", file=sys.stderr)
        with self._lock:
            self._frames.append(indata.copy())
        if self.on_level is not None:
            try:
                rms = float(np.sqrt(np.mean(indata * indata)))
                self.on_level(min(1.0, rms * 18.0))
            except Exception:  # noqa: BLE001 - never break the audio callback
                pass

    def _find_input_device(self):
        """Return a usable input device index, or None for sounddevice default.

        Windows sometimes reports the default input device as -1 (no default
        set), which makes sd.InputStream fail with 'Error querying device -1'.
        In that case, scan for the first device that has input channels.
        """
        if INPUT_DEVICE is not None:
            return INPUT_DEVICE
        try:
            default = sd.default.device
            idx = default[0] if isinstance(default, (list, tuple)) else default
            if idx is not None and idx >= 0:
                if sd.query_devices(idx).get("max_input_channels", 0) > 0:
                    return idx
        except Exception:  # noqa: BLE001
            pass
        try:
            for i, dev in enumerate(sd.query_devices()):
                if dev.get("max_input_channels", 0) > 0:
                    return i
        except Exception:  # noqa: BLE001
            pass
        return None

    def start(self):
        with self._lock:
            self._frames = []
        self._stream = sd.InputStream(
            samplerate=self.sample_rate,
            channels=1,
            dtype="float32",
            device=self._find_input_device(),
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


class Engine:
    """Wraps a loaded speech model so callers don't care which engine it is."""

    def __init__(self, kind, model):
        self.kind = kind
        self.model = model

    def transcribe(self, audio):
        """Return text for a float32 mono 16 kHz waveform."""
        if self.kind == "moonshine":
            # Moonshine's offline API expects a plain list of float samples.
            samples = audio.astype(np.float32).tolist()
            transcript = self.model.transcribe_without_streaming(
                samples, sample_rate=SAMPLE_RATE, flags=0
            )
            return " ".join(line.text for line in transcript.lines).strip()
        # parakeet / onnx-asr: numpy float32 in, punctuated string out
        text = self.model.recognize(
            audio.astype(np.float32), sample_rate=SAMPLE_RATE
        )
        return (text or "").strip()


def load_model(model_key):
    """Download (first use) and load the chosen model, whichever engine it uses."""
    spec = _SPEC_BY_KEY.get(model_key, _SPEC_BY_KEY[SAFE_FALLBACK])
    print(f"Loading '{spec['label']}' (downloads on first use)...")
    if spec["engine"] == "moonshine":
        from moonshine_voice import Transcriber, get_model_for_language
        model_path, model_arch = get_model_for_language(LANGUAGE, spec["param"])
        engine = Engine("moonshine", Transcriber(model_path=model_path,
                                                 model_arch=model_arch))
    else:  # parakeet via onnx-asr
        import onnx_asr
        # int8 keeps the download ~600 MB and stays fast on CPU.
        engine = Engine("parakeet",
                        onnx_asr.load_model(spec["param"], quantization="int8"))
    print("Model ready.")
    return engine


def transcribe(engine, audio):
    """Return text for a float32 mono waveform using the loaded engine."""
    return engine.transcribe(audio)


def audio_rms(audio):
    """Return a simple RMS level for a captured float32 waveform."""
    if audio.size == 0:
        return 0.0
    return float(np.sqrt(np.mean(audio * audio)))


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
    if cfg.get("model") not in _SPEC_BY_KEY:
        cfg["model"] = DEFAULT_MODEL
    cfg["hotkey"] = normalize_binding(cfg.get("hotkey"))

    overlay = Overlay()
    recorder = Recorder(SAMPLE_RATE, on_level=overlay.set_level)
    cleaner = TextCleaner()
    ready = threading.Event()
    ctx = {"model": None, "recording": False, "started_at": 0.0,
           "model_key": cfg["model"], "binding": cfg["hotkey"],
           "capturing_hotkey": False}

    # (Re)load a model on a worker thread so the overlay can animate "Loading...".
    def _load(model_key):
        ready.clear()
        overlay.set_state("loading")
        try:
            ctx["model"] = load_model(model_key)
            ctx["model_key"] = model_key
        except Exception as exc:  # noqa: BLE001 - fall back to a safe model
            print(f"  ! failed to load '{model_key}': {exc}")
            if model_key != SAFE_FALLBACK:
                print(f"  falling back to '{SAFE_FALLBACK}'")
                try:
                    ctx["model"] = load_model(SAFE_FALLBACK)
                    ctx["model_key"] = SAFE_FALLBACK
                    cfg["model"] = SAFE_FALLBACK
                    save_config(cfg)
                except Exception as exc2:  # noqa: BLE001
                    print(f"  ! fallback also failed: {exc2}")
        overlay.set_current(ctx["model_key"])
        ready.set()
        overlay.set_state("idle")
        print(f"\nReady [{ctx['model_key']}]. Hold [{binding_label(ctx['binding'])}] to dictate. "
              f"Right-click the line to change model.")

    def switch_model(model_key):
        if model_key == ctx["model_key"] and ready.is_set():
            return
        cfg["model"] = model_key
        save_config(cfg)
        threading.Thread(target=_load, args=(model_key,), daemon=True).start()

    def toggle_cleanup(enabled):
        cfg["cleanup"] = bool(enabled)
        save_config(cfg)
        print(f"Text cleanup {'ON' if enabled else 'OFF'}.")
        if enabled and not cleaner.ready:
            # Preload in the background so the first dictation isn't slow.
            threading.Thread(target=cleaner.load, daemon=True).start()

    def start_hotkey_capture():
        if ctx["recording"]:
            return
        ctx["capturing_hotkey"] = True
        overlay.set_state("capturing")
        print("Press any single key or mouse button to set it as push-to-talk.")

    def switch_binding(binding):
        if ctx["recording"]:
            return
        binding = normalize_binding(binding)
        ctx["binding"] = binding
        cfg["hotkey"] = binding
        save_config(cfg)
        overlay.set_hotkey(binding, binding_label(binding))
        overlay.set_state("idle")
        print(f"Push-to-talk changed to {binding_label(binding)}.")

    overlay.set_menu(
        options=[(k, lbl) for (k, lbl, _e, _p) in MODELS],
        on_select=switch_model,
        current=cfg["model"],
        on_quit=lambda: overlay.root.destroy(),
        cleanup=bool(cfg.get("cleanup")),
        on_cleanup_toggle=toggle_cleanup,
        on_hotkey_capture=start_hotkey_capture,
    )
    overlay.set_hotkey(ctx["binding"], binding_label(ctx["binding"]))
    threading.Thread(target=_load, args=(cfg["model"],), daemon=True).start()
    if cfg.get("cleanup"):
        threading.Thread(target=cleaner.load, daemon=True).start()

    def _process(audio):
        overlay.set_state("transcribing")
        try:
            t0 = time.time()
            text = transcribe(ctx["model"], audio)
            dt = time.time() - t0
            if not text:
                print("  (no speech detected)")
                return
            print(f"  → {text!r}  ({dt:.1f}s)")
            if cfg.get("cleanup"):
                if not cleaner.ready:
                    overlay.set_state("loading")
                cleaned = cleaner.clean(text)
                if cleaned != text:
                    print(f"  ✎ {cleaned!r}")
                text = cleaned
            emit(text)
        except Exception as exc:  # noqa: BLE001 - never leave the overlay stuck
            print(f"  ! processing failed: {exc}")
        finally:
            overlay.set_state("idle")

    def start_recording():
        if ctx["recording"]:
            return
        print("\n● recording...", end="", flush=True)
        try:
            overlay.set_level(0.0)
            recorder.start()
        except Exception as exc:  # noqa: BLE001 - mic problem, don't crash
            print(f" mic error: {exc}")
            overlay.set_state("idle")
            return
        ctx["recording"] = True
        ctx["started_at"] = time.time()
        overlay.set_state("listening")

    def stop_recording():
        if not ctx["recording"]:
            return
        ctx["recording"] = False
        held = time.time() - ctx["started_at"]
        audio = recorder.stop()
        overlay.set_level(0.0)
        print(" done.", flush=True)
        if held < MIN_SECONDS or audio.size == 0:
            print("  (too short, ignored)")
            overlay.set_state("idle")
            return
        if audio_rms(audio) < MIN_SPEECH_RMS:
            print("  (silence, ignored)")
            overlay.set_state("idle")
            return
        # Transcribe off the hook thread so the overlay stays responsive.
        threading.Thread(target=_process, args=(audio,), daemon=True).start()

    def on_key_event(event):
        if ctx["capturing_hotkey"]:
            if event.event_type == "down":
                ctx["capturing_hotkey"] = False
                switch_binding(f"key:{event.name}")
            return
        if ctx["binding"] != f"key:{event.name}" or not ready.is_set():
            return
        if event.event_type == "down" and not ctx["recording"]:
            start_recording()
        elif event.event_type == "up" and ctx["recording"]:
            stop_recording()

    def on_mouse_event(event):
        if not hasattr(event, "button") or not hasattr(event, "event_type"):
            return
        binding = f"mouse:{event.button}"
        if ctx["capturing_hotkey"]:
            if event.event_type == "down":
                ctx["capturing_hotkey"] = False
                switch_binding(binding)
            return
        if ctx["binding"] != binding or not ready.is_set():
            return
        if event.event_type == "down" and not ctx["recording"]:
            start_recording()
        elif event.event_type == "up" and ctx["recording"]:
            stop_recording()

    keyboard.hook(on_key_event)
    mouse.hook(on_mouse_event)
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
