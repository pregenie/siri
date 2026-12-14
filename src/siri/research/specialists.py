"""Local challenger trials. All measurements are advisory, never participant decisions."""

from __future__ import annotations

import importlib
from collections import Counter, defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

from siri.observations.episodes import EpisodeBatch, EpisodeClassifier

Values = NDArray[np.float64]
Labels = NDArray[np.int64]


def _window(a: Values) -> Values:
    if (
        a.ndim != 3
        or not a.shape[0]
        or a.shape[1] < 2
        or not a.shape[2]
        or not np.isfinite(a).all()
    ):
        raise ValueError("Complete finite [episodes, time, channels] windows required")
    return a


def spectral_bands(a: Values, bands: int = 50) -> Values:
    """Log energy in adjacent non-DC frequency bins for every channel."""
    power = np.abs(np.fft.rfft(_window(a), axis=1)[:, 1:]) ** 2
    if not 1 <= bands <= power.shape[1]:
        raise ValueError("Not enough frequency bins")
    starts = np.arange(bands) * power.shape[1] // bands
    return np.asarray(
        np.log1p(np.add.reduceat(power, starts, axis=1)).reshape(len(a), -1), dtype=float
    )


def _summary(a: Values) -> Values:
    return np.concatenate([a.mean(1), a.std(1), np.abs(np.diff(a, axis=1)).mean(1)], axis=1)


def magnitude(a: Values) -> Values:
    if _window(a).shape[-1] % 3:
        raise ValueError("Expected complete vector triples")
    return _summary(np.linalg.norm(a.reshape(len(a), a.shape[1], -1, 3), axis=3))


def _predict(x: Values, y: Labels, z: Values) -> Labels:
    names = tuple(f"component_{i}" for i in range(x.shape[1]))

    def batch(a: Values) -> EpisodeBatch:
        return EpisodeBatch(a[:, None, :], np.ones((len(a), 1), dtype=bool), names)

    labels = np.unique(y)
    probs = [
        EpisodeClassifier.fit(
            batch(x), (y == label).astype(np.int64), required_features=names
        ).predict(batch(z))
        for label in labels
    ]
    return np.asarray(labels[np.argmax(np.column_stack(probs), axis=1)], dtype=np.int64)


