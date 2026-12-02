"""Local CPU embeddings and conservative capability selection."""

from dataclasses import dataclass
from pathlib import Path
import re
import unicodedata
from threading import Lock
from time import perf_counter

from neon.intent.assets import DEFAULT_MODEL_DIR, MODEL, TOKENIZER
from neon.intent.examples import CAPABILITY_DESCRIPTIONS, EXAMPLES, MULTI_EXAMPLES
from neon.intent.spoken_examples import SPOKEN_EXAMPLES, SPOKEN_MULTI_EXAMPLES

CONVERSATION = "conversation"
CONTEXTUAL = "contextual"
COMPLEX = "complex"
AMBIGUOUS = "ambiguous"
META = {CONVERSATION, CONTEXTUAL, COMPLEX, AMBIGUOUS}
TOOL_CAPABILITIES = frozenset(CAPABILITY_DESCRIPTIONS) - META
ACTION_EVIDENCE = "_action_evidence"
DEPENDENCIES = {
    "applications": {"windows"},
    "writing": {"applications", "windows", "clipboard"},
    "clipboard": {"writing"},
    "mouse": {"windows"},
    "file_management": {"file_discovery"},
}
# Segment boundaries separate coordinated clauses without identifying commands.
_LEGACY_SEGMENTS = re.compile(r"[,;\n.!?।]+|(?<!\w)(?:and|then|और|फिर|aur|phir)(?!\w)", re.I)
_SEGMENTS = re.compile(
    _LEGACY_SEGMENTS.pattern + r"|\b(?:also|followed by)\b|(?<=\bkarke)\s+|(?<=करके)\s+", re.I,
)
MAX_TEXT_CHARS = 1000


@dataclass(frozen=True)
class Thresholds:
    action: float = 0.42
    margin: float = 0.12
    conversation: float = 0.55
    additional: float = 0.10
    contextual: float = 0.46
    union: float = 0.68
    conversation_gap: float = 0.28
    action_evidence: float = 0.32
    overrides: tuple[tuple[str, float, float], ...] = (
        ("applications", 0.50, 0.12), ("audio", 0.38, 0.08),
        ("file_management", 0.50, 0.12), ("writing", 0.50, 0.12), ("clipboard", 0.36, 0.08),
    )

    def for_group(self, label):
        return next(((floor, margin) for group, floor, margin in self.overrides if group == label),
                    (self.action, self.margin))


@dataclass(frozen=True)
class Decision:
    ranked: tuple[tuple[str, float], ...]
    groups: frozenset[str]
    uncertain: bool
    reason: str
    duration_ms: float = 0.0
    action_evidence: float | None = None


class CPUEncoder:
    def __init__(self, directory: Path):
        if not all((directory / name).is_file() for name in (MODEL, TOKENIZER)):
            raise FileNotFoundError("Pinned intent model assets are missing.")
        import numpy as np
        import onnxruntime as ort
        from tokenizers import Tokenizer

        self.np = np
        self.tokenizer = Tokenizer.from_file(str(directory / TOKENIZER))
        self.tokenizer.enable_truncation(max_length=128)
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        options.inter_op_num_threads = 1
        options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        # Retain the quantized model without a second copy of packed weights.
        options.add_session_config_entry("session.disable_prepacking", "1")
        options.enable_cpu_mem_arena = False
        self.session = ort.InferenceSession(str(directory / MODEL), sess_options=options,
                                            providers=["CPUExecutionProvider"])
        self.inputs = {value.name for value in self.session.get_inputs()}
        self.pad_id = self.tokenizer.token_to_id("<pad>")
        if self.pad_id is None:
            raise ValueError("Pinned tokenizer is missing its padding token.")

    def encode(self, texts):
        np = self.np
        encoded = self.tokenizer.encode_batch(texts)
        if any(row.overflowing for row in encoded):
            raise ValueError("Intent input exceeds the tokenizer budget.")
        width = max(len(row.ids) for row in encoded)
        ids = np.full((len(encoded), width), self.pad_id, dtype=np.int64)
        mask = np.zeros_like(ids)
        for index, row in enumerate(encoded):
            ids[index, :len(row.ids)] = row.ids
            mask[index, :len(row.ids)] = 1
        inputs = {"input_ids": ids, "attention_mask": mask, "token_type_ids": np.zeros_like(ids)}
        tokens = self.session.run(["last_hidden_state"], {name: inputs[name] for name in self.inputs})[0]
        pooled = np.einsum("btd,bt->bd", tokens, mask.astype(np.float32)) / mask.sum(axis=1, keepdims=True)
        return (pooled / np.maximum(np.linalg.norm(pooled, axis=1, keepdims=True), 1e-12)).astype(np.float32)


