"""AI rate catalog, usage estimates, global monthly caps and the public view shared by both clients."""
from contextlib import closing
from decimal import Decimal
from pathlib import Path

import yaml

from cc import config, db

RATES = yaml.safe_load(Path(__file__).with_name("provider_rates.yaml").read_text())
OTHER = RATES.pop("other")  # paid providers that are not AI text models: kept out of RATES so nothing treats them as one
CHARS_PER_TOKEN = 2.5  # forecasting heuristic, independent of the billing unit
MILLION = 1_000_000


def text_rates(provider, model, input_tokens=0):
    spec = RATES[provider]
    tier = spec.get("long_context", {}).get(model)
    return tier["rates"] if tier and input_tokens > tier["above"] else spec["text"][model]


def search_rate(provider):
    return RATES[provider]["web_search_per_call_usd"]


def text_cost(provider, model, *, input_tokens, cached_tokens=0, write_tokens=0, output_tokens=0, searches=0):
    """Input counts here are uncached. The provider-specific adapters normalize their usage dictionaries below."""
    inp, cached, out = text_rates(provider, model, input_tokens + cached_tokens + write_tokens)
    write_cost = write_tokens * inp * RATES[provider]["cache_write_factor"] if write_tokens else 0
    return (input_tokens * inp + cached_tokens * cached + write_cost + output_tokens * out) / MILLION + searches * search_rate(provider)


def anthropic_cost(model, usage):
    return text_cost("anthropic", model, input_tokens=usage["input_tokens"], cached_tokens=usage["cache_read_input_tokens"],
                     write_tokens=usage["cache_creation_input_tokens"], output_tokens=usage["output_tokens"])


def openai_cost(model, usage, searches=0):
    cached = int((usage.get("input_tokens_details") or {}).get("cached_tokens") or 0)
    return text_cost("openai", model, input_tokens=int(usage.get("input_tokens") or 0) - cached,
                     cached_tokens=cached, output_tokens=int(usage.get("output_tokens") or 0), searches=searches)


def estimate_text(provider, model, chars, max_tokens, searches=0):
    """The worst case of one text call (REVIEW R45): every input token as a cache WRITE (the dearest way to be billed), the full output, and for
    each search the fee plus the search results read back as input."""
    tokens = chars / CHARS_PER_TOKEN
    inp, _, out = text_rates(provider, model, tokens)
    factor = float(RATES[provider].get("cache_write_factor") or 1.0)
    fee = max(search_rate(provider), RATES[provider].get("web_search_preview_usd", 0))
    result_tokens = int(RATES[provider].get("search_result_tokens") or 0)
    return (tokens * inp * factor + max_tokens * out + searches * result_tokens * inp) / MILLION + searches * fee


def anthropic_run_bound(model, input_bytes, max_tokens, searches):
    # For signed run budgets, bound tokens conservatively by encoded bytes and include cache writes.
    return text_cost("anthropic", model, input_tokens=0, write_tokens=input_bytes + 1024, output_tokens=max_tokens, searches=searches)


def image_cost(model, usage, n=1):
    p_text, p_image, p_out = RATES["openai"]["image"][model]
    details = usage.get("input_tokens_details") or {}
    text, image = int(details.get("text_tokens") or 0), int(details.get("image_tokens") or 0)
    if not (text or image):
        text = int(usage.get("input_tokens") or 0)
    # API usage is already aggregated over all returned images.
    return (text * p_text + image * p_image + int(usage.get("output_tokens") or 0) * p_out) / MILLION


def estimate_image(model, chars, quality, n):
    spec = RATES["openai"]
    p_text, _, p_out = spec["image"][model]
    out = spec["worst_output_tokens"].get(quality)
    if out is None:
        raise ValueError(f"Image quality {quality!r} has no cost estimate in the rate catalog.")
    return (chars / CHARS_PER_TOKEN * p_text + out * p_out) / MILLION * n


# Every other paid provider the Command Center can buy from (REVIEW R52). Each has a monthly cap in config.yaml `caps_monthly_usd`;
# one with no figure there has cap 0 and cannot be bought from (fails closed).
OTHER_PAID = ("veo", "cartesia", "elevenlabs", "apify", "heygen", "arcads", "creatify", "gemini")


def veo_clip_usd(seconds=5):
    """Veo is priced per second of video, not per clip (REVIEW R45)."""
    return round(float(OTHER["veo"]["per_second_usd"]) * float(seconds), 4)


def gemini_call_usd():
    """One Gemini answer with Google Search grounding: the grounded-prompt fee plus a token allowance (REVIEW R52)."""
    g = OTHER["gemini"]
    return round(float(g["grounded_prompt_usd"]) + float(g["tokens_allowance_usd"]), 4)


def config_cap(provider):
    """The monthly figure in config.yaml: the owner's, and the ceiling. None when config names no figure for the provider."""
    value = (config.cfg().get("caps_monthly_usd") or {}).get(provider)
    return None if value is None else float(value)


def cap_usd(provider, conn=None):
    """The monthly cap in force: a figure set in the app can only LOWER the config.yaml figure (REVIEW R41); it never raises it."""
    if provider not in RATES and provider not in OTHER_PAID:
        raise ValueError("Unknown AI provider")
    if conn is None:
        with closing(db.connect()) as other:
            return cap_usd(provider, other)
    ceiling = config_cap(provider)
    if ceiling is None:  # config.yaml names no figure: the provider stays off, and nothing in the app can turn it on
        return 0.0
    saved = db.get_setting(conn, "pricing.cap." + provider, None)
    return ceiling if saved is None else min(float(saved), ceiling)


def caps(conn):
    return {p: cap_usd(p, conn) for p in RATES}


def set_cap(conn, provider, amount):
    """Set a cap from the app: anywhere from zero up to the figure in config.yaml (a cap lowered here can be raised back, never above that figure; going higher
    is an edit of config.yaml by the owner). Raises ValueError in plain words."""
    if provider not in RATES and provider not in OTHER_PAID:
        raise ValueError("Unknown AI provider")
    value = Decimal(str(amount))
    if not value.is_finite() or value < 0 or value != value.quantize(Decimal("0.01")):
        raise ValueError("Enter a monthly limit in whole cents or dollars.")
    ceiling = config_cap(provider) or 0.0
    if float(value) > ceiling:
        raise ValueError(f"A limit can be set up to ${ceiling:.2f} here, the figure in config.yaml. Anything above that is an edit of caps_monthly_usd in config.yaml by the owner.")
    db.set_setting(conn, "pricing.cap." + provider, format(value, "f"))
    return cap_usd(provider, conn)


def monthly(conn):
    month = db.iso()[:7]
    spend = {p: db.month_spend(conn, p, month) for p in RATES}
    limits = caps(conn)
    by_provider = {p: {"name": spec["name"], "month_usd": spend[p], "cap_usd": limits[p]} for p, spec in RATES.items()}
    return {"month": month, "spent_usd": sum(spend.values()), "cap_usd": round(sum(limits.values()), 2)}, by_provider


def catalog():
    # Public data only. No secrets or provider discovery requests are required to display a rate.
    return {provider: {"name": spec["name"], "source": spec["source"], "key_saved": bool(config.secret_or_none(spec["key_env"])),
                       "text": spec["text"], "image": spec.get("image", {}), "long_context": spec.get("long_context", {}),
                       "cache_write_factor": spec.get("cache_write_factor"), "search_usd": search_rate(provider)}
            for provider, spec in RATES.items()}
