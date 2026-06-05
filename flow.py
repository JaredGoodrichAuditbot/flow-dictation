"""
Personal push-to-talk dictation for Windows.

Hold the hotkey (Right Ctrl by default), speak, release.
The audio is transcribed locally with Parakeet and pasted
wherever your text cursor is.

Runs on CPU - no GPU, no CUDA. Fully offline once the model is downloaded.

IMPORTANT: run this with *native Windows* Python, not WSL.
Global hotkeys, microphone capture and keystroke injection only
work from a real Windows process.
"""

import os
import re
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
from corrections import CorrectionStore, LearningSession

# ----------------------------- config ------------------------------------- #
HOTKEY = "right ctrl"     # default hold-to-record key
SAMPLE_RATE = 16000       # mic capture rate (16 kHz mono)
INPUT_DEVICE = None       # None = auto-detect mic; or set a sounddevice index/name
PASTE_OUTPUT = True       # True = clipboard + Ctrl+V; False = type it out
ADD_TRAILING_SPACE = True # append a space after each dictation
MIN_SECONDS = 0.3         # ignore accidental taps shorter than this
MIN_SPEECH_RMS = 0.006    # ignore near-silent holds before calling the model
HOTKEY_CAPTURE_SECONDS = 0.45
WAKE_WORD_ENABLED = True  # listen for "Jarvis" without holding the hotkey
WAKE_WORD = "jarvis"
WAKE_WORD_VARIANTS = ("jarvis", "javis", "jarves", "jervis")
WAKE_STOP_WORD = "over"
WAKE_STOP_WORD_VARIANTS = ("over", "ova", "ober", "overr")
WAKE_LISTEN_SECONDS = 2.0
WAKE_PROBE_PAUSE_SECONDS = 0.4
WAKE_COMMAND_CHECK_SECONDS = 0.8
WAKE_DETECT_WINDOW_SECONDS = 3.0
WAKE_STOP_GRACE_SECONDS = 0.5

# Speech model shown in the overlay's right-click menu.
# Each entry: key, menu label, onnx-asr model name.
MODELS = [
    ("parakeet", "Parakeet", "nemo-parakeet-tdt-0.6b-v2"),
]
_SPEC_BY_KEY = {k: {"label": l, "param": p} for (k, l, p) in MODELS}
SAFE_FALLBACK = "parakeet"
DEFAULT_MODEL = "parakeet"

# -------------------------------------------------------------------------- #


_KEY_ALIASES = {
    "control": "ctrl",
    "left control": "left ctrl",
    "right control": "right ctrl",
    "escape": "esc",
    "return": "enter",
    "win": "windows",
    "cmd": "windows",
}
_KEY_LABELS = {
    "ctrl": "Ctrl",
    "control": "Ctrl",
    "alt": "Alt",
    "shift": "Shift",
    "windows": "Windows",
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
    "right windows": "Right Windows",
    "left windows": "Left Windows",
}
_MODIFIER_ORDER = {"ctrl": 0, "alt": 1, "shift": 2, "windows": 3}


def _canonical_key_name(name):
    name = (name or "").strip().lower().replace("_", " ")
    while "  " in name:
        name = name.replace("  ", " ")
    return _KEY_ALIASES.get(name, name)


def _key_family(name):
    name = _canonical_key_name(name)
    families = {
        "ctrl": {"ctrl", "left ctrl", "right ctrl"},
        "alt": {"alt", "left alt", "right alt"},
        "shift": {"shift", "left shift", "right shift"},
        "windows": {"windows", "left windows", "right windows"},
    }
    for family, names in families.items():
        if name in names:
            return family
    return name


def _split_key_combo(name):
    return [
        _canonical_key_name(part)
        for part in (name or "").split("+")
        if _canonical_key_name(part)
    ]


def _combo_sort_key(name):
    family = _key_family(name)
    return (_MODIFIER_ORDER.get(family, 10), family, name)


