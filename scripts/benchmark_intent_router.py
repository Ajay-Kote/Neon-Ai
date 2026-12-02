"""Offline held-out benchmark for the pinned intent model and Gemini SDK tool payloads."""

import argparse
from collections import Counter
from dataclasses import asdict, replace
from itertools import product
import json
from pathlib import Path
import platform
from statistics import mean, median
from time import perf_counter

import httpx
import psutil

from neon.core.agent import DESKTOP_PLAN, MANAGE_WINDOW, OPEN_APPLICATION
from neon.core.config import Settings
from neon.core.prompts import NEON_SYSTEM_PROMPT, tool_instructions
from neon.intent.assets import DEFAULT_MODEL_DIR, MODEL, REVISION, TOKENIZER
from neon.intent.examples import CAPABILITY_DESCRIPTIONS, EXAMPLES
from neon.intent.router import IntentRouter, Thresholds, select_groups
from neon.intent.selection import select_tools
from neon.llm.base import LLMRequest, Message
from neon.llm.gemini import GeminiProvider
from neon.tools.builtin import create_tool_registry
from scripts.gemini_diagnostic import mocked_response


def calibrate(router, cases, registry, tools):
    cached = [(case, *router.scores(case["text"])) for case in cases]
    def evaluate(thresholds):
        misses = risk = tool_count = 0
        counts = {}
        for case, scores, failure in cached:
            if failure:
                tool_count += len(tools)
                continue
            result = select_groups(scores, case["context"], thresholds)
            expected = set(case["groups"]) - {"conversation"}
            key = result.uncertain, result.groups
            if key not in counts:
                counts[key] = len(select_tools(tools, registry, result))
            misses += len(expected - result.groups) if not result.uncertain else 0
            risk += not result.uncertain and (case["ambiguous"] or "conversation" in case["groups"] and bool(counts[key]))
            tool_count += counts[key]
        return misses, risk, tool_count

    # Start conservatively. A per-group change is accepted only if it improves
    # the calibration objective lexicographically: recall, risk, then tools.
    grid = (Thresholds(*values, conversation_gap=.20, overrides=()) for values in product(
        (0.42, 0.50, 0.58, 0.66, 0.74), (0.04, 0.08, 0.12), (0.55, 0.64, 0.73),
        (0.05, 0.10, 0.15), (0.46, 0.54, 0.62), (0.68, 0.73, 0.78),
    ))
    best = min(grid, key=evaluate)
    best = min((replace(best, conversation_gap=gap) for gap in (.16, .20, .24, .28)), key=evaluate)
    best = min((replace(best, action_evidence=floor) for floor in (.08, .15, .23, .32, .4)), key=evaluate)
    for label in EXAMPLES:
        if sum(label in case["groups"] for case in cases) < 3 or label == "conversation":
            continue
        possibilities = [best, *(
            replace(best, overrides=(*best.overrides, (label, floor, margin)))
            for floor, margin in product(
                sorted({max(.38, best.action - .12), best.action - .06, best.action + .08, best.action}),
                (best.margin, max(.04, best.margin - .04), best.margin + .04),
            )
            if (floor, margin) != (best.action, best.margin)
        )]
        best = min(possibilities, key=evaluate)
    return best


