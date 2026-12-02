"""Render app launch outcomes from the local executor's evidence."""

from neon.llm.base import ToolResult
from neon.tools.readings import reading_language


def format_application_opening(name: str, prompt: str) -> str:
    return reading_language(prompt)(
        f"Opening {name}.", f"{name} खोल रही हूँ।", f"{name} open kar rahi hoon.",
    )


def format_application_resolution(result: ToolResult, prompt: str) -> str:
    choose = reading_language(prompt)
    data = result.value if isinstance(result.value, dict) else {}
    if data.get("match_status") == "category":
        names = ", ".join(app["name"] for app in data.get("applications", []))
        if names:
            return choose(f"Which browser? {names}.", f"कौन सा ब्राउज़र? {names}।", f"Kaun sa browser? {names}.")
        return choose("I couldn't find an installed browser.", "कोई इंस्टॉल किया हुआ ब्राउज़र नहीं मिला।",
                      "Koi installed browser nahi mila.")
    if data.get("match_status") == "ambiguous":
        choices = ", ".join(f"{app['name']} ({app['kind']}, {app['source']})" for app in data["applications"][:3])
        return choose(
            f"I found multiple matches. Which one should I open? {choices}.",
            f"एक से ज़्यादा ऐप मिले। कौन सा खोलूँ? {choices}।",
            f"Ek se zyada apps mile. Kaun sa kholun? {choices}.",
        )
    if result.status == "unsupported":
        return choose("Application launch requires Windows.", "ऐप खोलने के लिए Windows चाहिए।", "App kholne ke liye Windows chahiye.")
    if not result.ok:
        return choose(
            "App discovery failed. No application was launched.",
            "ऐप खोजने में समस्या आई। कोई ऐप नहीं खोला गया।",
            "App discovery fail hui. Koi app nahi khola gaya.",
        )
    suggestions = data.get("suggestions", [])
    if len(suggestions) == 1:
        name = suggestions[0]["name"]
        return choose(
            f"No exact match. Did you mean {name}?", f"सटीक मिलान नहीं मिला। क्या आपका मतलब {name} है?",
            f"Exact match nahi mila. Kya aap {name} keh rahe hain?",
        )
    if suggestions:
        names = ", ".join(app["name"] for app in suggestions)
        return choose(f"No exact match. Which app? {names}.", f"सटीक मिलान नहीं मिला। कौन सा ऐप? {names}।",
                      f"Exact match nahi mila. Kaun sa app? {names}.")
    return choose(
        "I couldn't find an exact match. Say or type the exact app name.",
        "सटीक मिलान नहीं मिला। ऐप का पूरा नाम बोलें या लिखें।",
        "Exact match nahi mila. App ka poora naam bolein ya type karein.",
    )


def format_application_request_failure(prompt: str, *, timeout: bool, deadline: bool) -> str:
    choose = reading_language(prompt)
    stopped = choose(
        "No application was launched.", "कोई ऐप नहीं खोला गया।", "Koi app nahi khola gaya.",
    )
    if deadline:
        reason = choose("The voice AI budget expired.", "वॉइस AI की समय सीमा खत्म हुई।", "Voice AI ki time limit khatam ho gayi.")
    elif timeout:
        reason = choose("The provider request timed out.", "प्रोवाइडर के अनुरोध की समय सीमा खत्म हुई।",
                        "Provider request time out ho gayi.")
    else:
        reason = choose("The AI request failed.", "AI अनुरोध विफल हुआ।", "AI request fail hui.")
    return f"{reason} {stopped}"


def format_application_launches(results: tuple[ToolResult, ...], prompt: str) -> str | None:
    choose = reading_language(prompt)
    messages = []
    for result in results:
        if result.name != "launch_application" or result.status == "duplicate":
            continue
        data = result.value if isinstance(result.value, dict) else {}
        app = data.get("application")
        name = app.get("name") if isinstance(app, dict) else None
        name = name or choose("The app", "ऐप", "App")
        evidence = data.get("verification")
        if evidence == "existing_window_focused" and result.ok:
            message = choose(f"{name} is in the foreground.", f"{name} सामने है।", f"{name} ab saamne hai.")
        elif evidence == "existing_windows_ambiguous":
            message = choose(f"Several {name} windows are open. Ask me to focus one.",
                             f"{name} की कई विंडो खुली हैं। एक विंडो चुनें।",
                             f"{name} ki kai windows khuli hain. Ek window choose karein.")
        elif evidence == "existing_window_not_focused":
            message = choose(f"Windows did not confirm focus on {name}.", f"{name} के फ़ोकस की पुष्टि नहीं हुई।",
                             f"{name} ke focus ki pushti nahi hui.")
        elif evidence == "new_window_unsupported":
            message = choose(f"Opening a new {name} window is unsupported.", f"{name} की नई विंडो समर्थित नहीं है।",
                             f"{name} ki nayi window supported nahi hai.")
        elif data.get("new_window") and evidence == "new_window_observed" and result.ok:
            message = choose(f"A new {name} window opened.", f"{name} की नई विंडो खुल गई।",
                             f"{name} ki nayi window khul gayi.")
        elif data.get("new_window") and result.status == "unverified":
            message = choose(f"Windows did not confirm a new {name} window.",
                             f"Windows ने {name} की नई विंडो की पुष्टि नहीं की।",
                             f"Windows ne {name} ki nayi window confirm nahi ki.")
        elif result.ok and data.get("launch_status") == "verified":
            message = choose(f"{name} launched.", f"{name} शुरू हो गया।", f"{name} khul gaya.")
        elif result.status == "unverified":
            message = choose(
                f"Windows received the request to open {name}. Startup is unverified.",
                f"Windows को {name} खोलने का अनुरोध मिला। ऐप खुलने की पुष्टि बाकी है।",
                f"Windows ko {name} kholne ki request mili. App khulne ki pushti abhi baaki hai.",
            )
        elif result.status == "confirmation_required":
            message = choose(
                f"{name} needs typed confirmation. Type the launch request in the terminal.",
                f"{name} के लिए टाइप करके पुष्टि चाहिए। टर्मिनल में अनुरोध लिखें।",
                f"{name} ke liye typed confirmation chahiye. Terminal mein launch request type karein.",
            )
        elif result.status == "permission_denied":
            if data.get("reason") == "request_mismatch":
                message = choose(
                    "Ask me directly to open one application by its exact name.",
                    "जिस ऐप को खोलना है, उसका सटीक नाम बताइए।",
                    "Jo app kholna hai, uska exact naam bataiye.",
                )
            else:
                message = choose("Launch was not authorized.", "ऐप खोलने की अनुमति नहीं मिली।", "App kholne ki permission nahi mili.")
        elif result.status == "cancelled":
            message = choose("Launch cancelled.", "ऐप खोलना रद्द हुआ।", "App kholna cancel ho gaya.")
        elif result.status == "invalid_parameters":
            message = choose(
                "Find the application again to get a valid ID.",
                "सही आईडी के लिए ऐप को दोबारा खोजें।",
                "Sahi ID ke liye app dobara dhoondhein.",
            )
        elif result.status == "unsupported":
            message = choose(
                "Application launch requires Windows.", "ऐप खोलने के लिए Windows चाहिए।", "App kholne ke liye Windows chahiye.",
            )
        else:
            message = choose(
                f"{name} could not be started.", f"{name} शुरू नहीं हो पाया।", f"{name} khul nahi paya.",
            )
        messages.append(message)
    return "\n".join(messages) if messages else None
