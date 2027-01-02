"""Offline intent benchmark statistics. Undefined metrics serialize as null."""

from statistics import mean, median


def metrics(rows):
    concrete = [row for row in rows if not row["ambiguous"]]
    multi = [row for row in concrete if len(row["groups"]) > 1]
    actions = [row for row in concrete if "conversation" not in row["groups"]]
    ambiguous = [row for row in rows if row["ambiguous"]]
    total_required = sum(len(row["groups"]) for row in concrete)
    contextual = [row for row in concrete if row["contextual"]]
    action_required = sum(len(row["groups"]) for row in actions)
    full_bytes = sum(row["full_bytes"] for row in rows)
    return {
        "samples": len(rows),
        "top_group_accuracy": sum(row["correct_top"] for row in concrete) / len(concrete) if concrete else None,
        "required_group_recall": sum(row["required_matched"] for row in concrete) / total_required if total_required else None,
        "action_capability_recall": sum(row["required_matched"] for row in actions)
                                    / action_required if action_required else None,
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
        "uncertainty_fallback_rate": sum(row["uncertain"] for row in rows) / len(rows) if rows else None,
        "mean_selected_tools": round(mean(row["tools"] for row in rows), 2) if rows else None,
        "mean_full_payload_bytes": round(mean(row["full_bytes"] for row in rows)) if rows else None,
        "mean_selected_payload_bytes": round(mean(row["selected_bytes"] for row in rows)) if rows else None,
        "payload_reduction": 1 - sum(row["selected_bytes"] for row in rows) / full_bytes if full_bytes else None,
        "warm_inference_ms_median": round(median(row["duration_ms"] for row in rows), 2) if rows else None,
        "warm_inference_ms_p95": round(sorted(row["duration_ms"] for row in rows)[(95 * len(rows) - 1) // 100], 2) if rows else None,
    }