def _canonical_key_combo(name_or_parts):
    parts = (
        list(name_or_parts)
        if isinstance(name_or_parts, (list, tuple, set))
        else _split_key_combo(name_or_parts)
    )
    unique = []
    seen = set()
    for part in sorted((_canonical_key_name(p) for p in parts), key=_combo_sort_key):
        if part and part not in seen:
            unique.append(part)
            seen.add(part)
    return "+".join(unique)


def _key_variants(name):
    family = _key_family(name)
    if family == "ctrl":
        return ["ctrl", "left ctrl", "right ctrl", "control",
                "left control", "right control"]
    if family == "alt":
        return ["alt", "left alt", "right alt"]
    if family == "shift":
        return ["shift", "left shift", "right shift"]
    if family == "windows":
        return ["windows", "left windows", "right windows", "win"]
    return [name]


def _key_label(name):
    name = _canonical_key_name(name)
    return _KEY_LABELS.get(name, name.title())


def normalize_binding(value):
    """Return a typed binding string. Bare saved values are legacy keyboard keys."""
    if not isinstance(value, str) or not value:
        return f"key:{HOTKEY}"
    if value.startswith("key:"):
        combo = _canonical_key_combo(value.split(":", 1)[1])
        return f"key:{combo or HOTKEY}"
    if value.startswith("mouse:"):
        return value
    combo = _canonical_key_combo(value)
    return f"key:{combo or HOTKEY}"


def binding_label(binding):
    """Return a readable label for keyboard keys and mouse buttons."""
    binding = normalize_binding(binding)
    kind, name = binding.split(":", 1)
    if kind == "mouse":
        mouse_aliases = {
            "left": "Left Mouse",
            "right": "Right Mouse",
            "middle": "Middle Mouse",
            "x": "Mouse Button 4",
            "x2": "Mouse Button 5",
        }
        return mouse_aliases.get(name, f"Mouse {name.replace('_', ' ').title()}")
    parts = _split_key_combo(name)
    if len(parts) > 1:
        return " + ".join(_key_label(part) for part in parts)
    return _key_label(parts[0] if parts else name)


def key_component_matches(name, event_name):
    name = _canonical_key_name(name)
    event_name = _canonical_key_name(event_name)
    if name == event_name:
        return True
    return _key_family(name) == _key_family(event_name)


def key_binding_pressed(binding):
    binding = normalize_binding(binding)
    kind, combo = binding.split(":", 1)
    if kind != "key":
        return False
    parts = _split_key_combo(combo)
    if not parts:
        return False
    for part in parts:
        if not any(keyboard.is_pressed(name) for name in _key_variants(part)):
            return False
    return True


def key_binding_matches(binding, event_name):
    binding = normalize_binding(binding)
    kind, combo = binding.split(":", 1)
    parts = _split_key_combo(combo)
    if kind != "key" or not event_name or not parts:
        return False
    if len(parts) == 1:
        return key_component_matches(parts[0], event_name)
    return any(key_component_matches(part, event_name) for part in parts)


def key_poll_names(binding):
    binding = normalize_binding(binding)
    kind, name = binding.split(":", 1)
    if kind != "key":
        return []
    return _split_key_combo(name)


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
        if self._stream is not None:
            self.stop()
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

    def snapshot(self, max_seconds=None):
        with self._lock:
            if not self._frames:
                return np.empty(0, dtype=np.float32)
            audio = np.concatenate(self._frames, axis=0).flatten()
        if max_seconds is not None:
            max_samples = int(max_seconds * self.sample_rate)
            if audio.size > max_samples:
                audio = audio[-max_samples:]
        return audio


class Engine:
    """Wraps a loaded speech model so callers don't care which engine it is."""

    def __init__(self, model):
        self.model = model

    def transcribe(self, audio):
        """Return text for a float32 mono 16 kHz waveform."""
        text = self.model.recognize(
            audio.astype(np.float32), sample_rate=SAMPLE_RATE
        )
        return (text or "").strip()