def sensor_comparison(
    train: Values,
    labels: Labels,
    test: Values,
    truth: Labels,
    *,
    vectors: bool,
    multirocket: bool = False,
) -> dict[str, dict[str, int]]:
    """Fixed split. Rotate only when the target is explicitly direction invariant."""
    if (
        _window(train).shape[1:] != _window(test).shape[1:]
        or labels.shape != (len(train),)
        or truth.shape != (len(test),)
        or len(np.unique(labels)) < 2
        or not np.isin(truth, np.unique(labels)).all()
    ):
        raise ValueError("Invalid sensor split or missing training class")
    windows = test
    methods: dict[str, Callable[[Values], Values]] = {
        "axis": _summary,
        "spectral": lambda a: spectral_bands(a, min(50, a.shape[1] // 2)),
    }
    if vectors:
        if test.shape[-1] % 3:
            raise ValueError("Expected complete axis triples")
        rotated = test.copy()
        rotated[:, :, 0::3] = -test[:, :, 1::3]
        rotated[:, :, 1::3] = test[:, :, 0::3]
        windows = np.concatenate((test, rotated))
        methods["magnitude"] = magnitude
    report: dict[str, dict[str, int]] = {}

    def record(key: str, pred: Labels) -> None:
        n = len(test)
        report[key] = dict(cases=n, errors=int(np.sum(pred[:n] != truth)))
        if vectors:
            changed = int(np.sum(pred[:n] != pred[n:]))
            report[key].update(rotated_errors=int(np.sum(pred[n:] != truth)), changed=changed)

    for name, transform in methods.items():
        record(name, _predict(transform(train), labels, transform(windows)))
    if multirocket:
        module = importlib.import_module("aeon.classification.convolution_based")
        ridge = importlib.import_module("sklearn.linear_model").RidgeClassifier(alpha=1.0)
        model = module.MultiRocketClassifier(
            n_kernels=168, n_jobs=1, random_state=42, estimator=ridge
        )
        model.fit(train.transpose(0, 2, 1), labels)
        record("multirocket", model.predict(windows.transpose(0, 2, 1)))
    return report


@dataclass(frozen=True)
class Commitment:
    """Pseudonymous, comparable events from one activity. Times are strict integer ticks."""

    event: str
    controller: str
    counterparty: str
    issued: int
    resolved: int
    fulfilled: bool | None
    verified: bool
    permitted: bool


def reliability_comparison(
    history: Sequence[Commitment], cutoff: int, *, boosting: bool = False
) -> dict[str, dict[str, float | int]]:
    """Predict independently resolved outcomes. No rating or identity is a feature."""
    unique: dict[str, Commitment] = {}
    for e in history:
        if not e.permitted or not e.verified or e.fulfilled is None:
            continue
        if (
            not e.event
            or not e.controller
            or not e.counterparty
            or e.resolved < e.issued
            or unique.setdefault(e.event, e) != e
        ):
            raise ValueError("Missing, disputed or chronologically invalid event")
    events = sorted(unique.values(), key=lambda e: e.issued)
    # Hold out entire future counterparties. Keep still-open outcomes out of the fit.
    held = {e.counterparty for e in events if e.issued >= cutoff}
    before = [e for e in events if e.resolved < cutoff and e.counterparty not in held]
    after = [e for e in events if e.issued >= cutoff]
    if not before or not after:
        raise ValueError("No disjoint history for comparison")

    known = sorted(before, key=lambda e: e.resolved)
    counts: Counter[str] = Counter()
    successes: Counter[str] = Counter()
    partners: dict[str, set[str]] = defaultdict(set)
    times: dict[str, set[int]] = defaultdict(set)
    rows = []
    cursor = 0
    for event in before + after:
        while cursor < len(known) and known[cursor].resolved < event.issued:
            done = known[cursor]
            counts[done.controller] += 1
            successes[done.controller] += int(done.fulfilled is True)
            partners[done.controller].add(done.counterparty)
            times[done.controller].add(done.issued)
            cursor += 1
        key = event.controller
        rows.append(
            [
                (successes[key] + 1) / (counts[key] + 2),
                float(counts[key]),
                float(len(partners[key])),
                float(len(times[key])),
            ]
        )
    z = np.asarray(rows[len(before) :])
    y = np.asarray([e.fulfilled for e in after], dtype=int)
    predictions = {"beta_binomial": z[:, 0]}
    if boosting:
        x = np.asarray(rows[: len(before)])
        train = np.asarray([e.fulfilled for e in before], dtype=int)
        if len(np.unique(train)) != 2:
            raise ValueError("Both outcomes required to fit the challenger")
        cls = importlib.import_module("sklearn.ensemble").HistGradientBoostingClassifier
        model = cls(
            max_iter=80, max_depth=4, learning_rate=0.06, early_stopping=False, random_state=42
        )
        predictions["boosting"] = model.fit(x, train).predict_proba(z)[:, 1]
    metrics: dict[str, dict[str, float | int]] = {}
    for subset, mask in (
        ("all", z[:, 1] >= 0),
        ("new", z[:, 1] == 0),
        ("short", (z[:, 1] > 0) & (z[:, 1] <= 5)),
        ("established", z[:, 1] > 5),
    ):
        if not np.any(mask):
            metrics[subset] = {"n": 0}
            continue
        metrics[subset] = {"n": int(mask.sum()), "observed": float(y[mask].mean())}
        for name, p in predictions.items():
            metrics[subset][name + "_brier"] = float(np.mean((y[mask] - p[mask]) ** 2))
            metrics[subset][name + "_mean"] = float(p[mask].mean())
    return metrics


def forecast_comparison(
    past: Values, future: Values, specialists: Mapping[str, Callable[[Values, int], Values]]
) -> dict[str, float]:
    """Freeze horizons before comparing local forecast engines on contiguous streams."""
    if (
        past.ndim != 2
        or future.ndim != 2
        or not len(past)
        or not len(future)
        or past.shape[1] != future.shape[1]
        or not past.shape[1]
        or "persistence" in specialists
        or not np.isfinite(past).all()
        or not np.isfinite(future).all()
    ):
        raise ValueError("Invalid chronological forecast comparison")
    result = {"persistence": float(np.abs(past[-1] - future).mean())}
    for key, predict in specialists.items():
        pred = np.asarray(predict(past.copy(), len(future)), float)
        if pred.shape != future.shape or not np.isfinite(pred).all():
            raise ValueError("Incomplete forecast")
        result[key] = float(np.abs(pred - future).mean())
    return result


@dataclass(frozen=True)
class Passage:
    """Only an independently checked, current source may supply a corroborating vote."""

    text: str
    origin: str
    verified: bool
    current: bool


def evidence_comparison(
    claim: str,
    passages: Sequence[Passage],
    *,
    embed: Callable[[Sequence[str]], Values],
    classify: Callable[[str, str], str],
    k: int = 5,
    required: int = 2,
) -> dict[str, object]:
    """Compare lexical vs dense retrieval with the same three-way entailment reader."""
    if not claim.strip() or min(k, required) < 1:
        raise ValueError("A claim, positive retrieval depth and quorum are required")
    eligible = [
        p for p in passages if p.verified and p.current and p.origin.strip() and p.text.strip()
    ]
    if not eligible:
        return {"lexical": "unresolved", "dense": "unresolved", "eligible_origins": 0}
    vectors = np.asarray(embed([claim, *[p.text for p in eligible]]), dtype=float)
    if vectors.ndim != 2 or len(vectors) != len(eligible) + 1 or not np.isfinite(vectors).all():
        raise ValueError("Missing or invalid retrieval features")
    norms = np.linalg.norm(vectors, axis=1)
    if np.any(norms == 0):
        raise ValueError("Zero length embedding")
    vectors = vectors / norms[:, None]
    query = set(claim.casefold().split())
    lexical = [len(query & set(p.text.casefold().split())) for p in eligible]
    dense = (vectors[1:] @ vectors[0]).tolist()
    # Check conflicts across the full supplied record. Ranking must never hide dissent.
    verdicts = [classify(p.text, claim) for p in eligible]
    if not set(verdicts) <= {"supported", "refuted", "unresolved"}:
        raise ValueError("Invalid reader verdict")

    def decide(scores: Sequence[float]) -> str:
        decisive = set(verdicts) - {"unresolved"}
        if len(decisive) != 1:
            return "unresolved"
        chosen = sorted(range(len(eligible)), key=lambda i: scores[i], reverse=True)[:k]
        origins = {eligible[i].origin for i in chosen if verdicts[i] in decisive}
        return next(iter(decisive)) if len(origins) >= required else "unresolved"

    return {
        "lexical": decide(lexical),
        "dense": decide(dense),
        "eligible_origins": len({p.origin for p in eligible}),
    }


def local_readers(
    embedding_path: Path, nli_path: Path
) -> tuple[Callable[[Sequence[str]], Values], Callable[[str, str], str]]:
    """Optional local BGE and NLI-DeBERTa checkpoints. Use safetensors and explicit labels."""
    if not embedding_path.is_dir() or not nli_path.is_dir():
        raise ValueError("Both checkpoints must be local directories")
    hf = importlib.import_module("transformers")
    torch = importlib.import_module("torch")
    opts = dict(local_files_only=True, trust_remote_code=False)
    embed_tok = hf.AutoTokenizer.from_pretrained(embedding_path, **opts)
    nli_tok = hf.AutoTokenizer.from_pretrained(nli_path, **opts)
    encoder = hf.AutoModel.from_pretrained(embedding_path, use_safetensors=True, **opts).eval()
    reader = hf.AutoModelForSequenceClassification.from_pretrained(
        nli_path, use_safetensors=True, **opts
    ).eval()
    labels = {i: str(s).casefold() for i, s in reader.config.id2label.items()}
    meanings = {"entailment": "supported", "contradiction": "refuted", "neutral": "unresolved"}
    if set(labels.values()) != set(meanings):
        raise ValueError("Unrecognized entailment labels. Never infer a label from its position.")

    def embed(texts: Sequence[str]) -> Values:
        with torch.inference_mode():
            batch = embed_tok(list(texts), padding=True, return_tensors="pt")
            return np.asarray(encoder(**batch).last_hidden_state[:, 0].float().numpy(), dtype=float)

    def classify(text: str, claim: str) -> str:
        with torch.inference_mode():
            batch = nli_tok(text, claim, return_tensors="pt")
            choice = int(reader(**batch).logits[0].argmax().item())
            return meanings[labels[choice]]

    return embed, classify


def chronos_forecaster(pipeline: Any) -> Callable[[Values, int], Values]:
    """Adapt an already-loaded Chronos-2 pipeline to the forward-only comparison."""

    def predict(past: Values, horizon: int) -> Values:
        _, point = pipeline.predict_quantiles(
            inputs=[past.T.copy()], prediction_length=horizon, quantile_levels=[0.5]
        )
        return np.asarray(point[0].detach().cpu().numpy().T, dtype=float)

    return predict


def ttm_forecaster(model: Any) -> Callable[[Values, int], Values]:
    """An already-loaded TinyTimeMixer with matching context, channels and horizon."""

    def predict(past: Values, horizon: int) -> Values:
        torch = importlib.import_module("torch")
        weights = next(model.parameters())
        with torch.inference_mode():
            data = torch.as_tensor(past[None, :, :], device=weights.device, dtype=weights.dtype)
            result = model.eval()(past_values=data).prediction_outputs
            return np.asarray(result[0, :horizon].detach().float().cpu().numpy(), dtype=float)

    return predict


def signed_link_review(
    model: Any, features: Values, positive: Labels, negative: Labels, withheld: Labels
) -> Values:
    """Apply a fitted SignedGCN on earlier edges only. Return link log scores for review."""
    if features.ndim != 2 or not features.size or not np.isfinite(features).all():
        raise ValueError("Expected a finite node feature matrix")
    seen: set[tuple[int, int]] = set()
    for pairs in (positive, negative, withheld):
        if (
            pairs.ndim != 2
            or pairs.shape[0] != 2
            or not pairs.shape[1]
            or pairs.dtype.kind not in "iu"
            or pairs.min() < 0
            or pairs.max() >= len(features)
        ):
            raise ValueError("Expected a nonempty pair of valid node index rows")
        for u, v in pairs.T:
            edge = (int(u), int(v))
            if u == v or edge in seen:
                raise ValueError("Repeated, self or leaked link")
            seen.add(edge)
    torch = importlib.import_module("torch")
    weights = next(model.parameters())
    with torch.inference_mode():
        nodes = torch.as_tensor(features, device=weights.device, dtype=weights.dtype)
        pos, neg, probe = [
            torch.as_tensor(t, dtype=torch.long, device=weights.device)
            for t in (positive, negative, withheld)
        ]
        embedding = model.eval()(nodes, pos, neg)
        log_scores = model.discriminate(embedding, probe)
        result = np.asarray(log_scores.detach().float().cpu().numpy(), dtype=float)
    if result.shape != (withheld.shape[1], 3) or not np.isfinite(result).all():
        raise ValueError("Invalid signed graph output")
    return result
