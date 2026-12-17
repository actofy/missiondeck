"""Decisions the architecture left open, now fixed for this repo.

A flow spec is version 1: a shape and the stage list. Allocation uses one pseudo success and one pseudo failure
until a variant has enough posts, then the mean of that prior. One post in five stays a control.
"""
SHAPES = frozenset({"watch", "publish", "handoff"})


def check_spec(spec: dict) -> None:
    if not isinstance(spec, dict) or spec.get("schema_version") != 1:
        raise ValueError("A flow spec is version 1.")
    if spec.get("shape") not in SHAPES:
        raise ValueError("A flow shape is watch, publish or handoff.")
    stages = spec.get("stages")
    if not isinstance(stages, list) or not stages or not all(isinstance(s, str) and s for s in stages):
        raise ValueError("A flow spec names its stages.")


def allocate(variants: list[dict], *, start_at: int = 10, new_share: float = 0.3, control_every: int = 5) -> dict:
    """Share of the next posts. `variants` are {id, posts, successes}. Control is always 1 in `control_every`."""
    control = 1 / control_every
    rest = 1 - control
    if not variants or any(int(v.get("posts") or 0) < start_at for v in variants):
        return {"mode": "fixed", "control": control, "new": rest * new_share, "variants": {v["id"]: rest * (1 - new_share) / len(variants) for v in variants} if variants else {}}
    weights = []
    for v in variants:
        posts, successes = int(v["posts"]), int(v.get("successes") or 0)
        weights.append((v["id"], (1 + successes) / (2 + posts)))
    total = sum(w for _, w in weights) or 1
    return {"mode": "prior", "control": control, "new": 0, "variants": {i: rest * w / total for i, w in weights}}