def expand_groups(groups):
    result = set(groups)
    pending = list(result)
    while pending:
        for extra in DEPENDENCIES.get(pending.pop(), ()):
            if extra not in result:
                result.add(extra)
                pending.append(extra)
    return frozenset(result)


def normalize(text):
    # Local embedding input only. Preserve scripts, diacritics and joiners.
    return " ".join(unicodedata.normalize("NFKC", text).split())


def select_groups(scores, context, thresholds: Thresholds) -> Decision:
    """Select capabilities from scores without resolving targets or authorizing actions."""
    ranked = tuple(sorted(((label, score) for label, score in scores[0].items() if label != ACTION_EVIDENCE),
                          key=lambda entry: (-entry[1], entry[0])))
    top, confidence = ranked[0]
    runner_up = ranked[1][1]
    if top == AMBIGUOUS:
        return Decision(ranked, frozenset(), True, "ambiguous_intent")
    if top == CONTEXTUAL:
        if context and confidence >= thresholds.contextual:
            return Decision(ranked, expand_groups(context), False, "recent_context")
        return Decision(ranked, frozenset(), True, "missing_context" if not context else "uncertain_reference")
    if top == CONVERSATION:
        conflicting_clause = any(
            label not in {CONVERSATION, CONTEXTUAL} and value >= thresholds.action + thresholds.additional
            for row in scores[1:]
            for label, value in [max(((key, score) for key, score in row.items() if key != ACTION_EVIDENCE),
                                     key=lambda item: item[1])]
        )
        if (not conflicting_clause and scores[0].get(ACTION_EVIDENCE, -1) <= 0
                and confidence >= thresholds.conversation
                and confidence - runner_up >= thresholds.conversation_gap):
            return Decision(ranked, frozenset(), False, "conversation")
        return Decision(ranked, frozenset(), True, "ambiguous_conversation")

    concrete = [(label, value) for label, value in ranked if label not in META]
    best_label, best = concrete[0]
    floor, margin = thresholds.for_group(best_label)
    chat = scores[0].get(CONVERSATION, 0)
    action_evidence = scores[0].get(ACTION_EVIDENCE)
    if action_evidence is not None and action_evidence < thresholds.action_evidence:
        return Decision(ranked, frozenset(), True, "uncertain_action_head")
    if any(row.get(ACTION_EVIDENCE, 0) < 0 and row.get(CONVERSATION, 0) >= thresholds.action
           for row in scores[1:]):
        return Decision(ranked, frozenset(), True, "mixed_clause_intent")
    if chat >= thresholds.action and best - chat < thresholds.conversation_gap:
        return Decision(ranked, frozenset(), True, "competing_conversation")
    if best < floor:
        return Decision(ranked, frozenset(), True, "low_similarity")
    complex_score = scores[0].get(COMPLEX, 0)
    corroborates_multi = complex_score >= floor and complex_score >= best - margin * 2
    groups = {best_label}
    clause_winners = set()
    for index, row in enumerate(scores):
        items = sorted(((label, row[label]) for label, _ in concrete), key=lambda entry: -entry[1])
        winner, value = items[0]
        clause_floor, clause_margin = thresholds.for_group(winner)
        if value < clause_floor or (index and (
            row.get(AMBIGUOUS, 0) > value or row.get(ACTION_EVIDENCE, 1) < thresholds.action_evidence
        )):
            continue
        close = {label for label, score in items
                 if score >= thresholds.for_group(label)[0] and value - score <= thresholds.additional}
        if index and (value - items[1][1] >= clause_margin / 2 or close <= expand_groups({winner})):
            clause_winners.add(winner)
        groups.update(close)

    context_score = scores[0].get(CONTEXTUAL, 0)
    if context and context_score >= thresholds.contextual and context_score >= confidence - thresholds.margin:
        groups.update(context)
    if corroborates_multi:
        supported = {label for label, value in concrete
                     if value >= thresholds.for_group(label)[0] and best - value <= max(.08, margin * 2)}
        if len(supported) >= 2:
            groups.update(supported)
    if top == COMPLEX and len(clause_winners) < 2:
        # Compound requests without a reliable split can narrow only when
        # two candidate groups have evidence on the complete request.
        if not corroborates_multi or len(supported) < 2:
            return Decision(ranked, frozenset(), True, "complex")
    if top != COMPLEX and len(clause_winners) < 2 and confidence - runner_up < margin:
        # Only a small, credible set of action candidates can replace the
        # full fallback. Competing chat, generic or reference intent stays broad.
        likely = {label for label, value in concrete
                  if value >= thresholds.for_group(label)[0] and best - value <= margin}
        competing_meta = any(label in META and value > best - margin for label, value in ranked)
        if (best >= thresholds.union and not competing_meta and 2 <= len(likely | groups) <= 3):
            return Decision(ranked, expand_groups(likely | groups), False, "likely_group_union")
        return Decision(ranked, frozenset(), True, "small_margin")
    if len(groups) > 4:
        return Decision(ranked, frozenset(), True, "many_candidate_groups")
    return Decision(ranked, expand_groups(groups), False, "combined_groups" if len(groups) > 1 else "semantic_match")