def load_model(model_key):
    """Download (first use) and load the Parakeet speech model."""
    spec = _SPEC_BY_KEY.get(model_key, _SPEC_BY_KEY[SAFE_FALLBACK])
    print(f"Loading '{spec['label']}' (downloads on first use)...")
    import onnx_asr
    # int8 keeps the download ~600 MB and stays fast on CPU.
    engine = Engine(onnx_asr.load_model(spec["param"], quantization="int8"))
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


def _word_tokens(text):
    return re.findall(r"[a-z]+", (text or "").lower())


def _edit_distance_at_most(left, right, limit):
    if abs(len(left) - len(right)) > limit:
        return False
    previous = list(range(len(right) + 1))
    for i, left_char in enumerate(left, 1):
        current = [i]
        row_min = i
        for j, right_char in enumerate(right, 1):
            cost = 0 if left_char == right_char else 1
            value = min(
                previous[j] + 1,
                current[j - 1] + 1,
                previous[j - 1] + cost,
            )
            current.append(value)
            row_min = min(row_min, value)
        if row_min > limit:
            return False
        previous = current
    return previous[-1] <= limit


def _sounds_like_wake_word(token):
    if token in WAKE_WORD_VARIANTS:
        return True
    if len(token) < 4 or len(token) > 8 or not token.startswith("j"):
        return False
    if not token.endswith(("vis", "ves", "vus", "viss")):
        return False
    return _edit_distance_at_most(token, WAKE_WORD, 2)


def _wake_word_heard(text):
    tokens = _word_tokens(text)
    for token in tokens:
        if _sounds_like_wake_word(token):
            return True
    for first, second in zip(tokens, tokens[1:]):
        if _sounds_like_wake_word(first + second):
            return True
    return False


def _sounds_like_stop_word(token):
    if token in WAKE_STOP_WORD_VARIANTS:
        return True
    if len(token) < 3 or len(token) > 6:
        return False
    return _edit_distance_at_most(token, WAKE_STOP_WORD, 1)


def _stop_word_heard(text):
    return any(_sounds_like_stop_word(token) for token in _word_tokens(text))


def _strip_wake_markers(text):
    """Remove the spoken wake and stop markers from a voice-command transcript."""
    text = text or ""
    tokens = _word_tokens(text)
    if tokens and _sounds_like_wake_word(tokens[0]):
        text = re.sub(r"^\s*[A-Za-z]+\b[\s,.:;!?-]*", "", text, count=1)
    elif len(tokens) >= 2 and _sounds_like_wake_word(tokens[0] + tokens[1]):
        text = re.sub(r"^\s*[A-Za-z]+\s+[A-Za-z]+\b[\s,.:;!?-]*", "",
                      text, count=1)
    while True:
        before = text
        words = "|".join(re.escape(word) for word in WAKE_STOP_WORD_VARIANTS)
        text = re.sub(rf"[\s,.:;!?-]*\b(?:{words})\b[\s,.:;!?-]*$",
                      "", text, flags=re.IGNORECASE)
        tokens = _word_tokens(text)
        if tokens and _sounds_like_stop_word(tokens[-1]):
            text = re.sub(r"[\s,.:;!?-]*[A-Za-z]+\b[\s,.:;!?-]*$", "", text)
        if text == before:
            break
    return text.strip()

def emit(text):
    """Send the transcribed text to the focused application."""
    if not text:
        return ""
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
    return text


def _safe_clipboard_read():
    try:
        return pyperclip.paste()
    except Exception:  # noqa: BLE001
        return None


def _show_binding_alert(label):
    def _show():
        try:
            if os.name == "nt":
                import ctypes
                ctypes.windll.user32.MessageBoxW(
                    None,
                    f"Push-to-talk set to {label}.",
                    "Flow",
                    0x40,
                )
                return
        except Exception:  # noqa: BLE001
            pass
        print(f"Push-to-talk set to {label}.")

    threading.Thread(target=_show, daemon=True).start()


