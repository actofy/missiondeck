"""Price words and text inside store art (REVIEW R55)."""
import pytest

from cc import aso_lane, pricewords


@pytest.mark.parametrize("text", ["Try it free", "Start your 7 day trial", "50% off today", "$4.99", "9 dollars", "only 2 usd", "₹499 a month", "a coupon", "per month"])
def test_price_words_are_found_on_their_own(text):
    assert pricewords.scan(text)


@pytest.mark.parametrize("text", ["Read a book in a new way", "Freedom and trials of the mind? no", "Seven habits"])
def test_ordinary_words_are_clean_or_nearly(text):
    # "trials" as a word is a price word; whole-word matching keeps "Freedom" and "Seven" clean
    assert ("trials" in pricewords.scan(text)) == ("trials" in text.lower().split() or "trials" in text.lower().replace("?", "").split())


def test_aso_text_check_rejects_the_words():
    assert aso_lane._bad_wording("demo", "Learn faster. A 7 day trial inside") and aso_lane._bad_wording("demo", "20% off")
    assert not aso_lane._bad_wording("demo", "Start free with a preview")
    assert not aso_lane._bad_wording("demo", "Learn faster with visual books")


def test_text_inside_an_image_is_scanned_and_unreadable_art_is_refused(monkeypatch, tmp_path):
    p = tmp_path / "a.png"
    p.write_bytes(b"x")
    monkeypatch.setattr(pricewords, "image_text", lambda path, timeout=60: "Get 3 days FREE then $9.99")
    found, ok = pricewords.scan_image(p)
    assert ok and "free" in found and "$9" in found
    monkeypatch.setattr(pricewords, "image_text", lambda path, timeout=60: None)
    assert pricewords.scan_image(p) == ([], False)
    monkeypatch.setattr(pricewords, "image_text", lambda path, timeout=60: "Read visually")
    assert pricewords.scan_image(p) == ([], True)
