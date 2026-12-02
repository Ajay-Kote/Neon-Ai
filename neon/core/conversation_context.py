"""Local selection of provider history. Authorization uses the original turn state."""

from collections import Counter, deque
import re
import unicodedata

from neon.llm.base import Message

DEFAULT_HISTORY_BYTES = 3072
DEFAULT_RECENT_TURNS = 3
MAX_PREFERENCES = 4

_PREFERENCE = re.compile(
    r"^(?:my preference is|i prefer|please always|from now on|aage se|mujhe pasand hai|"
    r"अब से|आगे से|मेरी पसंद)\s+", re.I,
)
_DEPENDENT = re.compile(
    r"\b(?:do the same|same for|previous task|continue|resume|as before|earlier|above|first one|"
    r"(?:that|this) (?:one|task|draft|operation|window|item|result|document)|"
    r"pichl[aei]|pehle wala|wahi|waisa hi)\b|पिछल|पहले वाला|वही|जारी", re.I,
)
# Keep Devanagari vowel and nasal marks attached to their letters.
_WORD = re.compile(r"(?:[^\W\d_]|[\u0900-\u0903\u093a-\u094f\u0951-\u0957\u0962\u0963])+")
_COMMON = frozenset({"about", "could", "explain", "please", "should", "tell", "that", "then", "what", "with", "would"})
_EXCERPT_END = re.compile(r"(?<=[.!?।])\s|\n\n")
_PRIVATE_PLACEHOLDER = frozenset({"[Local file request omitted.]", "[Local input request omitted.]"})
_EXCERPT_HEADER = "[Earlier reply excerpt] "
_EXCERPT_SUFFIX = " …"


def _size(text: str) -> int:
    return len(text.encode("utf-8"))


def _terms(text: str) -> set[str]:
    return {word for word in _WORD.findall(unicodedata.normalize("NFKC", text).casefold())
            if len(word) >= 4 and word not in _COMMON}


def remember_preference(preferences: deque[tuple[Message, Message]], turn: tuple[Message, Message]) -> None:
    user, assistant = turn
    if (_size(user.text) <= 512 and _size(assistant.text) <= 1024
            and not assistant.sensor_snapshot and _PREFERENCE.match(user.text.strip())):
        if turn in preferences:
            preferences.remove(turn)
        preferences.append(turn)


def select_history(
    history: tuple[Message, ...], current: Message, *, max_bytes: int, recent_turns: int,
    preferences: tuple[tuple[Message, Message], ...] = (), preserve: bool = False,
) -> tuple[Message, ...]:
    """Apply a soft UTF-8 budget to complete previous turns only."""
    if not max_bytes:
        return history
    if len(history) % 2 or any(message.role != ("assistant" if index % 2 else "user")
                              for index, message in enumerate(history)):
        return history
    turns = tuple(zip(history[::2], history[1::2], strict=True))
    archived = tuple(turn for turn in preferences if turn not in turns)
    preference_messages = tuple(message for turn in archived for message in turn)
    if preserve or _DEPENDENT.search(current.text):
        return (*preference_messages, *history)

    sizes = tuple(_size(user.text) + _size(reply.text) for user, reply in turns)
    remaining = max_bytes - sum(_size(message.text) for message in preference_messages)
    if sum(sizes) <= remaining:
        return (*preference_messages, *history)

    recent_start = max(0, len(turns) - recent_turns)
    selected = {index: turns[index] for index in range(recent_start, len(turns))}
    remaining -= sum(sizes[recent_start:])
    current_terms = _terms(current.text)
    overlaps = tuple(current_terms & (_terms(user.text) | _terms(reply.text)) for user, reply in turns[:recent_start])
    frequency = Counter(term for matches in overlaps for term in matches)
    seen = set()
    for index in range(recent_start - 1, -1, -1):
        user, reply = turns[index]
        if ((user, reply) in preferences or _PREFERENCE.match(user.text.strip())
                or sum(frequency[term] <= 2 for term in overlaps[index]) >= 2):
            selected[index] = user, reply
            remaining -= sizes[index]

    for index in range(recent_start - 1, -1, -1):
        if index in selected:
            continue
        user, reply = turns[index]
        key = user.text, reply.text
        if user.text in _PRIVATE_PLACEHOLDER and key in seen:
            continue
        seen.add(key)
        if sizes[index] <= remaining:
            selected[index] = user, reply
            remaining -= sizes[index]
            continue
        limit = min(256, remaining - _size(user.text) - _size(_EXCERPT_HEADER + _EXCERPT_SUFFIX))
        if limit < 32 or reply.sensor_snapshot:
            continue
        prefix = reply.text.encode("utf-8")[:limit].decode("utf-8", errors="ignore")
        boundaries = tuple(_EXCERPT_END.finditer(prefix))
        if not boundaries or boundaries[-1].start() < 32:
            continue
        excerpt = _EXCERPT_HEADER + prefix[:boundaries[-1].start()] + _EXCERPT_SUFFIX
        size = _size(user.text) + _size(excerpt)
        if size <= remaining:
            selected[index] = user, reply.model_copy(update={"text": excerpt})
            remaining -= size
    return (*preference_messages, *(message for index in sorted(selected) for message in selected[index]))
