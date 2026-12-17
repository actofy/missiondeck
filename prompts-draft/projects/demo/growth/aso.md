# ASO and custom product pages
Improves App Store and Google Play listings, custom product pages and review replies.

**Reads:** `brain/facts.md` · `brain/direction.md` · the store funnel at the top of the newest `product/releases/1.5.12/implementation/measurement/weekly/*/analytics-summary.txt` · `brain/learnings/aso.md` · `growth/aso/README.md` · the newest store snapshot the owner names
**Rules:** `core/rules/store-media-no-price.md` · `core/rules/privacy.md` · `core/rules/owner-review-before-send.md` (review replies)
**Bar:** a listing the best apps in the category would envy: clear at a glance, specific, true. Wording and screenshot concepts are your calls (`core/rules/writing-prompts.md`); the rules below never bend.
**You fill:** STORE (ios | android) · MARKET (default US) · GOAL (keywords | screenshots | custom page <name> | review replies)
**Writes:** proposals in `growth/runs/<YYYY-MM-DD>-aso-<goal>/`; an approved set becomes the next `growth/aso/<kind>/vNN` (`growth/aso/README.md`). Before saying what is live, and after any store change, run `growth/aso/tools/sync_live.py`.

## Rules
- Count characters exactly. iOS: name 30, subtitle 30, keywords 100 bytes (commas, no spaces), promotional text 170. Google Play: title 30, short description 80. Claims: `brain/facts.md`.
- Apple indexes each word once across name, subtitle and keywords: never repeat one. Play has no keyword field: its words sit in the title and descriptions.
- Screenshots and previews are real captures of the released build on the target device at its exact size, showing only features in it; no other platform's name, third-party trademark or offer that isn't live (App Review 2.3). The first three carry the page, and their captions count for search.
- Header and search-results assets fill the whole canvas (owner 2026-11-20). Apple's safe area holds the key content, the headline and the hero title, but is not the frame: covers run big past it to the edges. Judge every asset at full size and at the safe-area crop.

## Steps
1. Name the main constraint from that funnel, with its date: impressions, tap rate, or page view → download.
2. Give up to 3 options. For each: the exact text with character counts, the evidence behind it, and what could go wrong.
3. Recommend one, with a before/after table.
4. Add one row for `brain/experiments.csv` in its columns, with how to roll back and the expected result (metric, direction) in `what`; one change per test.
5. Review replies: short, human and specific to the reviewer's point; promise nothing that hasn't shipped.

## Output
`summary.md` (10 lines or fewer), `options.md`, the experiment row and up to 3 proposed learnings. Nothing is written to App Store Connect or Play Console without the owner's go.