def main():
    cfg = load_config()
    if cfg.get("model") not in _SPEC_BY_KEY:
        cfg["model"] = DEFAULT_MODEL
    cfg["hotkey"] = normalize_binding(cfg.get("hotkey"))

    overlay = Overlay()
    recorder = Recorder(SAMPLE_RATE, on_level=overlay.set_level)
    cleaner = TextCleaner()
    correction_store = CorrectionStore()
    ready = threading.Event()
    model_load_lock = threading.Lock()
    recording_lock = threading.RLock()
    capture_lock = threading.Lock()
    transcription_lock = threading.Lock()
    ctx = {"model": None, "recording": False, "started_at": 0.0,
           "model_key": cfg["model"], "binding": cfg["hotkey"],
           "capturing_hotkey": False, "learning_session": None,
           "processing": False, "wake_recording": False, "wake_probe": False,
           "wake_probe_cancelled": False,
           "hotkey_pressed": False, "capture_keys": set(),
           "capture_timer": None}
    shutdown = threading.Event()

    # (Re)load a model on a worker thread so the overlay can animate "Loading...".
    def _load(model_key):
        ready.clear()
        overlay.set_state("loading")
        try:
            with model_load_lock:
                ctx["model"] = load_model(model_key)
            ctx["model_key"] = model_key
        except Exception as exc:  # noqa: BLE001 - fall back to a safe model
            print(f"  ! failed to load '{model_key}': {exc}")
            if model_key != SAFE_FALLBACK:
                print(f"  falling back to '{SAFE_FALLBACK}'")
                try:
                    with model_load_lock:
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
              f"Right-click the line for settings.")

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
            threading.Thread(target=load_cleaner, daemon=True).start()

    def load_cleaner():
        with model_load_lock:
            cleaner.load()

    def finish_learning(expected_session=None):
        session = ctx.get("learning_session")
        if session is None:
            return
        if expected_session is not None and session is not expected_session:
            return
        ctx["learning_session"] = None
        pairs = session.finish()
        if pairs and correction_store.record_pairs(
            pairs, model=session.model, cleanup=session.cleanup
        ):
            learned = ", ".join(f"{p['source']} -> {p['target']}" for p in pairs)
            print(f"  learned correction: {learned}")

    def maybe_finish_expired_learning():
        session = ctx.get("learning_session")
        if session is not None and session.expired():
            finish_learning()

    def abandon_learning():
        session = ctx.get("learning_session")
        if session is not None:
            session.abandon()
            finish_learning()

    def start_learning(emitted_text):
        finish_learning()
        if not cfg.get("learn_from_edits") or not emitted_text:
            return
        session = LearningSession(
            emitted_text,
            model=ctx["model_key"],
            cleanup=bool(cfg.get("cleanup")),
        )
        ctx["learning_session"] = session
        timer = threading.Timer(
            session.window_seconds,
            lambda: finish_learning(expected_session=session),
        )
        timer.daemon = True
        timer.start()

    def toggle_learn_from_edits(enabled):
        cfg["learn_from_edits"] = bool(enabled)
        save_config(cfg)
        if not enabled:
            finish_learning()
        print(f"Learn from edits {'ON' if enabled else 'OFF'}.")

    def quit_flow():
        shutdown.set()
        finish_learning()
        overlay.root.destroy()

    def start_hotkey_capture():
        if ctx["recording"]:
            return
        with capture_lock:
            timer = ctx.get("capture_timer")
            if timer is not None:
                timer.cancel()
            ctx["capture_timer"] = None
            ctx["capture_keys"] = set()
            ctx["capturing_hotkey"] = True
        overlay.set_state("capturing")
        print("Press a key combination or mouse button to set push-to-talk.")

    def switch_binding(binding, alert=True):
        if ctx["recording"]:
            return
        binding = normalize_binding(binding)
        ctx["binding"] = binding
        ctx["hotkey_pressed"] = False
        cfg["hotkey"] = binding
        save_config(cfg)
        overlay.set_hotkey(binding, binding_label(binding))
        overlay.set_state("idle")
        label = binding_label(binding)
        print(f"Push-to-talk changed to {label}.")
        if alert:
            _show_binding_alert(label)

    def _schedule_key_capture_finish_locked():
        timer = ctx.get("capture_timer")
        if timer is not None:
            timer.cancel()
        timer = threading.Timer(HOTKEY_CAPTURE_SECONDS, finish_key_capture)
        timer.daemon = True
        ctx["capture_timer"] = timer
        timer.start()

    def finish_key_capture():
        with capture_lock:
            if not ctx["capturing_hotkey"]:
                return
            keys = _canonical_key_combo(ctx["capture_keys"])
            ctx["capture_keys"] = set()
            ctx["capture_timer"] = None
            ctx["capturing_hotkey"] = False
        if keys:
            switch_binding(f"key:{keys}")

    overlay.set_menu(
        options=[(k, lbl) for (k, lbl, _p) in MODELS],
        on_select=switch_model,
        current=cfg["model"],
        on_quit=quit_flow,
        cleanup=bool(cfg.get("cleanup")),
        on_cleanup_toggle=toggle_cleanup,
        learn_from_edits=bool(cfg.get("learn_from_edits")),
        on_learn_from_edits_toggle=toggle_learn_from_edits,
        on_hotkey_capture=start_hotkey_capture,
    )
    overlay.set_hotkey(ctx["binding"], binding_label(ctx["binding"]))
    threading.Thread(target=_load, args=(cfg["model"],), daemon=True).start()
    if cfg.get("cleanup"):
        threading.Thread(target=load_cleaner, daemon=True).start()

    def _process(audio, voice_command=False):
        ctx["processing"] = True
        overlay.set_state("transcribing")
        try:
            t0 = time.time()
            with transcription_lock:
                text = transcribe(ctx["model"], audio)
            dt = time.time() - t0
            if voice_command:
                text = _strip_wake_markers(text)
            if not text:
                print("  (no speech detected)")
                return
            print(f"  -> {text!r}  ({dt:.1f}s)")
            corrected = correction_store.apply(text)
            if corrected != text:
                print(f"  learned -> {corrected!r}")
                text = corrected
            if cfg.get("cleanup"):
                if not cleaner.ready:
                    overlay.set_state("loading")
                    load_cleaner()
                cleaned = cleaner.clean(text, corrections=correction_store.preferred_pairs())
                if cleaned != text:
                    print(f"  cleaned -> {cleaned!r}")
                text = cleaned
                corrected = correction_store.apply(text)
                if corrected != text:
                    print(f"  learned -> {corrected!r}")
                    text = corrected
            overlay.set_state("pasting")
            emitted = emit(text)
            time.sleep(0.12)
            start_learning(emitted)
        except Exception as exc:  # noqa: BLE001 - never leave the overlay stuck
            print(f"  ! processing failed: {exc}")
        finally:
            ctx["processing"] = False
            overlay.set_state("idle")

    def _hotkey_pressed():
        names = key_poll_names(ctx["binding"])
        if not names:
            return False
        try:
            return key_binding_pressed(ctx["binding"])
        except Exception as exc:  # noqa: BLE001
            print(f"  ! hotkey state check failed: {exc}")
            return bool(ctx.get("hotkey_pressed"))

    def start_recording(wake_recording=False):
        with recording_lock:
            if ctx["recording"]:
                return True
            if wake_recording and (ctx.get("hotkey_pressed") or _hotkey_pressed()):
                return False
            if ctx["wake_probe"]:
                ctx["wake_probe_cancelled"] = True
                try:
                    sd.stop()
                except Exception:  # noqa: BLE001
                    pass
                deadline = time.time() + 1.5
                while ctx["wake_probe"] and time.time() < deadline:
                    time.sleep(0.02)
                if ctx["wake_probe"]:
                    print("  ! recording delayed: wake probe still active")
                    return False
            finish_learning()
            print("\nrecording...", end="", flush=True)
            ctx["recording"] = True
            ctx["wake_recording"] = bool(wake_recording)
            ctx["started_at"] = time.time()
            try:
                overlay.set_level(0.0)
                recorder.start()
            except Exception as exc:  # noqa: BLE001 - mic problem, don't crash
                ctx["recording"] = False
                ctx["wake_recording"] = False
                ctx["started_at"] = 0.0
                print(f" mic error: {exc}")
                overlay.set_state("idle")
                return False
            overlay.set_state("listening")
            return True

    def stop_recording(process=True, voice_command=False):
        with recording_lock:
            if not ctx["recording"]:
                return np.empty(0, dtype=np.float32)
            ctx["recording"] = False
            ctx["wake_recording"] = False
            held = time.time() - ctx["started_at"]
            ctx["started_at"] = 0.0
            audio = recorder.stop()
        overlay.set_level(0.0)
        print(" done.", flush=True)
        if held < MIN_SECONDS or audio.size == 0:
            print("  (too short, ignored)")
            overlay.set_state("idle")
            return audio
        if audio_rms(audio) < MIN_SPEECH_RMS:
            print("  (silence, ignored)")
            overlay.set_state("idle")
            return audio
        if not process:
            return audio
        # Transcribe off the hook thread so the overlay stays responsive.
        threading.Thread(target=_process, args=(audio, voice_command), daemon=True).start()
        return audio

    def _record_probe(seconds):
        device = recorder._find_input_device()
        frames = int(seconds * SAMPLE_RATE)
        audio = sd.rec(frames, samplerate=SAMPLE_RATE, channels=1,
                       dtype="float32", device=device)
        sd.wait()
        return audio.flatten()

    def _wake_command_until_over():
        if ctx["recording"] or ctx["processing"] or _hotkey_pressed():
            return
        print(f"\n{WAKE_WORD.title()} heard. Say '{WAKE_STOP_WORD}' when done.")
        if not start_recording(wake_recording=True):
            return
        while ctx["recording"] and not shutdown.is_set():
            time.sleep(WAKE_COMMAND_CHECK_SECONDS)
            recent = recorder.snapshot(WAKE_DETECT_WINDOW_SECONDS)
            if recent.size == 0:
                continue
            try:
                with transcription_lock:
                    partial = transcribe(ctx["model"], recent)
            except Exception as exc:  # noqa: BLE001
                print(f"  ! wake command check failed: {exc}")
                continue
            if _stop_word_heard(partial):
                time.sleep(WAKE_STOP_GRACE_SECONDS)
                audio = stop_recording(process=False)
                if audio.size:
                    threading.Thread(
                        target=_process, args=(audio, True), daemon=True
                    ).start()
                return

    def wake_word_loop():
        if not cfg.get("wake_word", WAKE_WORD_ENABLED):
            return
        while not ready.is_set() and not shutdown.is_set():
            time.sleep(0.2)
        if shutdown.is_set():
            return
        print(f"Wake word ON. Say '{WAKE_WORD.title()}' to start, "
              f"then '{WAKE_STOP_WORD}' to finish.")
        while not shutdown.is_set():
            if (not ready.is_set() or ctx["recording"] or ctx["processing"]
                    or ctx["capturing_hotkey"]):
                time.sleep(0.2)
                continue
            if _hotkey_pressed():
                ctx["hotkey_pressed"] = True
                time.sleep(0.05)
                continue
            try:
                ctx["wake_probe"] = True
                ctx["wake_probe_cancelled"] = False
                audio = _record_probe(WAKE_LISTEN_SECONDS)
                cancelled = ctx["wake_probe_cancelled"]
                ctx["wake_probe"] = False
                if (cancelled or shutdown.is_set() or ctx["recording"]
                        or ctx["processing"] or _hotkey_pressed()):
                    continue
                with transcription_lock:
                    heard = transcribe(ctx["model"], audio)
                if _wake_word_heard(heard):
                    _wake_command_until_over()
                time.sleep(WAKE_PROBE_PAUSE_SECONDS)
            except Exception as exc:  # noqa: BLE001
                ctx["wake_probe"] = False
                if ctx["wake_probe_cancelled"]:
                    continue
                print(f"  ! wake listener failed: {exc}")
                time.sleep(1.0)

    def hotkey_poll_loop():
        last_pressed = False
        last_names = []
        while not shutdown.is_set():
            names = key_poll_names(ctx["binding"])
            if names != last_names:
                last_names = names
                print(f"Hotkey poll ON for {binding_label(ctx['binding'])}: "
                      f"{' + '.join(names) if names else 'none'}.")
            if not names or ctx["capturing_hotkey"] or ctx["wake_recording"]:
                ctx["hotkey_pressed"] = False
                last_pressed = False
                time.sleep(0.05)
                continue
            try:
                pressed = key_binding_pressed(ctx["binding"])
            except Exception as exc:  # noqa: BLE001
                pressed = False
                print(f"  ! hotkey poll failed for {binding_label(ctx['binding'])}: {exc}")
                time.sleep(0.25)
            ctx["hotkey_pressed"] = pressed
            if pressed and not ctx["recording"]:
                if ready.is_set():
                    if not last_pressed:
                        print(f"hotkey down ({binding_label(ctx['binding'])})")
                    started = start_recording()
                    if not started:
                        last_pressed = False
                        time.sleep(0.05)
                        continue
            elif not pressed and last_pressed and ctx["recording"] and not ctx["wake_recording"]:
                print(f"hotkey up ({binding_label(ctx['binding'])})")
                stop_recording()
            last_pressed = pressed
            time.sleep(0.02)

    def on_key_event(event):
        maybe_finish_expired_learning()
        if ctx["capturing_hotkey"]:
            if event.event_type == "down":
                key_name = _canonical_key_name(event.name)
                if key_name:
                    with capture_lock:
                        ctx["capture_keys"].add(key_name)
                        _schedule_key_capture_finish_locked()
            return
        session = ctx.get("learning_session")
        if session is not None and event.event_type == "down":
            if keyboard.is_pressed("ctrl") and event.name == "v":
                session.handle_paste(_safe_clipboard_read())
            elif keyboard.is_pressed("ctrl") or keyboard.is_pressed("alt"):
                abandon_learning()
            else:
                session.handle_key(event.name, shifted=keyboard.is_pressed("shift"))
                if session.abandoned:
                    finish_learning()
        if ctx["wake_recording"]:
            return
        if key_poll_names(ctx["binding"]):
            return
        if not key_binding_matches(ctx["binding"], event.name) or not ready.is_set():
            return
        if event.event_type == "down" and not ctx["recording"]:
            start_recording()
        elif event.event_type == "up" and ctx["recording"]:
            stop_recording()

    def on_mouse_event(event):
        maybe_finish_expired_learning()
        if not hasattr(event, "button") or not hasattr(event, "event_type"):
            return
        binding = f"mouse:{event.button}"
        if ctx["capturing_hotkey"]:
            if event.event_type == "down":
                with capture_lock:
                    if ctx["capture_keys"]:
                        return
                    timer = ctx.get("capture_timer")
                    if timer is not None:
                        timer.cancel()
                    ctx["capture_timer"] = None
                    ctx["capturing_hotkey"] = False
                switch_binding(binding)
            return
        if ctx.get("learning_session") is not None and event.event_type == "down":
            if ctx["binding"] != binding:
                abandon_learning()
                return
        if ctx["wake_recording"]:
            return
        if ctx["binding"] != binding or not ready.is_set():
            return
        if event.event_type == "down" and not ctx["recording"]:
            start_recording()
        elif event.event_type == "up" and ctx["recording"]:
            stop_recording()

    keyboard.hook(on_key_event)
    mouse.hook(on_mouse_event)
    threading.Thread(target=hotkey_poll_loop, daemon=True).start()
    threading.Thread(target=wake_word_loop, daemon=True).start()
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
