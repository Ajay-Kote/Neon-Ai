"""Aggregate local provider metadata without reading request or response bodies."""

import argparse
from collections import defaultdict, deque
from datetime import datetime, timezone
import json
from pathlib import Path
from statistics import mean

COUNTERS = ("input_tokens", "output_tokens", "cached_input_tokens", "thinking_tokens", "total_tokens")


def read_events(path):
    if not path.is_file():
        return
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict):
                yield row


def event_time(row, key="timestamp"):
    try:
        date = datetime.fromisoformat(row[key])
        return date.astimezone(timezone.utc) if date.tzinfo is not None else None
    except (KeyError, TypeError, ValueError):
        return None


def generation(row):
    return row.get("event") == "http_attempt" and row.get("operation") in {"generate", "stream"}


def number(value):
    return value if type(value) is int and value >= 0 else None


def attempt_key(row):
    return tuple(row.get(key) for key in ("session_id", "request_id", "provider", "model", "attempt"))


def summarize(rows, *, include_peaks=False):
    attempts = [row for row in rows if generation(row)]
    usages = [row.get("token_usage") or {} for row in attempts]
    totals = {key: [value for usage in usages if (value := number(usage.get(key))) is not None] for key in COUNTERS}
    durations = [row["duration_ms"] for row in attempts if type(row.get("duration_ms")) in (int, float)]
    turns = {(row.get("session_id"), row["turn_id"]) for row in attempts if row.get("turn_id")}
    reporting_turns = {
        (row.get("session_id"), row["turn_id"]) for row, usage in zip(attempts, usages)
        if row.get("turn_id") and number(usage.get("total_tokens")) is not None
    }
    turn_token_total = sum(usage["total_tokens"] for row, usage in zip(attempts, usages)
                           if row.get("turn_id") and number(usage.get("total_tokens")) is not None)
    result = {
        "confirmed_api_requests": sum(number(row.get("http_requests_sent")) or 0 for row in rows
                                      if row.get("event") == "http_attempt"),
        "generation_attempts": len(attempts),
        "confirmed_generation_requests": sum(number(row.get("http_requests_sent")) or 0 for row in attempts),
        "generation_send_unknown": sum(row.get("http_sent") is None and bool(row.get("http_requests_built")) for row in attempts),
        "generation_retry_attempts": sum((number(row.get("attempt")) or 1) > 1 for row in attempts),
        "continuation_attempts": sum(bool(row.get("continuation_rounds")) for row in attempts),
        "provider_fallback_attempts": sum(row.get("event") == "fallback" for row in rows),
        "model_fallback_attempts": sum(row.get("event") == "model_fallback" for row in rows),
        "observed_turns": len(turns),
        "turns_reporting_total_tokens": len(reporting_turns),
        "average_reported_tokens_per_reporting_turn": round(turn_token_total / len(reporting_turns), 2)
                                                       if reporting_turns else None,
        "average_generation_attempt_latency_ms": round(mean(durations), 2) if durations else None,
        "reported_tokens": {key: sum(values) if values else None for key, values in totals.items()},
        "attempts_reporting_field": {key: len(values) for key, values in totals.items()},
    }
    if include_peaks:
        window = deque()
        requests = tokens = peak_requests = peak_tokens = 0
        timed = sorted((timestamp, index, row) for index, row in enumerate(attempts)
                       if (timestamp := event_time(row, "request_started_at") or event_time(row)) is not None)
        for timestamp, _, row in timed:
            now = timestamp.timestamp()
            while window and window[0][0] <= now - 60:
                _, past_requests, past_tokens = window.popleft()
                requests -= past_requests
                tokens -= past_tokens
            sent = number(row.get("http_requests_sent")) or 0
            used = number((row.get("token_usage") or {}).get("total_tokens")) or 0
            window.append((now, sent, used))
            requests += sent
            tokens += used
            peak_requests, peak_tokens = max(peak_requests, requests), max(peak_tokens, tokens)
        result["peak_confirmed_generation_requests_per_rolling_minute"] = peak_requests
        result["peak_reported_total_tokens_per_rolling_minute"] = peak_tokens if totals["total_tokens"] else None
    return result


