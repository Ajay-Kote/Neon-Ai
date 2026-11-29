"""Recognize requests for readings without letting model text authorize tools."""

import re

READING_TOOLS = ("get_battery_status", "get_memory_usage", "get_cpu_usage", "get_local_time")

_SUBJECTS = (
    r"\bbattery\b|बैटरी",
    r"\b(?:ram|(?:system|physical) memory|memory (?:usage|used|available|am))\b|रैम|मेमोरी",
    r"\b(?:cpu|processor)\b|सीपीयू|प्रोसेसर",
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
