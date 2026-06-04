"""
Local correction learning for Flow.

Stores only observed replacement pairs under %LOCALAPPDATA%\\Flow. The runtime
session model is intentionally conservative: it only tracks edits that can be
represented from keystrokes at the end of the emitted text.
"""

import difflib
import json
import os
import re
import time

from config import _config_dir

LEARNING_WINDOW_SECONDS = 20
MIN_CONFIRMED_COUNT = 2
MAX_PASTE_CHARS = 40

_WORD_RE = re.compile(r"[A-Za-z0-9]+(?:'[A-Za-z0-9]+)?")
_TOKEN_RE = re.compile(r"[A-Za-z0-9]+(?:'[A-Za-z0-9]+)?|\s+|[^\w\s]", re.UNICODE)
_NAVIGATION_KEYS = {
    "left", "right", "up", "down", "home", "end", "page up", "page down",
    "tab", "esc", "insert",
}
_MODIFIER_KEYS = {
    "shift", "left shift", "right shift", "ctrl", "left ctrl", "right ctrl",
    "alt", "left alt", "right alt", "windows", "left windows",
    "right windows", "cmd", "command", "menu",
}
_SHIFTED_CHARS = {
    "`": "~", "1": "!", "2": "@", "3": "#", "4": "$", "5": "%",
    "6": "^", "7": "&", "8": "*", "9": "(", "0": ")", "-": "_",
    "=": "+", "[": "{", "]": "}", "\\": "|", ";": ":", "'": "\"",
    ",": "<", ".": ">", "/": "?",
}


def corrections_path():
    return os.path.join(_config_dir(), "corrections.json")


def _now():
    return time.time()


def _words(text):
    return _WORD_RE.findall(text or "")


def _word_matches(text):
    return list(_WORD_RE.finditer(text or ""))


def _word_signature(text):
    return [w.lower() for w in _words(text)]


def _tokens(text):
    return _TOKEN_RE.findall(text or "")


def _join(tokens):
    return "".join(tokens)


def _token_word_count(tokens):
    return len([t for t in tokens if _WORD_RE.fullmatch(t)])


def _is_meaningful_pair(source, target):
    return bool(source and target and source != target and _words(source) and _words(target))


def extract_corrections(original, edited):
    """Infer conservative correction pairs from original and edited text."""
    if not original or not edited or original == edited:
        return []

    old_words = _word_matches(original)
    new_words = _word_matches(edited)
    old_sig = [m.group(0).lower() for m in old_words]
    new_sig = [m.group(0).lower() for m in new_words]

    pairs = []
    if old_sig != new_sig:
        matcher = difflib.SequenceMatcher(a=old_sig, b=new_sig, autojunk=False)
        for tag, i1, i2, j1, j2 in matcher.get_opcodes():
            if tag != "replace" or i1 == i2 or j1 == j2:
                continue
            source = original[old_words[i1].start():old_words[i2 - 1].end()].strip()
            target = edited[new_words[j1].start():new_words[j2 - 1].end()].strip()
            if _is_meaningful_pair(source, target) and (i2 - i1) <= 4 and (j2 - j1) <= 4:
                pairs.append({"source": source, "target": target})
        return _dedupe_pairs(pairs)

    if old_sig == new_sig:
        for old, new in zip(old_words, new_words):
            source = old.group(0)
            target = new.group(0)
            if source != target:
                pairs.append({"source": source, "target": target})
    if pairs:
        return _dedupe_pairs(pairs)

    # Punctuation-only edits leave the word sequence unchanged. In that case the
    # whole emitted phrase is the safest exact replacement.
    if _word_signature(original) == _word_signature(edited):
        return [{"source": original.strip(), "target": edited.strip()}]
    return []


def _dedupe_pairs(pairs):
    seen = set()
    out = []
    for pair in pairs:
        key = (pair["source"], pair["target"])
        if key in seen:
            continue
        seen.add(key)
        out.append(pair)
    return out