def metrics(rows):
    concrete = [row for row in rows if not row["ambiguous"]]
    multi = [row for row in concrete if len(row["groups"]) > 1]
    actions = [row for row in concrete if "conversation" not in row["groups"]]
    ambiguous = [row for row in rows if row["ambiguous"]]
    total_required = sum(len(row["groups"]) for row in concrete)
    contextual = [row for row in concrete if row["contextual"]]
    return {
        "samples": len(rows),
        "top_group_accuracy": sum(row["correct_top"] for row in concrete) / len(concrete),
        "required_group_recall": sum(row["required_matched"] for row in concrete) / total_required,
        "action_capability_recall": sum(row["required_matched"] for row in actions)
                                    / sum(len(row["groups"]) for row in actions) if actions else None,
        "ambiguous_fallback_rate": sum(row["uncertain"] for row in ambiguous) / len(ambiguous) if ambiguous else None,
        "multi_intent_coverage": sum(row["complete"] for row in multi) / len(multi) if multi else None,
        "complete_multi_intents_without_fallback": sum(row["complete"] and not row["uncertain"] for row in multi)
                                                 / len(multi) if multi else None,
        "contextual_samples": len(contextual),
        "contextual_coverage": sum(row["complete"] for row in contextual) / len(contextual) if contextual else None,
        "contextual_without_fallback": sum(row["complete"] and not row["uncertain"] for row in contextual)
                                       / len(contextual) if contextual else None,
        "incorrect_routes": sum(not row["complete"] for row in concrete)
                            + sum(not row["uncertain"] for row in rows if row["ambiguous"]),
        "uncertainty_fallback_rate": sum(row["uncertain"] for row in rows) / len(rows),
        "mean_selected_tools": round(mean(row["tools"] for row in rows), 2),
        "mean_full_payload_bytes": round(mean(row["full_bytes"] for row in rows)),
        "mean_selected_payload_bytes": round(mean(row["selected_bytes"] for row in rows)),
        "payload_reduction": 1 - sum(row["selected_bytes"] for row in rows) / sum(row["full_bytes"] for row in rows),
        "warm_inference_ms_median": round(median(row["duration_ms"] for row in rows), 2),
        "warm_inference_ms_p95": round(sorted(row["duration_ms"] for row in rows)[(95 * len(rows) - 1) // 100], 2),
    }


def run(directory, cases, *, use_calibration=False, scorer="hybrid", action_head=True, legacy=False):
    registry = create_tool_registry()
    tools = (*registry.definitions(), OPEN_APPLICATION, MANAGE_WINDOW, DESKTOP_PLAN)
    # Keep instructions fixed within this benchmark to isolate schema bytes.
    instruction = NEON_SYSTEM_PROMPT + tool_instructions({tool.name for tool in tools})
    process = psutil.Process()
    rss_before = process.memory_info().rss
    router = IntentRouter(directory, scorer=scorer, action_head=action_head and not legacy, legacy_examples=legacy)
    cpu_before = process.cpu_times()
    started = perf_counter()
    cold = router.route(cases["calibration"][0]["text"])
    cold_ms = (perf_counter() - started) * 1000
    cpu_after = process.cpu_times()
    if not cold.ranked:
        raise RuntimeError(cold.reason)
    rss_loaded = process.memory_info().rss
    if use_calibration:
        router.thresholds = calibrate(router, cases["calibration"], registry, tools)
    recorded_bytes = []

    def local_http(request):
        recorded_bytes.append(len(request.content))
        return mocked_response(request)

    # SDK serialization only. The placeholder credential stays within MockTransport.
    provider = GeminiProvider(
        Settings(GEMINI_API_KEY="benchmark-placeholder", GEMINI_MODEL="gemini-3.1-flash-lite"),
        transport=httpx.MockTransport(local_http),
    )

    def payload_bytes(text, definitions):
        provider.generate(LLMRequest(messages=(Message(role="user", text=text),), system_instruction=instruction,
                                     tools=definitions, allow_tool_calls=bool(definitions)))
        return recorded_bytes[-1]

    rows = []
    warm_cpu_ms = 0
    try:
        for case in cases["held_out"]:
            cpu_start = process.cpu_times()
            result = router.route(case["text"], case["context"])
            cpu_end = process.cpu_times()
            warm_cpu_ms += (cpu_end.user + cpu_end.system - cpu_start.user - cpu_start.system) * 1000
            selected = select_tools(tools, registry, result)
            expected = set(case["groups"])
            matched = expected if result.uncertain else (
                (expected & result.groups) | ({"conversation"} & expected if not selected else set())
            )
            top = result.ranked[0][0] if result.ranked else None
            correct_top = top in expected or top == "contextual" and set(case["context"]) >= expected and bool(expected)
            rows.append({
                "language": case["language"], "groups": case["groups"], "ambiguous": case["ambiguous"],
                "contextual": bool(case["context"]),
                "decision": result.reason, "correct_top": correct_top, "required_matched": len(matched),
                "complete": matched == expected, "uncertain": result.uncertain, "tools": len(selected),
                "full_bytes": payload_bytes(case["text"], tools), "selected_bytes": payload_bytes(case["text"], selected),
                "duration_ms": result.duration_ms,
                "ranked": [(label, round(value, 4)) for label, value in result.ranked],
                "selected_groups": sorted(result.groups), "action_evidence": result.action_evidence,
            })
    finally:
        provider.close()
    return {
        "scorer": scorer, "action_head": router.action_head, "legacy": legacy,
        "model_revision": REVISION, "onnx_bytes": (directory / MODEL).stat().st_size,
        "tokenizer_bytes": (directory / TOKENIZER).stat().st_size,
        "cpu": platform.processor(), "logical_cpus": psutil.cpu_count(), "inference_threads": 2,
        "cold_ms": round(cold_ms, 2),
        "cold_cpu_ms": round((cpu_after.user + cpu_after.system - cpu_before.user - cpu_before.system) * 1000, 2),
        "rss_before_bytes": rss_before, "rss_loaded_bytes": rss_loaded,
        "rss_after_benchmark_bytes": process.memory_info().rss,
        "incremental_rss_mib": round((rss_loaded - rss_before) / (1024 ** 2), 2),
        "peak_working_set_bytes": getattr(process.memory_info(), "peak_wset", None),
        "mean_warm_cpu_ms": round(warm_cpu_ms / len(rows), 2),
        "baseline_tool_count": len(tools),
        "exemplars": len(router._training),
        "descriptions": sum(map(len, CAPABILITY_DESCRIPTIONS.values())) if scorer != "exemplar" else 0,
        "calibration_samples": len(cases["calibration"]), "thresholds": asdict(router.thresholds),
        "overall": metrics(rows),
        "languages": {language: metrics([row for row in rows if row["language"] == language])
                      for language in ("en", "hi", "hinglish")},
        "decisions": dict(Counter(row["decision"] for row in rows)),
        "case_diagnostics": [{"case": index + 1, "language": row["language"], "decision": row["decision"],
                              "top_correct": row["correct_top"], "covered": row["complete"], "tools": row["tools"],
                              "ranked": row["ranked"], "selected_groups": row["selected_groups"],
                              "action_evidence": row["action_evidence"]}
                             for index, row in enumerate(rows)],
        "incorrect_case_indices": [index + 1 for index, row in enumerate(rows)
                                  if not row["complete"] or row["ambiguous"] and not row["uncertain"]],
        "actual_token_savings": None,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, default=DEFAULT_MODEL_DIR)
    parser.add_argument("--calibrate", action="store_true", help="Select thresholds on calibration cases before scoring held-out cases.")
    parser.add_argument("--scorer", choices=("exemplar", "descriptions", "supervised", "hybrid"), default="hybrid")
    parser.add_argument("--no-action-head", action="store_true", help="Run the binary-head ablation.")
    parser.add_argument("--legacy", action="store_true", help="Run the Prompt 21.5 model and thresholds.")
    datasets = parser.add_mutually_exclusive_group()
    datasets.add_argument("--independent", action="store_true", help="Score the Prompt 21.5 independent examples.")
    datasets.add_argument("--safety", action="store_true", help="Score the separate safety holdout.")
    datasets.add_argument("--fresh", action="store_true", help="Score the frozen Prompt 21.5.1 independent set.")
    args = parser.parse_args()
    cases = json.loads(Path("benchmarks/intent_cases.json").read_text(encoding="utf-8"))
    cases["calibration"] += json.loads(Path("benchmarks/intent_safety_calibration.json").read_text(encoding="utf-8"))
    if args.independent or args.safety or args.fresh:
        dataset = ("intent_21_5_1_independent.json" if args.fresh else
                   "intent_safety_holdout.json" if args.safety else "intent_independent.json")
        cases["held_out"] = json.loads(Path("benchmarks", dataset).read_text(encoding="utf-8"))
    try:
        print(json.dumps(run(args.directory, cases, use_calibration=args.calibrate, scorer=args.scorer,
                             action_head=not args.no_action_head, legacy=args.legacy), indent=2))
    except (RuntimeError, OSError) as exc:
        parser.exit(1, f"Intent benchmark unavailable: {exc}\n")


if __name__ == "__main__":
    main()
