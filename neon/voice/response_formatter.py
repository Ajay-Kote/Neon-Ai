"""Prepare a single bounded spoken summary without calling a model."""

import re

DETAILS = "More details are in the terminal."
_FENCE = re.compile(r"^[ \t]{0,3}(`{3,}|~{3,})(.*)$")
_URL = re.compile(r"https?://[^\s<>]+", re.IGNORECASE)
_LINK = re.compile(r"(?<!!)\[([^\]\n]+)\]\(https?://[^\s)]+\)")
_EMPHASIS = re.compile(r"(\*\*|__)(\S(?:.*?\S)?)\1")
_FORMAT_PREFIX = re.compile(r"^\s*(?:#{1,6}|[-*+]|\d+[.)])\s+")
_SENTENCE = re.compile(r"(?<=[.!?।！？])\s+")
_WARNING = re.compile(r"\b(?:warning|caution|danger|do not|never)\b|चेतावनी|सावधान", re.IGNORECASE)


def format_spoken_response(answer: str, max_chars: int) -> str:
    lines = []
    fence = None
    omitted = False
    for line in answer.splitlines():
        marker = _FENCE.match(line)
        if fence:
            if marker and marker[1][0] == fence[0] and len(marker[1]) >= len(fence) and not marker[2].strip():
                fence = None
            continue
        if marker:
            fence = marker[1]
            omitted = True
            continue
        line = _FORMAT_PREFIX.sub("", line).strip()
        inline = line.split("`")
        if len(inline) % 2 and any(_URL.search(code) for code in inline[1::2]):
            omitted = True
            continue
        if _URL.search(line):
            omitted = True
            line = _LINK.sub(r"\1", line)
            line = _URL.sub(lambda match: match[0][len(match[0].rstrip(".,;:!?")):], line)
        if not any(character.isalnum() for character in line):
            continue
        # Keep inline command syntax intact, including percent signs inside code.
        parts = line.split("`")
        if len(parts) % 2 and len(parts) > 1:
            line = "".join(
                part if index % 2 else re.sub(
                    r"\s+", " ", re.sub(r"(?<=\d)%(?![\w%])", " percent", _EMPHASIS.sub(r"\2", part)),
                )
                for index, part in enumerate(parts)
            )
        else:
            line = " ".join(re.sub(r"(?<=\d)%(?![\w%])", " percent", _EMPHASIS.sub(r"\2", line)).split())
        lines.append(line.strip())
    spoken = " ".join(
        line if index == len(lines) - 1 or line.endswith((".", "!", "?", "।", "！", "？")) else line + "."
        for index, line in enumerate(lines)
    )
    if len(spoken) <= max_chars and not omitted:
        return spoken
    budget = max_chars - len(DETAILS) - 1
    if len(spoken) > budget:
        sentences = _SENTENCE.split(spoken)
        kept = []
        used = 0
        for sentence in sentences:
            if used + len(sentence) > budget:
                break
            kept.append(sentence)
            used += len(sentence) + 1
        if any(_WARNING.search(sentence) for sentence in sentences[len(kept):]):
            # Avoid speaking a recommendation on its own when its warning will not fit.
            return "Important details and warnings are in the terminal."
        spoken = " ".join(kept)
    return f"{spoken} {DETAILS}".strip() if len(DETAILS) <= max_chars else ""
