"""IDs and digests from the architecture. One function each, so a retry hashes the same bytes."""
import hashlib
import json


def canonical(value) -> str:
    """Canonical JSON: keys sorted, UTF-8, no extra whitespace."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def digest(value) -> str:
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def _ident(prefix: str, material: str) -> str:
    return prefix + hashlib.sha256(material.encode()).hexdigest()[:20]


def run_id(workspace: str, app: str, flow: str, subject: str, period: str, generation: int) -> str:
    """Also the Temporal workflow id. A closed run keeps this id; a deliberate rerun takes a new generation."""
    return _ident("r_", "\n".join((workspace, app, flow, subject or "-", period or "-", str(generation))))


def step_id(run: str, slug: str, item: str, input_rev: int) -> str:
    return _ident("s_", "\n".join((run, slug, item or "-", str(input_rev))))


def effect_id(step: str, operation: str, ordinal: int, request_digest: str | None = None) -> str:
    """A post, store write or email omits the request digest, so one attempt cannot send twice."""
    parts = [step, operation, str(ordinal)]
    if request_digest:
        parts.append(request_digest)
    return _ident("e_", "\n".join(parts))
