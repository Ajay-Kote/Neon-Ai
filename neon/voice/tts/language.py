"""Detect turn language, prepare speech, and select discovered voices."""

from dataclasses import dataclass
import re

from neon.core.config import TTSLanguage
from neon.voice.stt.normalization import romanize_hinglish
from neon.voice.tts.base import SpeechError, Voice

DEVANAGARI = re.compile(r"[\u0900-\u097f]")
PREFERRED = {"en": ("en-IN-PrabhatNeural",), "hi": ("hi-IN-MadhurNeural",)}
HINGLISH_VOICES = ("en-IN-PrabhatIndicNeural", "en-IN-ArjunIndicNeural", "en-IN-NeerjaIndicNeural")

_LANGUAGE_REQUEST = re.compile(
    r"\b(?:in|(?:reply|answer|speak|respond)\s+in)\s+(hinglish|hindi|english)\b"
    r"|\b(hinglish|hindi|english)\s+(?:mein|me)\b(?:\s+(?:batao|bolo|likho|jawab\s+do)\b|\s*[.!?।]*$)"
    r"|(?:जवाब\s+)?(हिंग्लिश|हिंदी|हिन्दी|अंग्रेज़ी|अंग्रेजी)\s+में", re.I,
)
_LANGUAGES = {
    "english": "en", "hindi": "hi", "hinglish": "hinglish", "हिंग्लिश": "hinglish", "हिंदी": "hi",
    "हिन्दी": "hi", "अंग्रेज़ी": "en", "अंग्रेजी": "en",
}
_ROMAN_HINDI = {
    "aaj": "आज", "ab": "अब", "abhi": "अभी", "aap": "आप", "aapka": "आपका", "aapki": "आपकी",
    "aapke": "आपके", "aapko": "आपको", "accha": "अच्छा", "achha": "अच्छा", "agar": "अगर", "aur": "और", "baad": "बाद",
    "bahut": "बहुत", "band": "बंद", "bata": "बता", "batao": "बताओ", "batayein": "बताएँ", "bilkul": "बिल्कुल",
    "chaahiye": "चाहिए", "chahiye": "चाहिए", "chal": "चल", "chalu": "चालू", "chalega": "चलेगा",
    "dikhata": "दिखाता", "dikha": "दिखा", "dikhao": "दिखाओ", "gaya": "गया", "gayi": "गई", "hai": "है",
    "hain": "हैं", "ho": "हो", "hoon": "हूँ", "hoga": "होगा", "hogi": "होगी", "hua": "हुआ", "hui": "हुई",
    "iska": "इसका", "iski": "इसकी", "iske": "इसके", "isse": "इससे", "itna": "इतना", "itni": "इतनी",
    "ja": "जा", "jaye": "जाए", "jab": "जब", "jaise": "जैसे", "ka": "का", "kaafi": "काफ़ी", "kaise": "कैसे",
    "kam": "कम", "kar": "कर", "karein": "करें", "karna": "करना", "karo": "करो", "karta": "करता",
    "karti": "करती", "karke": "करके", "ke": "के", "ki": "की", "kitna": "कितना", "kitne": "कितने",
    "kitni": "कितनी", "ko": "को", "koi": "कोई", "kuch": "कुछ", "kya": "क्या", "kyun": "क्यों",
    "lekin": "लेकिन", "liye": "लिए", "lag": "लग", "lagbhag": "लगभग", "mein": "में", "mera": "मेरा",
    "mere": "मेरे", "meri": "मेरी", "milega": "मिलेगा", "milta": "मिलता", "mujhe": "मुझे", "nahi": "नहीं",
    "nahin": "नहीं", "namaste": "नमस्ते", "par": "पर", "pehle": "पहले", "phir": "फिर", "raha": "रहा",
    "rahe": "रहे", "rahi": "रही", "rakhein": "रखें", "sab": "सब", "sahi": "सही", "sakta": "सकता",
    "samjha": "समझा", "samjhao": "समझाओ", "samjhaungi": "समझाऊँगी", "samjhaunga": "समझाऊँगा",
    "sakte": "सकते", "sakti": "सकती", "se": "से", "sirf": "सिर्फ़", "tha": "था", "theek": "ठीक",
    "thi": "थी", "thoda": "थोड़ा", "thodi": "थोड़ी", "usey": "उसे", "wala": "वाला", "wale": "वाले",
    "wali": "वाली", "ya": "या", "yahan": "यहाँ", "ye": "ये", "yeh": "यह", "zyada": "ज़्यादा",
    "zaroor": "ज़रूर", "shukriya": "शुक्रिया",
    "judi": "जुड़ी", "kul": "कुल", "tarikh": "तारीख", "jawab": "जवाब", "mila": "मिला",
    "de": "दे", "baaki": "बाकी", "poora": "पूरा", "chuke": "चुके", "dobara": "दोबारा",
    "koshish": "कोशिश", "unke": "उनके", "dekhein": "देखें",
}
_HINDI_MARKERS = frozenset({
    "aap", "aapka", "aapki", "aapke", "aapko", "batao", "batayein", "chahiye", "hai", "hain", "hoon", "kaise", "kitna",
    "kitni", "kitne", "kya", "kyun", "mein", "mera", "mere", "meri", "mujhe", "nahi", "nahin", "namaste",
    "raha", "rahi", "sakta", "sakti", "samjhao", "samjhaungi", "samjhaunga", "theek", "zyada",
    "bilkul", "achha", "accha", "chalega", "zaroor", "shukriya", "baje", "samay", "kholo", "kholiye",
})
_NEUTRAL_WORDS = frozenset({"ok", "okay", "java", "python", "ram", "cpu", "gpu", "mb", "gb", "tb", "ms", "hz"})
_WORDS = re.compile(r"[A-Za-z]+")
_SHORT_HINGLISH = re.compile(
    r"\b(?:java|python|hindi|english)\s+(?:me|main)\s*[.!?,।]*$|\b(?:bata|batao|dikhao|samjhao)\b"
    r"|\b(?:kar do|kar sakte|kaise kar|abhi ka|kya haal)\b"
    r"|\b(?:volume|brightness|audio|laptop)\b[^.?!।]{0,64}\b(?:karo|badhao|rakho|badha do)\b", re.I,
)
_AFTER_LANGUAGE_NAME = re.compile(r"\b(?:java|python|hindi|english)\s+$", re.I)
_PHRASE_END = re.compile(r"\s*[.!?,।]*$")
_SPEECH_TOKENS = re.compile(
    r"`[^`]*`|https?://[^\s<>]+|[A-Za-z]:[/\\][^\s<>]+"
    r"|\b(?:Wi-Fi|frequency|radio|[GMk]?Hz)\s+band\b"
    r"|\b[A-Za-z0-9_]+(?:[._/\\@-][A-Za-z0-9_]+)+\b|\b[A-Za-z]+\b",
)
_DEVANAGARI_SUFFIX = re.compile(r"[\u0900-\u0963\u0971-\u097f\u200c\u200d]+$")


