# Flow — push-to-talk dictation for Windows

Hold a key, speak, release — your words are transcribed locally and typed
wherever your cursor is. Works in any app (Notepad, browser, Slack, VS Code, …).

- **Push-to-talk:** hold **Right Ctrl** by default, speak, release. Text pastes at the cursor.
- **On-device & private:** transcription runs locally with
  NVIDIA Parakeet via [onnx-asr](https://github.com/istupakov/onnx-asr). Fully offline after the
  first model download. No cloud, no API keys.
- **CPU only:** no GPU or CUDA required — runs on any Windows PC.
- **Floating status pill:** a small always-on-top indicator shows
  *Listening / Transcribing*, and lets you change settings or quit.

> Built to run as a normal installed Windows app, and small enough to share with
> friends.

---

## Install (end users)

1. Download **`FlowSetup.exe`** (from the
   [Releases](../../releases) page, or build it yourself — see below).
2. Double-click it. If Windows SmartScreen warns about an *unknown publisher*,
   click **More info → Run anyway** (the app is unsigned — normal for a free tool).
3. Approve the admin prompt (needed so the global Right-Ctrl hotkey works in
   every app).
4. In the wizard, optionally tick **desktop shortcut** and **run at startup**,
   then **Install**.

That's it — Flow installs like any Windows app (Start Menu entry, optional
desktop icon, and an uninstaller in *Add/Remove Programs*).

### Using it

- Click into any text box, **hold Right Ctrl** by default, speak, then **release**. The
  text appears at your cursor.
- **Right-click the floating pill** to set a
  push-to-talk key combination or mouse button by pressing it, toggle text cleanup, toggle
  edit learning, or quit.
- First launch downloads the model once (then it works offline).

---

## Model

Flow uses one speech model: NVIDIA
[Parakeet TDT 0.6B v2](https://huggingface.co/nvidia/parakeet-tdt-0.6b-v2), run via
[onnx-asr](https://github.com/istupakov/onnx-asr) (no PyTorch/NeMo). It runs
locally on CPU, adds automatic punctuation/capitalization, and downloads once on
first launch (~600 MB, int8).

Your selection is saved to `%LOCALAPPDATA%\Flow\config.json`.

## Text cleanup (grammar)

Right-click the pill → tick **Clean up text (grammar)** to polish each dictation
before it's pasted. A small local LLM (Qwen2.5-0.5B-Instruct, ~491 MB, runs on
CPU via [llama-cpp-python](https://github.com/abetlen/llama-cpp-python)):

- fixes grammar, spelling, capitalization and punctuation
- removes filler words ("um", "uh", "like") and false starts
- keeps your meaning and wording — it never answers or adds content

Off by default. When enabled, it downloads the model once, then adds ~1-2 s per
dictation. Fully offline.

## Learn from edits

Right-click the pill and tick **Learn from edits** to let Flow remember immediate
corrections you make after dictated text is pasted. This is opt-in and local
only: learned pairs are stored in `%LOCALAPPDATA%\Flow\corrections.json`.

Flow watches supported keystrokes for about 20 seconds after output. If it can
confidently infer a word or phrase correction, it records only that replacement
pair and timestamps, not surrounding document content. Confirmed corrections are
applied to future dictations, and text cleanup receives them as preferred
spellings/phrases when cleanup is enabled.

---

## Build it yourself

PyInstaller can only build a Windows `.exe` **on Windows**, so do this on a
Windows machine (Python is installed automatically if missing).

```cmd
git clone git@github.com:kushagraagent47/flow-dictation.git C:\flow
cd /d C:\flow
MAKE_INSTALLER.bat
```

`MAKE_INSTALLER.bat` does everything end to end:

1. Installs Python 3.12 if you don't have a compatible version.
2. Builds the app into `dist\flow\flow.exe` (PyInstaller).
3. Installs [Inno Setup](https://jrsoftware.org/isdl.php) if needed.
4. Compiles the installer to **`Output\FlowSetup.exe`**.

### Other scripts

| Script               | What it does                                            |
|----------------------|---------------------------------------------------------|
| `RUN.bat`            | Run from source (sets up a venv) — fastest way to test. |
| `build.bat`          | Build just `dist\flow\flow.exe` (no installer).         |
| `MAKE_INSTALLER.bat` | Build the app **and** the `FlowSetup.exe` installer.    |

---

## Configuration

Edit the config block near the top of [`flow.py`](flow.py):

| Setting              | Description                                             |
|----------------------|--------------------------------------------------------|
| `HOTKEY`             | Default push-to-talk key if no saved setting exists.   |
| `PASTE_OUTPUT`       | `True` = paste via clipboard; `False` = type keystrokes. |
| `ADD_TRAILING_SPACE` | Append a space after each dictation.                   |
| `DEFAULT_MODEL`      | Speech model key. Currently only `"parakeet"`.         |

Runtime choices for model, hotkey, and text cleanup are saved to
`%LOCALAPPDATA%\Flow\config.json`.

---

## How it works

```
Right Ctrl held ──► mic capture (sounddevice) ──► Parakeet transcribe
                                                        │
   paste at cursor ◄── clipboard + Ctrl+V (keyboard) ◄──┘
```

- [`flow.py`](flow.py) — app logic: hotkey, recording, transcription, output.
- [`overlay.py`](overlay.py) — the animated floating status pill (tkinter).
- [`config.py`](config.py) — persistent settings.
- [`flow.spec`](flow.spec) — PyInstaller bundle definition.
- [`installer.iss`](installer.iss) — Inno Setup installer definition.

---

## Requirements

- **Run:** Windows 10/11 (64-bit). Nothing else — the installer is self-contained.
- **Build/dev:** Windows + Python 3.10–3.12 (the scripts install 3.12 for you if
  needed). See [`requirements.txt`](requirements.txt).

> Note: must run as a native Windows process (not WSL) — global hotkeys, mic, and
> keystroke injection don't work from WSL.

---

## Troubleshooting

- **App won't start / closes immediately** — check the log at
  `%LOCALAPPDATA%\Flow\flow.log`.
- **No text appears when dictating** — run the app as **Administrator** (keystroke
  injection into elevated windows needs it).
- **Wrong microphone** — set your default input device in Windows Sound settings.

---

## License

[MIT](LICENSE).
