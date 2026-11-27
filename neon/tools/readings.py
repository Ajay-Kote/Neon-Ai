"""Format verified sensor readings without delegating arithmetic to a model."""

from decimal import Decimal, ROUND_HALF_UP

from neon.llm.base import ToolResult
from neon.tools.reading_intent import READING_TOOLS

TWO_PLACES = Decimal("0.01")


def _decimal(value: int | float | Decimal) -> str:
    return f"{Decimal(str(value)).quantize(TWO_PLACES, rounding=ROUND_HALF_UP):,.2f}"


def format_readings(results: tuple[ToolResult, ...], prompt: str, *, detailed: bool = False) -> str | None:
    if not any(result.name in READING_TOOLS for result in results):
        return None
    hindi = any("\u0900" <= char <= "\u097f" for char in prompt)
    unavailable = "उपलब्ध नहीं" if hindi else "unavailable"

    def percent(value: int | float | None) -> str:
        return f"{_decimal(value)}%" if type(value) in (int, float) and 0 <= value <= 100 else unavailable

    def state(value: bool | None) -> str:
        if type(value) is not bool:
            return unavailable
        if hindi:
            return "हाँ" if value else "नहीं"
        return "yes" if value else "no"

    def ram(value: int | None) -> str:
        if type(value) is not int or value < 0:
            return unavailable
        binary = f"{_decimal(Decimal(value) / (1 << 30))} GiB"
        if detailed:
            return f"{binary} ({_decimal(Decimal(value) / 10**9)} GB, {value:,} bytes)"
        return binary

    labels = {
        "get_battery_status": "बैटरी" if hindi else "Battery",
        "get_memory_usage": "रैम" if hindi else "RAM",
        "get_cpu_usage": "सीपीयू" if hindi else "CPU",
        "get_local_time": "स्थानीय समय" if hindi else "Local time",
    }
    lines = []
    for result in results:
        label = labels.get(result.name)
        if label is None:
            continue
        if not result.ok:
            failed = "टूल सफल नहीं हुआ" if hindi else "tool did not succeed"
            lines.append(f"{label} · {unavailable} ({failed})")
            continue
        if not isinstance(result.value, dict):
            lines.append(f"{label} · {unavailable}")
            continue
        values = result.value
        if result.name == "get_battery_status":
            charging = "चार्ज हो रही है" if hindi else "actively charging"
            ac = "एसी पावर जुड़ी है" if hindi else "AC power connected"
            lines.append(
                f"{label} · {percent(values.get('percent'))} · "
                f"{charging}: {state(values.get('charging'))} · "
                f"{ac}: {state(values.get('ac_connected'))}"
            )
        elif result.name == "get_memory_usage":
            used, total, available = ("उपयोग", "कुल", "उपलब्ध") if hindi else ("used", "total", "available")
            lines.append(
                f"{label} · {percent(values.get('percent'))} · "
                f"{ram(values.get('used_bytes'))} {used} · {ram(values.get('total_bytes'))} {total} · "
                f"{ram(values.get('available_bytes'))} {available}"
            )
        elif result.name == "get_cpu_usage":
            cores = values.get("logical_cores")
            core_label = "लॉजिकल कोर" if hindi else "logical cores"
            count = cores if type(cores) is int and cores > 0 else unavailable
            lines.append(f"{label} · {percent(values.get('percent'))} · {core_label}: {count}")
        else:
            local_time = values.get("local_time")
            lines.append(f"{label} · {local_time if isinstance(local_time, str) else unavailable}")
    other = [result for result in results if result.name not in labels]
    if other:
        succeeded = sum(result.ok for result in other)
        summary = "अन्य टूल सफल" if hindi else "Other tools succeeded"
        lines.append(f"{summary} · {succeeded}/{len(other)}")
    return "\n".join(lines)
