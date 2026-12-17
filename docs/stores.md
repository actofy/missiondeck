# The stores page (ASO engine)

What it is: one place for App Store and Google Play. It reads the stores, suggests what to do from the numbers, makes cards on fixed templates, and writes to a store only on an approved card. Contract: `docs/api-v1.md` ("GET /api/v1/stores").

## Files
- `cc/stores.py` reads (free, GET only) into `store_snapshot`: public iTunes lookup and search ranks, App Store Connect (listing per language for the live and the editable version, versions, custom pages and their keywords, events, reviews), Play (reviews; a listing through a short-lived edit that is deleted, never committed), the public Play page, the Play stats bucket.
- `cc/aso_brain.py` suggestions (rules, free). "Find more" is one quoted model call.
- `cc/aso_lane.py` six templates: `ios.metadata`, `ios.cpp_keywords`, `play.listing`, `play.keyword_listing`, `reviews.reply`, `ai.app_visibility`. Writing uses the prompt `projects/demo/growth/aso.md`; code re-checks every limit.
- `cc/store_push.py` the only step that writes (`store.push`). `cc/fetcher.py` the read-only agent (`agent.fetch`).

## Keys
The app's `.env` first. If it lacks them, only `ASC_KEY_ID`, `ASC_ISSUER_ID`, `ASC_KEY_PATH`, `PLAY_JSON_KEY_PATH`, `PLAY_PACKAGE_NAME` are read from the ops-hq `.env` (`stores.ops_env` in config.yaml). Connections says which file each came from. A relative key path is looked for beside the app and beside the ops-hq file.

## What never happens
- No App Store version is created or submitted. Name, subtitle, keywords, description and What's New go into the editable version's own language entry; with none, the card stops `look: create the next version in App Store Connect, then Retry`. Promotional text may go live at once.
- Play: open an edit, update the listing, commit. A 401 or 403 stops the card with `look:` and says the key cannot write.
- Review replies always stop at show me first, every time, and the exact text is on the run.
- The agent fetcher has no Write, Edit, push or `gh`; its folder is a temp dir; one fetch is capped (`fetcher.max_usd`, $0.25) inside the month's Claude cap and is quoted before it runs.

## Schedules
`stores.refresh` daily, on, free. `stores.agent_fetch` weekly, off, paid. Both in Settings.

## Not read, said in words
No permission, no bucket (`stores.play_bucket`), or a layout change shows as `denied`, `missing` or `error` in `sources`, with an offer to ask the agent. Nothing is filled in.

## CPP Studio and the mascot library

Search → Stores also opens Demo's local design library: `/search#stores` is the stores overview, `/search?view=cpp#stores` is CPP Studio, and `/search?view=mascots#stores` is the mascot library. The hash stays `#stores`, so Web search is unchanged.

This is a local snapshot of design concepts (`cc/cpp_studio.py`, database `cpp.data_dir`). It does not read App Store Connect or Play, does not call a model, and does not publish. "Design approved" and "current design" are review marks. Demote clears the mark and deletes nothing. A newly imported draft does not replace a chosen current design.

The database and image bytes are copied from the CPP manager with `cc cpp migrate` (SQLite backup API, then every asset hash). Re-running it does nothing when the destination already matches. If the destination has diverged, it stops until `cc cpp migrate --resync`. The 8876 manager and its files stay in place as the rollback source.

In the container, `cpp.data_dir` is `/data/cpp` on the stack volume. `cpp.source_root`, `cpp.catalog` and `cpp.manager_data` are read-only host mounts used only to refresh registered concept directories. Writes go through `/api/cpp/review`, `/api/cpp/current-design` and `/api/cpp/refresh` (same host, origin and token rules as every other POST). Image and ZIP downloads are `GET /api/cpp/...` on the UI port. The generic engine proxy stays GET-only.

Rollback: stop using the new pages, leave 8876 running, and restore `/data/cpp` from `/data/cpp-backups/<timestamp>` or from `cpp.previous-<timestamp>` beside it. Reverting the code and running `ops/container/live.sh up` returns the previous UI. Do not delete the 8876 data as part of this cutover.

## Publish (CPP Studio to App Store Connect)

The Publish button beside the Stores sections (`cc/cpp_publish.py`, `ui/components/stores/CppPublish.tsx`) shows, for free and from the last store read, every App Store page a design family is mapped to: the design it gets (the family's current design, else its newest version), the en-US iPhone 6.7" and iPad 13" screenshots that replace the page's own, and the pages it leaves alone with the reason (the main product page belongs to an App Store version and is never touched; a page in review or rejected waits). Promotional text, deep links, keywords and page names are never changed.

"Make the publish card" makes one `store_pages.publish` card for exactly that list (its fingerprint); a changed list is refused. It is an owner-asked card, checked like the inbox and owner product cards (one open publish card, a free Store slot), not by the Constitution's review: it ships what the owner chose and is judged by its read-back, not by a metric it should move. In the Queue, its Task details list each page's change in one line (`publish_changes` on the card). After the yes in the Queue the card writes a brief and waits at "Needs a Claude session". From that session: `ops/container/live.sh cc cpp publish --card <id>` (GET only), then the same with `--apply --owner-go="<the owner's words>"`. It makes a new page version from an approved one (or edits the page's own draft), replaces the two en-US sets (a screenshot already there from the same file is kept, so a rerun writes nothing twice) and removes other languages' own sets on that version so they show en-US. `--submit` sends the written versions to App Review and needs its own yes. "I ran it in a Claude session" on the card reads every page back (GET) and the panel shows the result per page, matched by checksum.
