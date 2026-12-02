"""Recognize requests for readings without letting model text authorize tools."""

import re

READING_TOOLS = ("get_battery_status", "get_memory_usage", "get_cpu_usage", "get_local_time")

_SUBJECTS = (
    r"\bbattery\b|बैटरी",
    r"\b(?:ram|(?:system|physical) memory|memory (?:usage|used|available|am))\b|रैम|मेमोरी",
    r"\b(?:cpu|processor)\b(?!\s+(?:ka\s+)?(?:temperatures?|temp|तापमान))|"
    r"(?:सीपीयू|प्रोसेसर)(?!\s+(?:का\s+)?तापमान)",
    r"\b(?:local time|system time|current time|time now|time is it|what time is it|"
    r"tell me the time|show me the time|what(?:'s| is) the time|time (?:kya|kitna|batao)|kitna time|"
    r"kitne baje|(?:abhi ka|kitna) samay|samay batao|time reading|today's date|current date)\b|"
    r"(?:अभी के |स्थानीय )?समय|कितने बजे|आज की तारीख",
)
_PAST = (
    r"\b(?:previous|earlier|historical|last recorded|last checked|last readings?|last time|"
    r"last (?:battery|ram|cpu|system)|pichl\w*)\b|पिछल|पहले"
)
_CURRENT = r"\b(?:current|currently|right now|now|live|fresh|updated|abhi|filhaal)\b|अभी|वर्तमान|ताज़ा|ताजा"
_MEASUREMENT = (
    r"\b(?:check|measure|usage|use|using|percent(?:age)?s?|utili[sz]ation|status|"
    r"level|charging|charge|how much|how many|kitni|kitna|kitne|bata(?:o|iye)?|dikhao|dekho|"
    r"my|our|mere|meri|mera)\b|जाँच|बताओ|कितन|उपयोग|प्रतिशत|चार्ज|मेरी|मेरा"
)
_FOLLOW_UP = re.compile(
    r"(?:(?:and )?(?:now|again)|(?:check|measure|read) (?:it |them )?again|"
    r"what about now|abhi|abhi batao|dobara check karo|फिर से|अभी)[?.! ]*"
)

# Full-turn matches only. A reading keyword inside a command is insufficient.
_SIMPLE_READINGS = (
    ("get_battery_status", re.compile(
        r"(?:battery(?: (?:status|level|percentage|charge))?|"
        r"(?:check|show me|tell me) (?:the |my )?battery (?:status|level|percentage|charge)|"
        r"what(?: is|'s) (?:my |the )(?:current )?battery (?:status|level|percentage|charge)|"
        r"is (?:my |the )?(?:laptop )?battery charging|battery (?:status|level) batao)"
    )),
    ("get_memory_usage", re.compile(
        r"(?:(?:ram|memory) usage|(?:check|show me|tell me) (?:my |the )?(?:ram|memory) usage|"
        r"what(?: is|'s) (?:the |my )(?:current )?(?:ram|memory) usage|"
        r"how much ram is (?:currently )?(?:available|free|in use|used)|"
        r"what percentage of ram is (?:currently )?in use|ram usage batao)"
    )),
    ("get_cpu_usage", re.compile(
        r"(?:cpu usage|(?:check|show me|tell me) (?:the |my )?cpu usage|"
        r"what(?: is|'s) (?:the |my )(?:current )?cpu usage|cpu usage batao)"
    )),
    ("get_local_time", re.compile(r"(?:what time is it|what(?: is|'s) the (?:local )?time|current time)")),
)
_CONVERSATION_ONLY = re.compile(
    r"(?:hi|hello|hey|good morning|good afternoon|good evening|thanks|thank you|"
    r"how are you|who are you|namaste)(?:,? neon)?"
)


def simple_turn_tools(text: str) -> tuple[str, ...] | None:
    """Return an exact tool set for standalone greetings or monitoring requests."""
    text = " ".join(text.casefold().replace("’", "'").split()).rstrip("?.! ")
    if _CONVERSATION_ONLY.fullmatch(text):
        return ()
    for name, pattern in _SIMPLE_READINGS:
        if pattern.fullmatch(text):
            return (name,)
    return None


def reading_intent(text: str, previous: tuple[str, ...]) -> tuple[tuple[str, ...], bool]:
    text = text.casefold().replace("’", "'").strip()
    if re.search(r"\b(?:don't|do not|without) (?:check\w*|read\w*|sampl\w*|measur\w*)\b|मत जाँच", text):
        return (), False
    subjects = tuple(name for name, pattern in zip(READING_TOOLS, _SUBJECTS, strict=True)
                     if re.search(pattern, text))
    if not subjects and re.fullmatch(r"(?:(?:what is|what's) the )?time[?.! ]*", text):
        subjects = ("get_local_time",)
    current = bool(re.search(_CURRENT, text))
    if re.search(_PAST, text) and not re.search(r"\b(?:and now|current|fresh|live)\b", text) and (
        subjects or re.search(r"\breadings?\b|रीडिंग", text)
    ):
        return subjects or READING_TOOLS, True
    if subjects and (current or re.search(_MEASUREMENT, text) or "get_local_time" in subjects
                     or re.match(r"(?:tell me|show me|how is)\b", text)
                     or re.fullmatch(r"(?:ram|cpu|battery)(?:[ ,/&]+(?:ram|cpu|battery))*[?.! ]*", text)):
        return subjects, False
    if previous and _FOLLOW_UP.fullmatch(text):
        return previous, False
    return (), False
