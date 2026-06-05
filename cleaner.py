"""
Optional text cleanup for dictated speech.

Runs a small local LLM (Qwen2.5-0.5B-Instruct, ~491 MB GGUF) via llama-cpp-python
to fix grammar/spelling/punctuation and strip filler words - without changing the
meaning of what you said. CPU-only, fully offline after the model downloads once.

Toggled on/off from the pill's right-click menu.
"""

import re
import threading
from collections import Counter

REPO_ID = "Qwen/Qwen2.5-0.5B-Instruct-GGUF"
FILENAME = "qwen2.5-0.5b-instruct-q4_k_m.gguf"
MIN_WORD_OVERLAP = 0.70
MIN_WORD_ORDER = 0.90
MAX_WORD_EXPANSION = 1.25

_SYSTEM_PROMPT = (
    "You are a conservative dictation proofreader. Fix grammar, spelling, "
    "capitalization, and punctuation with minimal changes. Preserve the original "
    "word order, phrasing, tone, and meaning. You may replace a wrong or "
    "nonsensical word only when a more likely spoken word is clear from context "
    "and phonetic similarity. Do not rewrite, summarize, reorder, drop ideas, "
    "or add content. Output only the corrected text."
)

_CORRECTION_PROMPT = (
    "\n\nPreferred spellings/phrases learned from the user's edits. Use these "
    "exact replacements when they fit the dictated text:\n"
)

_FILLER_WORDS = {
    "um", "uh", "er", "ah", "like", "you", "know",
}


def _words(text):
    """Return lower-cased word tokens for cheap cleanup validation."""
    return re.findall(r"[a-z0-9]+(?:'[a-z0-9]+)?", text.lower())


def _content_words(text):
    return [word for word in _words(text) if word not in _FILLER_WORDS]


def _word_overlap_ratio(original, cleaned):
    """Return the share of original content words still present after cleanup."""
    original_words = _content_words(original)
    if not original_words:
        return 1.0
    original_counts = Counter(original_words)
    cleaned_counts = Counter(_content_words(cleaned))
    kept = sum(
        min(count, cleaned_counts.get(word, 0))
        for word, count in original_counts.items()
    )
    return kept / len(original_words)


def _lcs_length(left, right):
    if not left or not right:
        return 0
    previous = [0] * (len(right) + 1)
    for left_word in left:
        current = [0]
        for j, right_word in enumerate(right, 1):
            if left_word == right_word:
                current.append(previous[j - 1] + 1)
            else:
                current.append(max(previous[j], current[j - 1]))
        previous = current
    return previous[-1]


def _word_order_ratio(original, cleaned):
    """Return how much of the shared content-word sequence keeps its order."""
    original_words = _content_words(original)
    cleaned_words = _content_words(cleaned)
    common = sum((Counter(original_words) & Counter(cleaned_words)).values())
    if common < 4:
        return 1.0
    return _lcs_length(original_words, cleaned_words) / common


def _word_expansion_ratio(original, cleaned):
    original_count = len(_content_words(original))
    if original_count == 0:
        return 1.0
    return len(_content_words(cleaned)) / original_count


def _minimum_word_overlap(word_count):
    if word_count <= 4:
        return 0.50
    if word_count <= 8:
        return 0.625
    return MIN_WORD_OVERLAP


def _cleanup_rejection_reason(original, cleaned):
    original_count = len(_content_words(original))
    overlap = _word_overlap_ratio(original, cleaned)
    if overlap < _minimum_word_overlap(original_count):
        return f"word overlap {overlap:.0%}"

    order = _word_order_ratio(original, cleaned)
    if order < MIN_WORD_ORDER:
        return f"word order {order:.0%}"

    cleaned_count = len(_content_words(cleaned))
    allowed_count = max(original_count + 2, int(original_count * MAX_WORD_EXPANSION))
    if cleaned_count > allowed_count:
        return f"word expansion {cleaned_count}/{original_count}"

    return None


class TextCleaner:
    """Lazily-loaded grammar/cleanup model with a simple clean() method."""

    def __init__(self):
        self._llm = None
        self._lock = threading.Lock()
        self.ready = False

    def load(self):
        """Download (first use) and load the model. Safe to call repeatedly."""
        with self._lock:
            if self._llm is not None:
                return
            from llama_cpp import Llama
            print("Loading text-cleanup model (downloads ~491 MB on first use)...")
            self._llm = Llama.from_pretrained(
                repo_id=REPO_ID,
                filename=FILENAME,
                n_ctx=2048,
                verbose=False,
            )
            self.ready = True
            print("Text-cleanup model ready.")

    def clean(self, text, corrections=None):
        """Return a grammar-corrected version of text (or text itself on error)."""
        if not text or not text.strip():
            return text
        self.load()
        try:
            system_prompt = _SYSTEM_PROMPT
            if corrections:
                lines = []
                for item in corrections[:30]:
                    source = item.get("source")
                    target = item.get("target")
                    if source and target:
                        lines.append(f"- {source} -> {target}")
                if lines:
                    system_prompt += _CORRECTION_PROMPT + "\n".join(lines)
            out = self._llm.create_chat_completion(
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": text},
                ],
                temperature=0.0,
                max_tokens=400,
            )
            result = out["choices"][0]["message"]["content"].strip()
            # The model occasionally wraps output in quotes; strip a matched pair.
            if len(result) >= 2 and result[0] in "\"'" and result[-1] == result[0]:
                result = result[1:-1].strip()
            rejection = _cleanup_rejection_reason(text, result)
            if rejection:
                print(f"  ! cleanup rejected: {rejection}")
                return text
            return result or text
        except Exception as exc:  # noqa: BLE001 - never lose the user's text
            print(f"  ! cleanup failed: {exc}")
            return text
