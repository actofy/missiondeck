"""Edit a named prompt from the Command Center: the new wording becomes a new Langfuse version labeled production, the same call the prompts
repo's sync makes. It carries no git blob, so the sync treats it as an edit made in Langfuse and keeps it (langfuse_pull brings it into git).
Only a prompt this workspace lists (cc/prompt_catalog.py) can be saved, and nothing is written when Langfuse cannot be reached."""
from cc import config, llm, prompt_catalog, prompt_log

MIN_CHARS, MAX_CHARS = 40, 60_000


class Unavailable(Exception):
    """Langfuse could not take the new version (not reachable, or it refused)."""


def save(conn, app: str, name: str, body: str, note: str = "") -> dict:
    """Post `body` as the newest production version of `name`. Returns {name, version, source, ...console links}.
    Raises KeyError (not a prompt of this workspace), ValueError (empty, too long, unchanged) or Unavailable."""
    if not any(r["name"] == name for r in prompt_catalog.listing(conn, app)):
        raise KeyError(name)
    text = (body or "").replace("\r\n", "\n")
    if not MIN_CHARS <= len(text.strip()) <= MAX_CHARS:
        raise ValueError(f"A prompt is {MIN_CHARS} to {MAX_CHARS} characters.")
    if config.redact(text) != text:
        raise ValueError("The text holds something that looks like a key or token. Remove it before saving.")
    try:
        current, _, _ = llm.resolve_prompt(name)
    except llm.PromptUnavailable:
        current = None
    if current is not None and current.rstrip("\n") == text.rstrip("\n"):
        raise ValueError("Nothing changed: this is the wording in use now.")
    if not config.drive_available():
        raise Unavailable("The prompts drive is not mounted, so Langfuse's tools cannot be reached.")
    try:
        client, _ = llm._lf()
        res = client.request("POST", "/api/public/v2/prompts", {
            "name": name, "type": "text", "prompt": text, "labels": ["production"], "tags": ["command-center"],
            "config": {"edited_in": "command-center", "app": app}, "commitMessage": (note.strip() or "Edited in the Command Center")[:500]})
    except (Exception, SystemExit) as e:  # the client exits on a missing env file
        raise Unavailable(f"Langfuse did not take the new version: {config.redact(str(e))[:300]}") from None
    version = (res or {}).get("version")
    return {"name": name, "version": version, "source": "Langfuse", **prompt_log.console_links(name, "Langfuse", version)}
