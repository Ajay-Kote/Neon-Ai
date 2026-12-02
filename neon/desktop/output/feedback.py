"""Local announcements and observed playback and display values."""

from neon.desktop.output.controls import BRIGHTNESS_TOOLS, OUTPUT_TOOLS
from neon.tools.readings import reading_language


def output_preview(name: str, prompt: str) -> str:
    choose = reading_language(prompt)
    if name == "mute_audio":
        return choose("Muting playback.", "प्लेबैक म्यूट कर रही हूँ।", "Playback mute kar rahi hoon.")
    if name == "unmute_audio":
        return choose("Unmuting playback.", "प्लेबैक अनम्यूट कर रही हूँ।", "Playback unmute kar rahi hoon.")
    if name in BRIGHTNESS_TOOLS:
        return choose("Adjusting brightness.", "ब्राइटनेस बदल रही हूँ।", "Brightness adjust kar rahi hoon.")
    return choose("Adjusting volume.", "वॉल्यूम बदल रही हूँ।", "Volume adjust kar rahi hoon.")


def format_output_outcomes(results, prompt: str) -> str | None:
    choose = reading_language(prompt)
    replies = []
    for result in results:
        if result.name not in OUTPUT_TOOLS or result.status == "duplicate":
            continue
        data = result.value if isinstance(result.value, dict) else {}
        if result.ok and "muted" in data:
            reply = (choose("Playback is muted.", "प्लेबैक म्यूट है।", "Playback mute hai.")
                     if data["muted"] else choose("Playback is unmuted.", "प्लेबैक अनम्यूट है।", "Playback unmute hai."))
        elif result.ok and "displays" in data:
            rows = []
            for row in data["displays"]:
                label = row["monitor"]
                if row["percent"] is None:
                    value = choose("unavailable", "उपलब्ध नहीं", "available nahi")
                else:
                    value = f"{row['percent']}%"
                rows.append(f"{label.capitalize()} ({row['kind']}) · {value}")
            reply = "\n".join(rows)
        elif result.ok and "percent" in data:
            percent = data["percent"]
            if result.name in BRIGHTNESS_TOOLS:
                reply = choose(f"Brightness is {percent}%.", f"ब्राइटनेस {percent}% है।", f"Brightness {percent}% hai.")
                if data.get("clamped") and percent == data.get("minimum"):
                    reply += choose(" That is the configured minimum.", " यह निर्धारित न्यूनतम है।",
                                    " Yeh configured minimum hai.")
            else:
                reply = choose(f"Volume is {percent}%.", f"वॉल्यूम {percent}% है।", f"Volume {percent}% hai.")
        elif data.get("reason") == "ambiguous_display":
            options = ", ".join(f"{display['monitor']} ({display['kind']})" for display in data["displays"])
            reply = choose(f"Repeat the request for one display. Available choices are {options}.",
                           f"एक डिस्प्ले के लिए अनुरोध दोहराएँ। विकल्प हैं {options}।",
                           f"Ek display ke liye request dobara bolein. Options hain {options}.")
        elif result.status == "unverified":
            reply = choose("Windows could not verify the change.", "Windows बदलाव की पुष्टि नहीं कर सका।",
                           "Windows change verify nahi kar saka.")
        elif result.status == "unsupported":
            reply = choose(result.error or "Windows output control is unavailable.", "यह Windows नियंत्रण उपलब्ध नहीं है।",
                           "Yeh Windows control available nahi hai.")
        elif result.status == "permission_denied":
            reply = choose("Ask directly for the playback or brightness change.", "वॉल्यूम या ब्राइटनेस बदलाव सीधे बताइए।",
                           "Playback ya brightness change seedhe batayein.")
        elif result.status == "invalid_parameters":
            reply = choose("Use a value from 0 to 100 and a valid monitor if needed.",
                           "0 से 100 तक का मान और ज़रूरत हो तो सही मॉनिटर बताइए।",
                           "0 se 100 tak ki value aur zarurat ho to sahi monitor batayein.")
        else:
            reply = choose(result.error or "The output request did not complete.", "अनुरोध पूरा नहीं हुआ।",
                           "Output request poori nahi hui.")
        replies.append(reply)
    return "\n".join(replies) if replies else None
