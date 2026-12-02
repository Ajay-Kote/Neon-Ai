"""Local Roman-script Hinglish normalization, independent of the STT backend."""

import re
from time import monotonic
from unicodedata import category, normalize

from neon.voice.stt.base import TranscriptionResult

_ASSISTANT_GREETING = re.compile(
    r"^(?P<greeting>(?:hello|hi|hey)\s+)(?:niyan|neeyan|nion)(?P<rest>,\s+how are you\b)", re.I,
)

_PROMPT_ECHOES = frozenset({
    "no translation or added words", "sirf sune gaye shabd likhein",
    "hinglish: hindi aur english ko roman script mein likhein",
    "keep english technical terms, app names, contact names, numbers, and commands as spoken",
    "hinglish transcript in roman script", "english technical terms, app names, contact names, numbers, and commands",
})


def is_transcription_prompt_echo(text: str) -> bool:
    """Recognize exact STT hint clauses without interpreting the transcript as instructions."""
    return any(
        " ".join(clause.casefold().strip(' \t\r\n\"\'“”').split()) in _PROMPT_ECHOES
        for clause in re.split(r"[.!?।]+", text)
    )


def normalize_assistant_address(result: TranscriptionResult) -> TranscriptionResult:
    if result.requested_language == "auto" or result.normalization_status == "failed":
        return result
    started = monotonic()
    text, changed = _ASSISTANT_GREETING.subn(r"\g<greeting>NEON\g<rest>", result.display_text, count=1)
    if not changed:
        return result
    return result.model_copy(update={
        "normalized_text": text,
        "normalization_status": "normalized",
        "normalization_latency_seconds": (result.normalization_latency_seconds or 0) + monotonic() - started,
    })

# Keep punctuation, whitespace and other scripts outside the replacement.
DEVANAGARI_WORD = re.compile(
    r"[\u0900-\u0963\u0971-\u097f]+"
    r"(?:(?<=\u094d)[\u200c\u200d][\u0900-\u0963\u0971-\u097f]+)*"
)
FINAL_CONSONANT = re.compile(r"[क-हक़-य़]\u093c?$")
DEVANAGARI_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")
ROMAN_SPELLING = str.maketrans({
    "ā": "aa", "ī": "i", "ū": "oo", "ē": "e", "ō": "o", "ê": "e", "ô": "o",
    "ṭ": "t", "ḍ": "d", "ṛ": "r", "ṣ": "sh", "ś": "sh", "ñ": "n", "ṅ": "n",
    "ṇ": "n", "ṃ": "n", "ṁ": "n", "ḥ": "h",
})

# Conventional spellings for unambiguous brand names and loanwords in Devanagari.
LOANWORD_SPELLINGS = {
    "नियोन": "Neon", "नीऑन": "Neon",
    "लाप्टॉप": "laptop", "लैप्टॉप": "laptop", "लैपटॉप": "laptop",
    "बैटरी": "battery",
    "परसंटेज": "percentage", "परसेंटेज": "percentage",
    "क्रोम": "Chrome", "यूट्यूब": "YouTube",
    "नोटपैड": "Notepad", "कैलकुलेटर": "Calculator", "व्हाट्सऐप": "WhatsApp", "व्हाट्सएप": "WhatsApp",
}


def romanize_hinglish(text: str) -> str:
    """Romanize Devanagari words and digits while retaining surrounding text."""
    if not DEVANAGARI_WORD.search(text):
        return text.translate(DEVANAGARI_DIGITS)

    from indic_transliteration import sanscript

    def replace_word(match: re.Match[str]) -> str:
        word = normalize("NFC", match.group()).replace("\u200c", "").replace("\u200d", "")
        if word in LOANWORD_SPELLINGS:
            return LOANWORD_SPELLINGS[word]
        if not category(word[0]).startswith("L"):
            raise ValueError("Devanagari word starts with an unattached mark.")
        roman = normalize("NFC", sanscript.transliterate(word, sanscript.DEVANAGARI, sanscript.ISO))
        if not roman.strip() or DEVANAGARI_WORD.search(roman):
            raise ValueError("Could not romanize a Devanagari word.")
        # The source scheme writes an inherent final vowel that Hindi often drops.
        if roman.endswith("a") and FINAL_CONSONANT.search(word):
            roman = roman[:-1]
        if roman.endswith("ā"):
            roman = roman[:-1] + "a"
        return roman.replace("āō", "ao").replace("r\u0325", "ri").translate(ROMAN_SPELLING)

    return DEVANAGARI_WORD.sub(replace_word, text).translate(DEVANAGARI_DIGITS)


def normalize_transcription(result: TranscriptionResult) -> TranscriptionResult:
    if result.requested_language != "hinglish":
        return result

    started = monotonic()
    original = result.original_text
    try:
        normalized = romanize_hinglish(original)
        status = "unchanged" if normalized == original else "normalized"
    except Exception:
        # Keep the provider result available even if the optional processing fails.
        normalized = None
        status = "failed"
    return result.model_copy(update={
        "normalized_text": normalized,
        "normalization_status": status,
        "normalization_latency_seconds": monotonic() - started,
    })
