"""Generate one image on OpenAI, inside a card's quote. Nothing calls this yet: no step makes a picture today (the owner makes images with
Codex by hand). It is ready for the twin engine and for a thumbnail or pin step. Defaults follow the owner's Codex image runs: small and low.
Gated and billed by `openai_api` (cap, stop switch, price, allowed model); a card's quote is `max_usd`."""
from pathlib import Path

from cc import config, openai_api


def generate(conn, prompt: str, out: Path, *, mission_id: str, max_usd: float, size: str | None = None, quality: str | None = None,
             model: str | None = None, app: str | None = None, job_id: str | None = None, label: str = "image", dry_run: bool = False, client=None) -> dict:
    """Write one PNG to `out`. `max_usd` is what the card's quote still allows for this picture: the worst case must fit under it.
    Returns {path, cost_usd, model, size, quality}; with `dry_run` nothing is called or written and cost_usd is the worst case.
    Raises openai_api.NotAllowed when no allowed, priced image model exists (the words say why)."""
    d = config.cfg().get("openai_image") or {}
    size, quality = size or d.get("size", "1024x1024"), quality or d.get("quality", "low")
    model = (model or openai_api.pick("image", client, conn=conn) or "").removeprefix("openai:")
    if not model:
        raise openai_api.NotAllowed(openai_api.why_off(client, conn=conn) or "No allowed OpenAI image model")
    r = openai_api.draw(conn, model, prompt, size=size, quality=quality, app=app, mission_id=mission_id, job_id=job_id, label=label,
                        max_usd=max_usd, dry_run=dry_run, client=client)
    if not dry_run:
        out = Path(out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(r["images"][0])
    return {"path": None if dry_run else str(out), "cost_usd": r["cost_usd"], "model": r["model"], "size": size, "quality": quality}
