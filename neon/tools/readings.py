"""Format verified sensor readings without delegating arithmetic to a model."""

from decimal import Decimal, ROUND_HALF_UP
from datetime import datetime

from neon.llm.base import ToolResult
from neon.tools.reading_intent import READING_TOOLS
from neon.voice.tts.language import query_language

TWO_PLACES = Decimal("0.01")


def format_spoken_readings(results: tuple[ToolResult, ...], prompt: str) -> str | None:
    """Render verified current readings in the current query's language."""
    choose = reading_language(prompt)

    def number(value):
        return _decimal(value).rstrip("0").rstrip(".")

    def gib(value):
        return number(Decimal(value) / (1 << 30)) if type(value) is int and value >= 0 else None

    phrases = []
    for result in results:
        if not result.ok or not isinstance(result.value, dict):
            return None
        value = result.value
        percent = value.get("percent")
        if result.name in ("get_battery_status", "get_cpu_usage"):
            if type(percent) not in (int, float) or not 0 <= percent <= 100:
                return None
            if result.name == "get_battery_status":
                amount = number(percent)
                line = choose(f"Your battery is at {amount} percent", f"आपकी बैटरी {amount} प्रतिशत है",
                              f"Aapki battery {amount} percent hai")
                if value.get("charging") is True:
                    line += choose(" and currently charging", " और चार्ज हो रही है", " aur charge ho rahi hai")
                elif value.get("charging") is False:
                    line += choose(" and is not charging", " और चार्ज नहीं हो रही है", " aur charge nahi ho rahi hai")
                if value.get("ac_connected") is True and value.get("charging") is not True:
                    line += choose(". AC power is connected", "। AC पावर जुड़ी है", ". AC power judi hai")
                phrases.append(line + ".")
            else:
                amount = number(percent)
                line = choose(f"Your current CPU usage is {amount} percent", f"अभी CPU का उपयोग {amount} प्रतिशत है",
                              f"Abhi CPU usage {amount} percent hai")
                cores = value.get("logical_cores")
                if type(cores) is int and cores > 0:
                    line += choose(f", and your processor has {cores} logical {'core' if cores == 1 else 'cores'}",
                                   f"। आपके प्रोसेसर में {cores} लॉजिकल कोर हैं", f". Aapke processor mein {cores} logical cores hain")
                phrases.append(line + ".")
                physical, architecture = value.get("physical_cores"), value.get("architecture")
                if type(physical) is int and physical > 0 and architecture:
                    phrases.append(choose(f"The processor has {physical} physical cores and uses {architecture}.",
                                          f"प्रोसेसर में {physical} फ़िज़िकल कोर हैं और आर्किटेक्चर {architecture} है।",
                                          f"Processor mein {physical} physical cores hain. Architecture {architecture} hai."))
        elif result.name == "get_memory_usage":
            available, total = gib(value.get("available_bytes")), gib(value.get("total_bytes"))
            if available is None:
                return None
            line = choose(f"You have {available} gibibytes of available RAM", f"{available} GiB RAM उपलब्ध है",
                          f"{available} GiB RAM available hai")
            if total is not None:
                line += choose(f" out of {total} gibibytes total", f"। कुल RAM {total} GiB है", f". Kul RAM {total} GiB hai")
            phrases.append(line + ".")
        elif result.name == "get_local_time":
            raw_time = value.get("local_time")
            if not isinstance(raw_time, str):
                return None
            try:
                recorded = datetime.fromisoformat(raw_time)
            except ValueError:
                return None
            if recorded.utcoffset() is None:
                return None
            clock = recorded.time().isoformat()
            day = recorded.date().isoformat()
            offset = recorded.timetz().isoformat()[len(clock):]
            phrases.append(choose(f"The local time is {clock} on {day}, UTC{offset}.",
                                  f"स्थानीय समय {clock} है। तारीख {day} है, UTC{offset}।",
                                  f"Abhi local time {clock} hai. Tarikh {day} hai, UTC{offset}."))
        else:
            return None
    return " ".join(phrases) or None


