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
        "hell", "shit", "shi", "fuck", "fucking", "fucked", "ass", "bs", "bitch", "crap",
        "sucks", "pissed", "nah", "rip", "broski", "homie", "mate", "istg", "ong", "wym", "wbu",
        "ragebait", "wild", "crazy", "ded", "dead", "ts", "pmo", "sybau", "aint", "yall",
        "bhai", "yaar", "yara", "kya", "kyah", "wallah", "walai", "inshallah", "mashallah",
        "kahwa", "chai", "noon", "wazwan", "scene", "scenes", "janab", "bhaiji", "koshur",
        "trath", "chup", "shukriya", "habibi", "salam", "alaikum", "xd", "frfr",
        "lwk", "icl", "gng", "fytb", "wdym", "npc", "chopped", "clapped", "delulu",
        "trippin", "tweaking", "unemployed", "shitpost", "boredd", "bored",
    }
)

BAD_WORDS: frozenset[str] = frozenset(
    {
        "fuck", "fucking", "fucked", "fuxk", "fuxkjng", "shit", "shi", "bullshit", "bs",
        "bitch", "b1tch", "bitches", "ass", "asshole", "damn", "hell", "crap", "pissed",
        "dick", "bastard", "mf", "motherfucker", "stfu", "sybau", "ts", "pmo",
        "idiot", "stupid", "dumb", "dumbass", "clown", "trash", "loser", "braindead",
        "brokey", "wtf", "tf", "sucks", "shitlopp", "cringe", "ew",
        "blyat", "cyka", "suka", "kurwa", "harami", "kutta", "chutiya", "gandu", "lodu",
        "mc", "bc", "bozo", "mid", "bikini",
    }
)

GOOD_WORDS: frozenset[str] = frozenset(
    {
        "please", "thanks", "thank", "appreciate", "love", "respect", "legend",
        "wholesome", "salam", "assalamu", "alaikum", "shukriya", "mashallah", "inshallah",
        "habibi", "janab", "brother", "helpful", "kind", "sweet", "nice", "awesome", "amazing",
        "great", "good", "cool", "chill", "buddy", "homie", "friend",
        "smart", "genius", "best", "bless", "welcome",
    }
)

WORD_RE = re.compile(r"\b[a-zA-Z'][a-zA-Z0-9']{1,18}\b")
CUSTOM_EMOTE_RE = re.compile(r"<a?:[a-zA-Z0-9_]{2,32}:\d{15,22}>")


@dataclass(slots=True)
class TurnVibe:
    mode: str = "balanced_homie"  # roast_edgy | warm_nice | hype_slang | balanced_homie
    bad_score: int = 0
    good_score: int = 0
    slang_score: int = 0
    matched_bad: list[str] = field(default_factory=list)
    matched_good: list[str] = field(default_factory=list)
    matched_slang: list[str] = field(default_factory=list)


def analyze_turn_vibe(
    user_text: str,
    user_recent: list[str] | None = None,
    channel_recent: list[str] | None = None,
) -> TurnVibe:
    """Detect whether the current speaker is roasting/cursing, being nice, or hyping chat."""
    words_now = WORD_RE.findall(user_text.lower())
    hist_words: list[str] = []
    for line in (user_recent or [])[-4:]:
        hist_words.extend(WORD_RE.findall(line.lower()))
    chan_words: list[str] = []
    for line in (channel_recent or [])[-4:]:
        chan_words.extend(WORD_RE.findall(line.lower()))

    bad_now = [w for w in words_now if w in BAD_WORDS]
    good_now = [w for w in words_now if w in GOOD_WORDS]
    slang_now = [w for w in words_now if w in SLANG_HINTS and w not in BAD_WORDS]

    bad_hist = [w for w in hist_words if w in BAD_WORDS]
    good_hist = [w for w in hist_words if w in GOOD_WORDS]
    bad_score = len(bad_now) * 3 + len(bad_hist)
    good_score = len(good_now) * 3 + len(good_hist)
    slang_score = len(slang_now) * 2 + sum(1 for w in chan_words if w in SLANG_HINTS)

    low_msg = user_text.lower()
    if any(
        cue in low_msg
        for cue in ("bend over", "rage bait", "ragebait", "shut up", "trash", "your code", "nig**", "b1tch", "bikini")
    ):
        bad_score += 3

    # Don't flip into warm_nice just because someone sarcastically says "good" right after roasting/baiting
    if bad_score >= 3 or (len(bad_hist) >= 2 and not any(w in words_now for w in ("thanks", "thank", "please", "salam", "sorry"))):
        mode = "roast_edgy"
    elif good_score >= 3 and not bad_now and not bad_hist:
        mode = "warm_nice"
    elif slang_score >= 3 or "!" in user_text or CUSTOM_EMOTE_RE.search(user_text):
        mode = "hype_slang"
    else:
        mode = "balanced_homie"

    return TurnVibe(
        mode=mode,
        bad_score=bad_score,
        good_score=good_score,
        slang_score=slang_score,
        matched_bad=list(dict.fromkeys([*bad_now, *bad_hist]))[:8],
        matched_good=list(dict.fromkeys([*good_now, *good_hist]))[:8],
        matched_slang=list(dict.fromkeys(slang_now))[:8],
    )


@dataclass(slots=True)
class StyleSnapshot:
    casing_style: str = "mixed"  # lowercase | standard | mixed
    punctuation_style: str = "light"  # minimal | light | standard
    avg_words: float = 12.0
    top_slang: list[str] = field(default_factory=list)
    top_emotes: list[str] = field(default_factory=list)
    good_words: list[str] = field(default_factory=list)
    bad_words: list[str] = field(default_factory=list)
    channel_energy: str = "mixed_banter"
    sample_count: int = 0

    def to_summary_line(self) -> str:
        slang = ", ".join(self.top_slang[:10]) if self.top_slang else "general casual English"
        return (
            f"casing={self.casing_style}, punctuation={self.punctuation_style}, "
            f"energy={self.channel_energy}, avg_words={self.avg_words:.1f}, common_slang=[{slang}]"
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
    good_counter: Counter[str] = Counter()
    bad_counter: Counter[str] = Counter()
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
            if w in BAD_WORDS:
                bad_counter[w] += 1
            if w in GOOD_WORDS:
                good_counter[w] += 1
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

    top_slang = [w for w, _ in slang_counter.most_common(12)]
    for word, cnt in vocab_counter.most_common(12):
        if cnt >= 2 and word not in top_slang and len(top_slang) < 18:
            top_slang.append(word)

    good_words = [w for w, _ in good_counter.most_common(8)]
    bad_words = [w for w, _ in bad_counter.most_common(8)]
    bad_total = sum(bad_counter.values())
    good_total = sum(good_counter.values())
    slang_total = sum(slang_counter.values())
    if bad_total >= max(3, good_total + 1):
        energy = "roast_chaos"
    elif good_total >= max(3, bad_total + 2):
        energy = "chill_friendly"
    elif slang_total >= 4:
        energy = "hype_slang"
    else:
        energy = "mixed_banter"

    top_emotes = [e for e, _ in emote_counter.most_common(8)]
    return StyleSnapshot(
        casing_style=casing_style,
        punctuation_style=punctuation_style,
        avg_words=round(avg_words, 1),
        top_slang=top_slang,
        top_emotes=top_emotes,
        good_words=good_words,
        bad_words=bad_words,
        channel_energy=energy,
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
