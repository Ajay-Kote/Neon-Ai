"""Application identity and names shared by discovery and the catalog."""

import hashlib
import re
import unicodedata
from dataclasses import dataclass
from pathlib import PureWindowsPath
from typing import Literal

ApplicationKind = Literal["win32", "packaged"]
DiscoverySource = Literal["Windows AppsFolder", "Start Menu", "App Paths", "Windows registration",
                          "Known installation location"]
ALIASES = (
    ("google chrome", "chrome", "गूगल क्रोम", "क्रोम"),
    ("brave", "brave browser", "ब्रेव", "ब्रेव ब्राउज़र"),
    ("microsoft edge", "edge", "msedge", "ms edge", "माइक्रोसॉफ्ट एज", "एज"),
    ("mozilla firefox", "firefox", "फ़ायरफ़ॉक्स"),
    ("visual studio code", "vs code", "vscode", "code"),
    ("file explorer", "windows explorer", "explorer"),
    ("windows calculator", "microsoft calculator", "calculator", "calc", "कैलकुलेटर"),
    ("windows notepad", "microsoft notepad", "notepad", "नोटपैड"),
    ("whatsapp", "whats app", "व्हाट्सऐप", "व्हाट्सएप"),
    ("command prompt", "cmd", "कमांड प्रॉम्प्ट"),
    ("windows powershell", "powershell", "power shell", "पावरशेल"),
    ("windows terminal", "टर्मिनल"),
)
BROWSER_NAMES = frozenset({"brave", "microsoft edge", "google chrome", "mozilla firefox", "opera", "vivaldi"})
KNOWN_NAMES = {
    "calc.exe": "Calculator", "chrome.exe": "Google Chrome", "code.exe": "Visual Studio Code",
    "explorer.exe": "File Explorer", "notepad.exe": "Notepad", "spotify.exe": "Spotify",
    "whatsapp.exe": "WhatsApp",
    "brave.exe": "Brave", "msedge.exe": "Microsoft Edge", "firefox.exe": "Mozilla Firefox",
    "opera.exe": "Opera", "vivaldi.exe": "Vivaldi",
}
_BACKGROUND_NAME = re.compile(
    r"\b(?:updaters?|updates?|helpers?|webview2?|background|services?|uninstallers?|installers?|"
    r"diagnostics?|runtime|brokers?|hosts?|elevation)\b"
)


def normalize_name(name: str) -> str:
    name = unicodedata.normalize("NFKC", name).casefold()
    return " ".join(re.sub(r"[^\w\u0900-\u097f]+", " ", name.replace("_", " ")).split())


def mentions(text: str, target: str) -> bool:
    target = normalize_name(target)
    return bool(target) and f" {target} " in f" {normalize_name(text)} "


def application_aliases(name: str) -> set[str]:
    normalized = normalize_name(name)
    return {normalized, *(alias for family in ALIASES if normalized in family for alias in family)}


@dataclass(frozen=True)
class Application:
    name: str
    target: str
    kind: ApplicationKind
    source: DiscoverySource
    alternate_names: tuple[str, ...] = ()
    registered_browser: bool = False
    machine_browser: bool = False

    @property
    def id(self) -> str:
        identity = f"{self.kind}\0{self.target.casefold()}"
        return "app_" + hashlib.sha256(identity.encode("utf-8", errors="surrogatepass")).hexdigest()[:32]

    def public(self) -> dict[str, str]:
        return {"app_id": self.id, "name": self.name, "kind": self.kind, "source": self.source}

    def names(self) -> set[str]:
        names = {normalize_name(name) for name in (self.name, *self.alternate_names)}
        for family in ALIASES:
            if names.intersection(family):
                names.update(family)
        return names

    def is_browser(self) -> bool:
        return self.registered_browser or bool(self.names() & BROWSER_NAMES)

    def is_user_facing(self) -> bool:
        if _BACKGROUND_NAME.search(normalize_name(self.name)):
            return False
        return (
            self.is_browser() or self.source in ("Start Menu", "Windows AppsFolder", "Known installation location")
            or PureWindowsPath(self.target).name.casefold() in KNOWN_NAMES
        )
