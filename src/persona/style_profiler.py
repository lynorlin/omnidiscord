"""Adaptive Chat-Style Analyzer (StyleProfiler) for mirroring how a server talks."""

from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import dataclass, field

STOPWORDS: frozenset[str] = frozenset(
    {
        "the", "and", "for", "that", "this", "with", "you", "your", "are", "was", "were",
        "have", "has", "had", "not", "but", "what", "when", "where", "who", "why", "how",
        "from", "they", "them", "their", "just", "like", "yeah", "yes", "okay", "will",
        "can", "cant", "dont", "did", "does", "its", "it's", "i'm", "im", "too", "out",
        "all", "one", "get", "got", "see", "now", "here", "there", "about", "been",
    }
)

SLANG_HINTS: frozenset[str] = frozenset(
    {
        "fr", "ngl", "tbh", "imo", "lowkey", "highkey", "bruh", "bro", "fam", "yo", "yoo",
        "cooked", "valid", "real", "deadass", "rn", "af", "asf", "lmao", "lmfao", "lol",
        "omg", "wtf", "wth", "smh", "idk", "ikr", "gg", "ggs", "goat", "goated", "mid",
        "peak", "based", "cringe", "sus", "cap", "nocap", "bet", "vibe", "vibes", "damn",
        "hell", "shit", "shi", "fuck", "fucking", "ass", "bs", "bitch", "crap", "sucks",
        "pissed", "nah", "rip", "broski", "homie", "mate", "istg", "ong", "wym", "wbu",
        "ragebait", "wild", "crazy", "ded", "dead", "ts", "pmo", "sybau", "aint", "yall",
        "bhai", "yaar", "yara", "kya", "kyah", "wallah", "inshallah", "mashallah",
        "kahwa", "chai", "noon", "wazwan", "scene", "scenes", "janab", "bhaiji",
    }
)

WORD_RE = re.compile(r"\b[a-zA-Z'][a-zA-Z0-9']{1,18}\b")
CUSTOM_EMOTE_RE = re.compile(r"<a?:[a-zA-Z0-9_]{2,32}:\d{15,22}>")


@dataclass(slots=True)
class StyleSnapshot:
    casing_style: str = "mixed"  # lowercase | standard | mixed
    punctuation_style: str = "light"  # minimal | light | standard
    avg_words: float = 12.0
    top_slang: list[str] = field(default_factory=list)
    top_emotes: list[str] = field(default_factory=list)
    sample_count: int = 0

    def to_summary_line(self) -> str:
        slang = ", ".join(self.top_slang[:10]) if self.top_slang else "general casual English"
        return (
            f"casing={self.casing_style}, punctuation={self.punctuation_style}, "
            f"avg_words={self.avg_words:.1f}, common_slang=[{slang}]"
        )


def analyze_chat_messages(messages: list[str]) -> StyleSnapshot:
    """Analyze public chat messages purely statistically (no personal user profiling)."""
    cleaned = [m.strip() for m in messages if m and m.strip() and not m.strip().startswith(("/", "!"))]
    if not cleaned:
        return StyleSnapshot()

    lowercase_count = 0
    no_period_count = 0
    multiword_totals: list[int] = []
    vocab_counter: Counter[str] = Counter()
    slang_counter: Counter[str] = Counter()
    emote_counter: Counter[str] = Counter()

    for msg in cleaned:
        alpha_chars = [c for c in msg if c.isalpha()]
        if alpha_chars and all(c.islower() for c in alpha_chars):
            lowercase_count += 1
        if not msg.endswith((".", "!", "?")):
            no_period_count += 1

        for emote in CUSTOM_EMOTE_RE.findall(msg):
            emote_counter[emote] += 1

        words = WORD_RE.findall(msg.lower())
        if len(words) >= 2:
            multiword_totals.append(len(words))
        for w in words:
            if w in SLANG_HINTS:
                slang_counter[w] += 1
            elif len(w) >= 3 and w not in STOPWORDS:
                vocab_counter[w] += 1

    total = len(cleaned)
    lower_ratio = lowercase_count / total
    no_period_ratio = no_period_count / total

    casing_style = "lowercase" if lower_ratio >= 0.65 else ("standard" if lower_ratio <= 0.2 else "mixed")
    punctuation_style = "minimal" if no_period_ratio >= 0.75 else ("light" if no_period_ratio >= 0.4 else "standard")
    raw_avg = (sum(multiword_totals) / len(multiword_totals)) if multiword_totals else 10.0
    # Floor at 8.0 so brief Discord banter in history never fools the model into 1-word replies
    avg_words = max(8.0, round(raw_avg, 1))

    top_slang = [w for w, _ in slang_counter.most_common(10)]
    for word, cnt in vocab_counter.most_common(12):
        if cnt >= 2 and word not in top_slang and len(top_slang) < 14:
            top_slang.append(word)

    top_emotes = [e for e, _ in emote_counter.most_common(8)]
    return StyleSnapshot(
        casing_style=casing_style,
        punctuation_style=punctuation_style,
        avg_words=round(avg_words, 1),
        top_slang=top_slang,
        top_emotes=top_emotes,
        sample_count=total,
    )


def decode_slang_list(raw_json: str | None) -> list[str]:
    if not raw_json:
        return []
    try:
        items = json.loads(raw_json)
        return [str(x) for x in items]
    except (ValueError, TypeError):
        return []
