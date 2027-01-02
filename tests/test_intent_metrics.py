import json
import unittest

from scripts.intent_metrics import metrics


def sample(language="en", ambiguous=False):
    return dict(language=language, ambiguous=ambiguous, groups=[] if ambiguous else ["desktop"],
                contextual=False, correct_top=True, required_matched=int(not ambiguous),
                complete=True, uncertain=ambiguous, tools=2, full_bytes=100,
                selected_bytes=30, duration_ms=4)


class IntentMetricsTests(unittest.TestCase):
    def report(self, rows):
        return json.loads(json.dumps(metrics(rows), allow_nan=False))

    def test_empty(self):
        result = self.report([])
        for key in ("samples", "contextual_samples", "incorrect_routes"):
            self.assertEqual(result.pop(key), 0)
        self.assertTrue(all(value is None for value in result.values()))

    def test_single_concrete(self):
        result = self.report([sample()])
        self.assertEqual(result["required_group_recall"], 1)
        self.assertEqual(result["warm_inference_ms_p95"], 4)
        self.assertIsNone(result["ambiguous_fallback_rate"])

    def test_ambiguous_only(self):
        result = self.report([sample(ambiguous=True)])
        self.assertEqual(result["ambiguous_fallback_rate"], 1)
        self.assertIsNone(result["top_group_accuracy"])
        self.assertIsNone(result["required_group_recall"])

    def test_mixed_languages(self):
        rows = [sample(), sample("hi", True)]
        self.assertEqual(self.report(rows)["uncertainty_fallback_rate"], 0.5)
        counts = [self.report([r for r in rows if r["language"] == lang])["samples"]
                  for lang in ("en", "hi", "hinglish")]
        self.assertEqual(counts, [1, 1, 0])

    def test_zero_totals(self):
        result = self.report([dict(sample(), groups=[], required_matched=0, full_bytes=0, selected_bytes=0)])
        self.assertIsNone(result["action_capability_recall"])
        self.assertIsNone(result["payload_reduction"])
