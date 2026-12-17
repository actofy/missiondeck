"""Price words and text inside images (REVIEW R55; core/rules/store-media-no-price.md).

Store text and store art never carry a price, a trial, "free" or a discount. `scan` finds those words in text; `scan_image` reads the text inside a
picture with tesseract (the cause of the 2.3.7 rejection was text inside art that nothing scanned) and scans that too."""
import re
import subprocess
from pathlib import Path

from cc import connections

PRICE_WORDS = re.compile(
    r"[$€£₹]\s?\d|\b\d[\d.,]*\s?(?:usd|dollars?|euros?|rupees?|inr|gbp|eur)\b|\brs\.?\s?\d|\bfree\b|\bfreemium\b|\btrials?\b|\bno cost\b|\bzero cost\b"
    r"|\d+\s?%\s?(?:off|discount)|\b(?:discount|discounted|coupon|promo code|on sale)\b"
    r"|\bper (?:month|year|week)\b|/\s?(?:mo|month|yr|year|wk|week)\b", re.I)


def scan(text: str, allow_free: bool = False) -> list[str]:
    """The price, trial, free or discount words found in `text` (each once, lower case), empty when clean. Store TEXT may say "free" (brain/facts.md
    allows it, `allow_free`); store MEDIA (screenshots, previews) never may."""
    found = {m.group(0).strip().lower() for m in PRICE_WORDS.finditer(text or "")}
    return sorted(found - {"free"} if allow_free else found)


def image_text(path: Path, timeout: int = 60) -> str | None:
    """The text tesseract reads in the picture, or None when it cannot be read (no tesseract, or it failed): the caller must treat None as unchecked."""
    exe = connections.find_tool("tesseract")
    if not exe:
        return None
    try:
        r = subprocess.run([exe, str(path), "stdout", "--psm", "11"], capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout if r.returncode == 0 else None


def scan_image(path: Path) -> tuple[list[str], bool]:
    """(price words in the picture's text, whether the picture could be read). A picture that could not be read is NOT clean: callers refuse it."""
    text = image_text(path)
    return (scan(text), True) if text is not None else ([], False)