def intent_summary(rows):
    proposals = {row.get("turn_id"): row for row in rows if row.get("event") == "intent_routing" and row.get("turn_id")}
    used = {row.get("turn_id"): row for row in rows if row.get("event") == "intent_tool_usage" and row.get("turn_id")}
    compared = [(row, used[turn]) for turn, row in proposals.items() if turn in used]
    return {
        "proposals": len(proposals),
        "compared_with_observed_tools": len(compared),
        "confident_proposals_covering_observed_tools": sum(not row.get("uncertain")
            and not actual.get("tools_missing_from_candidate") for row, actual in compared),
        "missed_observed_tools": sum(bool(actual.get("tools_missing_from_candidate")) for _, actual in compared),
        "uncertain_full_fallbacks": sum(bool(row.get("uncertain")) for row in proposals.values()),
        "proposed_tool_count_reduction": sum(
            max(0, row["full_tool_count"] - row["selected_tool_count"]) for row in proposals.values()
            if type(row.get("full_tool_count")) is int and type(row.get("selected_tool_count")) is int
        ),
    }


def report(diagnostics, audit=(), *, request_limit=None, token_limit=None):
    rows = []
    seen = set()
    for row in diagnostics:
        if generation(row) and row.get("request_id"):
            key = attempt_key(row)
            if key in seen:
                continue
            seen.add(key)
        rows.append(row)
    rows.extend(row for row in audit if row.get("event") in {"fallback", "model_fallback"})
    by_day, by_session, by_request, by_turn = (defaultdict(list) for _ in range(4))
    for row in rows:
        stamp = event_time(row)
        session = row.get("session_id") or "legacy-unidentified"
        if stamp is not None:
            by_day[stamp.date().isoformat()].append(row)
        by_session[session].append(row)
        if row.get("request_id"):
            by_request[f"{session}/{row['request_id']}"].append(row)
        if row.get("turn_id"):
            by_turn[f"{session}/{row['turn_id']}"].append(row)
    days = {key: summarize(group, include_peaks=True) for key, group in sorted(by_day.items())}
    for day in days.values():
        total = day["reported_tokens"]["total_tokens"]
        day["configured_daily_generation_requests"] = request_limit
        day["configured_daily_tokens"] = token_limit
        day["estimated_remaining_local_generation_requests"] = (
            max(0, request_limit - day["confirmed_generation_requests"] - day["generation_send_unknown"])
            if request_limit is not None else None
        )
        day["estimated_remaining_local_tokens"] = (
            max(0, token_limit - total) if token_limit is not None and total is not None else None
        )
    return {
        "scope": "locally observed LLM traffic, not account-wide; token components may overlap",
        "days_utc": days,
        "sessions": {key: summarize(group) for key, group in by_session.items()},
        "requests": {key: summarize(group) for key, group in by_request.items()},
        "turns": {key: summarize(group) for key, group in by_turn.items()},
        "intent_observation": intent_summary(rows),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--diagnostics", type=Path, default=Path("logs/provider-requests-diagnostics.jsonl"))
    parser.add_argument("--audit", type=Path, default=Path("logs/provider-requests.jsonl"))
    parser.add_argument("--provider", choices=("gemini", "groq", "openrouter"))
    parser.add_argument("--daily-generation-limit", type=int)
    parser.add_argument("--daily-token-limit", type=int)
    args = parser.parse_args()
    if any(value is not None and value < 0 for value in (args.daily_generation_limit, args.daily_token_limit)):
        parser.error("Daily limits must be nonnegative.")
    def selected(path):
        return (row for row in read_events(path) if not args.provider or row.get("provider") == args.provider)

    print(json.dumps(report(selected(args.diagnostics), selected(args.audit),
                            request_limit=args.daily_generation_limit, token_limit=args.daily_token_limit), indent=2))


if __name__ == "__main__":
    main()
