"""Local announcements and verified window outcomes."""

from neon.desktop.windows.service import WINDOW_TOOLS
from neon.tools.readings import reading_language

_PREVIEW = {
    "focus": ("Switching to {name}.", "{name} सामने ला रही हूँ।", "{name} par switch kar rahi hoon."),
    "minimize": ("Minimizing {name}.", "{name} छोटा कर रही हूँ।", "{name} minimize kar rahi hoon."),
    "maximize": ("Maximizing {name}.", "{name} बड़ा कर रही हूँ।", "{name} maximize kar rahi hoon."),
    "restore": ("Restoring {name}.", "{name} बहाल कर रही हूँ।", "{name} restore kar rahi hoon."),
    "close": ("Closing {name}.", "{name} बंद कर रही हूँ।", "{name} close kar rahi hoon."),
    "desktop": ("Showing the desktop.", "डेस्कटॉप दिखा रही हूँ।", "Desktop dikha rahi hoon."),
}
_OUTCOME = {
    "focus": ("{name} is in the foreground.", "{name} सामने है।", "{name} ab saamne hai."),
    "minimize": ("{name} is minimized.", "{name} छोटा हो गया।", "{name} minimize ho gaya."),
    "maximize": ("{name} is maximized.", "{name} बड़ा हो गया।", "{name} maximize ho gaya."),
    "restore": ("{name} is restored.", "{name} बहाल हो गया।", "{name} restore ho gaya."),
    "close": ("The {name} window closed.", "{name} की विंडो बंद हो गई।", "{name} ki window band ho gayi."),
    "desktop": ("The visible app windows are minimized.", "दिख रही ऐप विंडो छोटी हो गईं।",
                "Dikh rahi app windows minimize ho gayi hain."),
}


def window_preview(action: str, name: str, prompt: str) -> str:
    return reading_language(prompt)(*_PREVIEW[action]).format(name=name)


def format_window_outcomes(results, prompt: str) -> str | None:
    choose = reading_language(prompt)
    replies = []
    for result in results:
        action = WINDOW_TOOLS.get(result.name)
        if action is None or result.status == "duplicate":
            continue
        data = result.value if isinstance(result.value, dict) else {}
        app = data.get("application") or {}
        name = app.get("name") or choose("the window", "विंडो", "window")
        if result.ok and data.get("verification"):
            reply = choose(*_OUTCOME[action]).format(name=name)
        elif result.status is None and result.error:
            reply = result.error
        elif result.status == "confirmation_required":
            reply = choose("Type the close request in the terminal to confirm.", "पुष्टि के लिए टर्मिनल में अनुरोध लिखें।",
                           "Confirm karne ke liye terminal mein close request type karein.")
        elif result.status == "unverified" and action == "close":
            reply = choose("Windows has not confirmed closure. Check for a save prompt.",
                           "विंडो बंद होने की पुष्टि नहीं हुई। सेव करने का संदेश देखें।",
                           "Window close hone ki pushti nahi hui. Save prompt check karein.")
        elif result.status == "unverified" and action == "focus":
            reply = choose("Windows did not confirm focus. You can select the window from the taskbar.",
                           "Windows ने फ़ोकस की पुष्टि नहीं की। टास्कबार से विंडो चुनें।",
                           "Windows ne focus confirm nahi kiya. Taskbar se window select karein.")
        elif result.status == "invalid_parameters" or data.get("verification") == "stale_or_inaccessible":
            reply = choose("That window changed or is unavailable. Find it again.",
                           "वह विंडो बदल गई या उपलब्ध नहीं है। फिर से खोजें।",
                           "Window badal gayi ya available nahi hai. Dobara dhoondhein.")
        elif result.status == "permission_denied":
            reply = choose("The requested window action was not authorized.", "विंडो कार्रवाई अधिकृत नहीं हुई।",
                           "Window action authorize nahi hua.")
            if data.get("reason") == "request_mismatch":
                reply += choose(" Name the app and action directly.", " ऐप और कार्रवाई सीधे बताइए।",
                                " App aur action seedhe batayein.")
        elif result.status == "unsupported":
            reply = choose("Windows window management is unavailable here.", "यहाँ Windows विंडो नियंत्रण उपलब्ध नहीं है।",
                           "Yahan Windows window control available nahi hai.")
        else:
            reply = choose("Windows did not verify the requested window state.", "Windows ने विंडो की स्थिति की पुष्टि नहीं की।",
                           "Windows ne requested window state ki pushti nahi ki.")
        replies.append(reply)
    return "\n".join(replies) if replies else None


def format_window_observations(results, prompt: str) -> str | None:
    """Describe the requested post-action observations using local results."""
    choose = reading_language(prompt)
    replies = []
    for result in results:
        if not result.ok or not isinstance(result.value, dict):
            replies.append(choose("Windows could not verify the current window information.",
                                  "Windows वर्तमान विंडो जानकारी की पुष्टि नहीं कर सका।",
                                  "Windows current window ki jankari verify nahi kar saka."))
            continue
        if result.name == "get_active_window":
            window = result.value.get("window")
            if window:
                name = window["application"]
                replies.append(choose(f"Foreground window: {name}.", f"सामने की विंडो: {name}।",
                                      f"Saamne ki window: {name}."))
            else:
                replies.append(choose("No foreground app window was observed.", "सामने कोई ऐप विंडो नहीं मिली।",
                                      "Saamne koi app window nahi mili."))
            continue
        for minimized, label in ((False, choose("Visible windows", "दिख रही विंडो", "Dikh rahi windows")),
                                 (True, choose("Minimized windows", "छोटी की गई विंडो", "Minimized windows"))):
            windows = [f"{item['application']} ({item['state']})" for item in result.value["windows"]
                       if (item["state"] == "minimized") == minimized]
            if windows or not minimized:
                replies.append(f"{label}: {', '.join(windows) or choose('none observed', 'कोई नहीं मिली', 'koi nahi mili')}.")
        if result.value.get("more_windows") or not result.value.get("complete"):
            replies.append(choose("The window list is incomplete.", "विंडो सूची अधूरी है।",
                                  "Window list poori nahi hai."))
    return "\n".join(replies) if replies else None