def _decimal(value: int | float | Decimal) -> str:
    return f"{Decimal(str(value)).quantize(TWO_PLACES, rounding=ROUND_HALF_UP):,.2f}"


def reading_language(prompt: str):
    index = {"hi": 1, "hinglish": 2}.get(query_language(prompt), 0)

    def choose(english, hindi, hinglish):
        return (english, hindi, hinglish)[index]

    return choose


def format_readings(results: tuple[ToolResult, ...], prompt: str, *, detailed: bool = False) -> str | None:
    if not any(result.name in READING_TOOLS for result in results):
        return None
    choose = reading_language(prompt)
    unavailable = choose("unavailable", "उपलब्ध नहीं", "available nahi")

    def percent(value: int | float | None) -> str:
        return f"{_decimal(value)}%" if type(value) in (int, float) and 0 <= value <= 100 else unavailable

    def state(value: bool | None) -> str:
        if type(value) is not bool:
            return unavailable
        return choose("yes", "हाँ", "haan") if value else choose("no", "नहीं", "nahi")

    def ram(value: int | None) -> str:
        if type(value) is not int or value < 0:
            return unavailable
        binary = f"{_decimal(Decimal(value) / (1 << 30))} GiB"
        if detailed:
            return f"{binary} ({_decimal(Decimal(value) / 10**9)} GB, {value:,} bytes)"
        return binary

    labels = {
        "get_battery_status": choose("Battery", "बैटरी", "Battery ki sthiti"),
        "get_memory_usage": choose("RAM", "रैम", "RAM ki sthiti"),
        "get_cpu_usage": choose("CPU", "सीपीयू", "CPU ka istemal"),
        "get_local_time": choose("Local time", "स्थानीय समय", "Abhi ka local time"),
    }
    lines = []
    for result in results:
        label = labels.get(result.name)
        if label is None:
            continue
        if not result.ok:
            failed = choose("tool did not succeed", "टूल सफल नहीं हुआ", "tool safal nahi hua")
            lines.append(f"{label} · {unavailable} ({failed})")
            continue
        if not isinstance(result.value, dict):
            lines.append(f"{label} · {unavailable}")
            continue
        values = result.value
        if result.name == "get_battery_status":
            charging = choose("actively charging", "चार्ज हो रही है", "charge ho rahi hai")
            ac = choose("AC power connected", "एसी पावर जुड़ी है", "AC power judi hai")
            lines.append(
                f"{label} · {percent(values.get('percent'))} · "
                f"{charging}: {state(values.get('charging'))} · "
                f"{ac}: {state(values.get('ac_connected'))}"
            )
        elif result.name == "get_memory_usage":
            used, total, available = choose(("used", "total", "available"), ("उपयोग", "कुल", "उपलब्ध"),
                                            ("istemal mein", "kul", "available"))
            lines.append(
                f"{label} · {percent(values.get('percent'))} · "
                f"{ram(values.get('used_bytes'))} {used} · {ram(values.get('total_bytes'))} {total} · "
                f"{ram(values.get('available_bytes'))} {available}"
            )
        elif result.name == "get_cpu_usage":
            cores = values.get("logical_cores")
            core_label = choose("logical cores", "लॉजिकल कोर", "logical cores ki sankhya")
            count = cores if type(cores) is int and cores > 0 else unavailable
            line = f"{label} · {percent(values.get('percent'))} · {core_label}: {count}"
            if type(physical := values.get("physical_cores")) is int and physical > 0:
                line += f" · {physical} " + choose("physical cores", "फ़िज़िकल कोर", "physical cores")
            if isinstance(architecture := values.get("architecture"), str) and architecture:
                line += f" · {architecture}"
            lines.append(line)
        else:
            local_time = values.get("local_time")
            lines.append(f"{label} · {local_time if isinstance(local_time, str) else unavailable}")
    other = [result for result in results if result.name not in labels]
    if other:
        succeeded = sum(result.ok for result in other)
        summary = choose("Other tools succeeded", "अन्य टूल सफल", "Baaki tools safal hue")
        lines.append(f"{summary} · {succeeded}/{len(other)}")
    return "\n".join(lines)