def apply_corrections(text, corrections, min_count=MIN_CONFIRMED_COUNT):
    """Apply high-confidence exact corrections, preferring phrases."""
    if not text or not corrections:
        return text
    eligible = []
    for item in corrections:
        source = item.get("source", "")
        target = item.get("target", "")
        if not source or not target:
            continue
        if not item.get("manual") and int(item.get("count", 0)) < min_count:
            continue
        eligible.append(item)
    eligible.sort(key=lambda x: (_token_word_count(_tokens(x["source"])), len(x["source"])),
                  reverse=True)

    result = text
    for item in eligible:
        pattern = re.compile(r"(?<!\w)" + re.escape(item["source"]) + r"(?!\w)")
        result = pattern.sub(item["target"], result)
    return result


class CorrectionStore:
    def __init__(self, path=None):
        self.path = path or corrections_path()
        self._corrections = []
        self.load()

    def load(self):
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                data = json.load(f)
            corrections = data.get("corrections", []) if isinstance(data, dict) else []
            self._corrections = [c for c in corrections if isinstance(c, dict)]
        except (OSError, ValueError):
            self._corrections = []
        return self._corrections

    def all(self):
        return list(self._corrections)

    def preferred_pairs(self):
        return [
            c for c in self._corrections
            if c.get("manual") or int(c.get("count", 0)) >= MIN_CONFIRMED_COUNT
        ]

    def apply(self, text):
        return apply_corrections(text, self._corrections)

    def record_pairs(self, pairs, model=None, cleanup=False):
        changed = False
        now = _now()
        for pair in pairs:
            source = pair.get("source", "").strip()
            target = pair.get("target", "").strip()
            if not _is_meaningful_pair(source, target):
                continue
            existing = self._find(source, target)
            if existing is None:
                existing = {
                    "source": source,
                    "target": target,
                    "count": 0,
                    "manual": False,
                    "created_at": now,
                    "updated_at": now,
                    "models": {},
                    "cleanup_observations": {"on": 0, "off": 0},
                }
                self._corrections.append(existing)
            existing["count"] = int(existing.get("count", 0)) + 1
            existing["updated_at"] = now
            if model:
                models = existing.setdefault("models", {})
                models[model] = int(models.get(model, 0)) + 1
            cleanup_key = "on" if cleanup else "off"
            cleanup_counts = existing.setdefault("cleanup_observations", {"on": 0, "off": 0})
            cleanup_counts[cleanup_key] = int(cleanup_counts.get(cleanup_key, 0)) + 1
            changed = True
        if changed:
            self.save()
        return changed

    def save(self):
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            with open(self.path, "w", encoding="utf-8") as f:
                json.dump({"version": 1, "corrections": self._corrections}, f, indent=2)
            return True
        except OSError:
            return False

    def _find(self, source, target):
        for item in self._corrections:
            if item.get("source") == source and item.get("target") == target:
                return item
        return None


class LearningSession:
    def __init__(self, emitted_text, model=None, cleanup=False, now=None,
                 window_seconds=LEARNING_WINDOW_SECONDS):
        self.emitted_text = emitted_text or ""
        self.current_text = self.emitted_text
        self.model = model
        self.cleanup = bool(cleanup)
        self.started_at = _now() if now is None else now
        self.window_seconds = window_seconds
        self.abandoned = False

    def expired(self, now=None):
        now = _now() if now is None else now
        return now - self.started_at > self.window_seconds

    def abandon(self):
        self.abandoned = True

    def handle_key(self, name, shifted=False):
        if self.abandoned:
            return
        if not name:
            return
        name = name.lower()
        if name in _MODIFIER_KEYS:
            return
        if name in _NAVIGATION_KEYS:
            self.abandon()
            return
        if name == "backspace":
            self.current_text = self.current_text[:-1]
            return
        if name == "delete":
            return
        if name == "enter":
            self.current_text += "\n"
            return
        if name == "space":
            self.current_text += " "
            return
        if len(name) == 1:
            if shifted:
                name = name.upper() if name.isalpha() else _SHIFTED_CHARS.get(name, name)
            self.current_text += name
            return
        self.abandon()

    def handle_paste(self, text):
        if text is None:
            self.abandon()
            return
        if len(text) > MAX_PASTE_CHARS:
            self.abandon()
            return
        self.current_text += text

    def finish(self):
        if self.abandoned:
            return []
        return extract_corrections(self.emitted_text, self.current_text)