class IntentRouter:
    def __init__(self, directory: Path | None = None, *, mode="observe", thresholds=Thresholds(), observer=None,
                 encoder_factory=CPUEncoder, scorer="hybrid", action_head=True, legacy_examples=False,
                 measure_payload=False):
        self.directory = directory or DEFAULT_MODEL_DIR
        self.mode = mode
        self.thresholds = thresholds
        self.observer = observer
        self.measure_payload = measure_payload
        self._factory = encoder_factory
        self._lock = Lock()
        self._encoder = None
        self._anchors = None
        self._load_failure = None
        self.scorer = scorer
        self.action_head = action_head
        self.legacy_examples = legacy_examples
        self._labels = tuple(EXAMPLES)
        self._training = tuple((normalize(text), (label,)) for label, examples in EXAMPLES.items() for text in examples)
        self._training += tuple((normalize(text), (*labels, COMPLEX)) for labels, examples in MULTI_EXAMPLES for text in examples)
        if not legacy_examples:
            self._training += tuple((normalize(text), (label,)) for label, examples in SPOKEN_EXAMPLES.items()
                                    for text in examples)
            self._training += tuple((normalize(text), (*labels, COMPLEX)) for labels, examples in SPOKEN_MULTI_EXAMPLES
                                    for text in examples)
        self._anchor_groups = None
        self._weights = self._center = self._prior = None
        self._action_weights = self._action_center = None

    def _load(self):
        if self._encoder is not None or self._load_failure is not None:
            return
        try:
            encoder = self._factory(self.directory)
            training = self._training
            if self.scorer != "exemplar":
                training += tuple((normalize(text), (label,)) for label, examples in CAPABILITY_DESCRIPTIONS.items()
                                  for text in examples)
            texts, labels = zip(*training)
            np = encoder.np
            # Cache only public labeled examples. Fit a regularized linear
            # multi-label head in the dual form, with no additional framework.
            self._anchors = np.concatenate([encoder.encode(list(texts[i:i + 16]))
                                           for i in range(0, len(texts), 16)])
            targets = np.array([[label in row for label in self._labels] for row in labels], dtype=np.float32)
            self._anchor_groups = tuple(targets[:, index].astype(bool) for index in range(len(self._labels)))
            if self.action_head:
                is_chat = targets[:, self._labels.index(CONVERSATION)].astype(bool)
                is_action = np.array([any(label not in META for label in row) for row in labels])
                use = is_chat | is_action
                vectors = self._anchors[use]
                outcomes = np.where(is_action[use], 1.0, -1.0).astype(np.float32)
                # Balance the binary head so the larger action corpus cannot dominate its intercept.
                balance = np.where(outcomes > 0, .5 / is_action.sum(), .5 / is_chat.sum()).astype(np.float32)
                self._action_center = balance @ vectors
                centered = vectors - self._action_center
                weighted = centered * np.sqrt(balance[:, None])
                gram = weighted.T @ weighted
                gram.flat[::len(gram) + 1] += .008
                self._action_weights = np.linalg.solve(gram, centered.T @ (balance * outcomes))
            if self.scorer in {"hybrid", "supervised"}:
                self._center = self._anchors.mean(axis=0)
                self._prior = targets.mean(axis=0)
                centered = self._anchors - self._center
                gram = centered @ centered.T
                gram.flat[::len(gram) + 1] += 0.65
                self._weights = centered.T @ np.linalg.solve(gram, targets - self._prior)
            self._encoder = encoder
        except FileNotFoundError:
            self._load_failure = "assets_unavailable"
        except ImportError:
            self._load_failure = "dependencies_unavailable"
        except Exception:
            self._load_failure = "model_load_failed"

    def scores(self, text):
        if len(text) > MAX_TEXT_CHARS:
            return (), "input_too_long"
        segments = _LEGACY_SEGMENTS if self.legacy_examples else _SEGMENTS
        chunks = list(dict.fromkeys(normalize(piece) for piece in segments.split(text) if piece.strip()))
        if len(chunks) > 4:
            return (), "many_clauses"
        with self._lock:
            self._load()
            if self._load_failure:
                return (), self._load_failure
            try:
                np = self._encoder.np
                inputs = [normalize(text)]
                if len(chunks) > 1 or self.legacy_examples:
                    inputs.extend(chunk for chunk in chunks if chunk != inputs[0])
                vectors = self._encoder.encode(inputs)
                similarities = vectors @ self._anchors.T
                cosine = np.stack([similarities[:, mask].max(axis=1) for mask in self._anchor_groups], axis=1)
                if self._weights is not None:
                    learned = np.clip((vectors - self._center) @ self._weights + self._prior, 0, 1)
                    values = learned if self.scorer == "supervised" else cosine * .7 + learned * .3
                else:
                    values = cosine
                labels = self._labels
                if self._action_weights is not None:
                    evidence = (vectors - self._action_center) @ self._action_weights
                    values = np.column_stack((values, evidence))
                    labels = (*labels, ACTION_EVIDENCE)
                if not np.isfinite(values).all():
                    return (), "invalid_embeddings"
                return tuple(dict(zip(labels, map(float, row), strict=True)) for row in values), None
            except Exception:
                return (), "inference_failed"

    def route(self, text, context=()):
        started = perf_counter()
        if self.mode == "off":
            return Decision((), frozenset(), True, "disabled")
        scores, failure = self.scores(text)
        result = select_groups(scores, context, self.thresholds) if not failure else Decision((), frozenset(), True, failure)
        return Decision(result.ranked, result.groups, result.uncertain, result.reason,
                        round((perf_counter() - started) * 1000, 2),
                        scores[0].get(ACTION_EVIDENCE) if not failure else None)

    def record(self, result, turn_id, full_count, selected_count, offered_count, **measurements):
        if self.observer is not None:
            self.observer({
                "event": "intent_routing", "turn_id": turn_id, "mode": self.mode, "scorer": self.scorer,
                "ranked": [(label, round(score, 4)) for label, score in result.ranked],
                "groups": sorted(result.groups), "uncertain": result.uncertain, "reason": result.reason,
                "duration_ms": result.duration_ms, "full_tool_count": full_count,
                "selected_tool_count": selected_count, "offered_tool_count": offered_count,
                "action_evidence": round(result.action_evidence, 4) if result.action_evidence is not None else None,
                **measurements,
            })

    def record_usage(self, turn_id, candidate, results, registry):
        if self.observer is None:
            return
        # Restrict names to known registry entries. Failed, denied and
        # successful results all matter for evaluating what the route exposed.
        registered = {tool.name: tool.capabilities for tool in registry.discover()}
        observed = {result.name for result in results if result.name in registered}
        succeeded = {result.name for result in results if result.ok and result.name in registered}
        self.observer({
            "event": "intent_tool_usage", "turn_id": turn_id, "mode": self.mode,
            "observed_tools": sorted(observed), "successful_tools": sorted(succeeded),
            "actual_groups": sorted({group for name in observed for group in registered[name]}),
            "tools_missing_from_candidate": sorted(observed - candidate),
        })