def detect_language(text: str) -> TTSLanguage:
    tokens = _WORDS.findall(text)
    if _SHORT_HINGLISH.search(text) or any(
        token.casefold() in _HINDI_MARKERS and (len(token) >= 4 or not token.isupper()) for token in tokens
    ):
        return "hinglish"
    if DEVANAGARI.search(text):
        return "hi"
    return "en" if any(token.casefold() not in _NEUTRAL_WORDS for token in tokens) else "auto"


def requested_language(text: str) -> TTSLanguage | None:
    match = _LANGUAGE_REQUEST.search(text)
    return _LANGUAGES[next(word for word in match.groups() if word).casefold()] if match else None


def query_language(text: str) -> TTSLanguage:
    return requested_language(text) or detect_language(text)


@dataclass(frozen=True)
class ReplyLanguage:
    detected: TTSLanguage
    selected: TTSLanguage
    reason: str
    query_detected: TTSLanguage = "auto"

    def speech_text(self, text: str) -> str:
        return speech_script(text, self.detected if self.detected != "auto" else self.selected)


def resolve_reply_language(question: str, response: str, *, prefer_query: bool = False) -> ReplyLanguage:
    detected = detect_language(response)
    query = detect_language(question)
    requested = requested_language(question)
    if requested is not None:
        return ReplyLanguage(detected, requested, "explicit language request", query)
    if prefer_query and query != "auto" and query != detected:
        return ReplyLanguage(detected, query, "current query language", query)
    if detected != "auto":
        return ReplyLanguage(detected, detected, "current response language", query)
    return ReplyLanguage(detected, query, "current query fallback", query) if query != "auto" else ReplyLanguage(
        detected, "en", "English default", query,
    )


def speech_script(text: str, language: TTSLanguage) -> str:
    if language not in ("hi", "hinglish"):
        return text

    def replace(match: re.Match[str]) -> str:
        token = match.group()
        if token.isupper():
            return token
        word = token.casefold()
        tail = text[match.end():]
        if word in ("me", "main") and _PHRASE_END.fullmatch(tail) and _AFTER_LANGUAGE_NAME.search(text[:match.start()]):
            return "में"
        if word == "main" and re.match(r"\s+(?:aap\w*|abhi|bahut|kya|nahi)\b", tail, re.I):
            return "मैं"
        return _ROMAN_HINDI.get(word, token)

    return _SPEECH_TOKENS.sub(replace, text)


class TerminalLanguage:
    """Romanize completed Hindi words in a Hinglish terminal stream."""

    def __init__(self, language: TTSLanguage) -> None:
        self.language = language
        self.pending = ""

    def render(self, text: str, *, final: bool = True) -> str:
        if self.language != "hinglish":
            return text
        text = self.pending + text
        self.pending = ""
        if not final and (suffix := _DEVANAGARI_SUFFIX.search(text)):
            self.pending = suffix.group()
            text = text[:suffix.start()]
        try:
            return romanize_hinglish(text)
        except (ValueError, ImportError):
            return text


def select_voice(voices: tuple[Voice, ...], requested: str, language: TTSLanguage, text: str) -> Voice:
    if requested != "auto":
        for voice in voices:
            if voice.id.casefold() == requested.casefold():
                return voice
        raise SpeechError("The selected TTS voice is unavailable. Use /voice tts voices to choose an available ID.")

    hindi_script = DEVANAGARI.search(text) is not None
    target = ("hi" if hindi_script else "en") if language in ("auto", "hinglish") else language
    preferred = (HINGLISH_VOICES if language == "hinglish" else ()) + PREFERRED[target]
    by_id = {voice.id: voice for voice in voices}
    for voice_id in preferred:
        if voice_id in by_id:
            return by_id[voice_id]

    matching = [
        voice for voice in voices
        if any(locale.split("-")[0].lower() == target for locale in voice.locales)
    ]
    if not matching:
        raise SpeechError("No TTS voice for the selected language. List voices or choose an explicit voice ID.")
    return min(matching, key=lambda voice: (
        f"{target}-in" not in {locale.lower() for locale in voice.locales},
        voice.gender.lower() != "male",
        voice.id,
    ))
