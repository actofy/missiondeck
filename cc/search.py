"""SEO, AEO and GEO in one loop: read our own pages, ask an AI engine with web search a fixed list of questions a few times each, record
whether the answers name us and whom they cite, find the gaps, and make page cards that wait in the Queue for the owner's yes.
Every step takes `conn, app` and is safe to run twice. Only our own site is fetched, one page at a time; the engine is called through `cc/llm.py`.
Whether we are named is decided here, in code, from the answer text, the names and the cited addresses: never taken from the model.
Never run live: tests drive it with a fake HTTP client and a fake model."""
import hashlib
import html as htmllib
import ipaddress
import json
import re
import uuid
from collections import Counter
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse

import httpx
import yaml
from pydantic import BaseModel

from cc import brain, config, constitution, db, lanes, llm, missions, money, openai_api, pricing, runstate, sources, state
from cc.missions import Room
from cc.templates import Draft, build_card

PANEL_PROMPT = "projects/demo/command-center/search-panel.md"
PLANNER_PROMPT = "projects/demo/command-center/search-planner.md"
RUN_KEY = "search.run"
AGENT = "command-center/1.0"
MAX_BYTES = 2_000_000    # of one page
MAX_SITEMAPS = 20        # sitemap files followed from an index
ANSWER_CHARS = 1200
FRESH_DAYS = 90
KINDS = {"page": ("aeo.page", "aeo"), "compare": ("seo.page", "seo"), "refresh": ("refresh.page", "seo")}
MOVES = {  # what the owner can do on a site the answers already cite. Nothing is posted from here.
    "forum": "Answer a thread there and link our page. You send it.",
    "publisher": "Ask them to list us, or to correct a page that already ranks. You send the note.",
    "store": "The store listing can link to our site. You update the listing.",
    "competitor": "They will not link to us. A comparison page on our site is the move.",
    "other": "Send a short note asking them to mention our page. You send it.",
}
OPEN = ("waiting", "approved", "running", "paused")   # a card in these states is "made for" its question
SURFACES = ("google", "ai_overviews", "claude", "gemini", "chatgpt")
LOCKED = {  # id: (label, note while locked)
    "search_console": ("Google Search Console", "Needs its API switched on and one sign-in"),
    "gemini": ("Gemini with Google Search", "Needs a yes to use the Google key"),
    "chatgpt": ("ChatGPT with search", "Needs an OpenAI key with a monthly limit"),
    "ai_overviews": ("Google AI Overviews", "Needs a paid results service")}
TRACE = 12
MAX_DOMAINS = 40
ARTICLE_TYPES = {"Article", "BlogPosting", "NewsArticle", "TechArticle", "FAQPage", "QAPage", "HowTo"}


class Declined(Exception):
    """A refusal with a reason in plain words, for the owner to read."""


class Source(BaseModel):
    url: str
    title: str


class Reply(BaseModel):
    answer: str
    names: list[str]
    cited: list[Source]


class Pick(BaseModel):
    question_id: str
    kind: str
    reason: str


class Picks(BaseModel):
    picks: list[Pick]


def scfg(app: str) -> dict:
    return yaml.safe_load((config.ROOT / "apps" / f"{app}.search.yaml").read_text())


def configured(app: str) -> bool:
    return (config.ROOT / "apps" / f"{app}.search.yaml").is_file()


def qid(text: str) -> str:
    return "q_" + hashlib.sha1(text.encode()).hexdigest()[:10]


def questions(app: str) -> list[dict]:
    return [{**q, "id": qid(q["text"])} for q in scfg(app)["questions"]]


def event(conn, app: str, title: str, text: str) -> None:
    conn.execute("INSERT INTO search_event(app,at,title,text) VALUES(?,?,?,?)", (app, db.iso(), title, text))


def _host(url: str | None) -> str:
    try:
        host = (urlparse(url or "").hostname or "").lower()
    except ValueError:
        return ""
    return host.removeprefix("www.")


def _under(host: str, domain: str) -> bool:
    return bool(host) and (host == domain or host.endswith("." + domain))


def _day(value) -> str | None:
    m = re.match(r"\d{4}-\d{2}-\d{2}", str(value or ""))
    return m.group(0) if m else None


# ---- crawl ------------------------------------------------------------------------------------------------------------

BLOCK = {"p", "li", "ul", "ol", "div", "section", "article", "main", "blockquote", "br", "td", "tr", "table", "dd", "dt", "figcaption", "h1", "h2", "h3", "h4", "h5", "h6"}
KIND = {"p", "li", "blockquote", "h1", "h2", "h3", "h4", "h5", "h6"}
SKIP = {"nav", "footer", "aside", "form", "noscript", "template", "svg"}
NUMBER = re.compile(r"\d[\d,.]*\s?(?:%|percent\b|million\b|billion\b|thousand\b|(?:minutes?|hours?|days?|weeks?|months?|years?|pages?|books?|words?|users?|times)\b)", re.I)
QUOTE_AFTER = re.compile(r"[“\"]([^”\"]{20,300})[”\"]\s*(?:[—–-]\s*|,?\s*(?:said|says|wrote|writes)\s+|\(\s*)[A-Z][a-z]+(?:\s+[A-Z][a-z.]+)+")
QUOTE_BEFORE = re.compile(r"[A-Z][a-z]+(?:\s+[A-Z][a-z.]+)+\s+(?:said|says|wrote|writes|put it)[,:]?\s+[“\"][^”\"]{20,300}[”\"]")


class _Reader(HTMLParser):
    """One pass over a page with the standard library: its blocks of text (kind, text, inside main/article), links, JSON-LD types and dates."""

    def __init__(self, base: str) -> None:
        super().__init__(convert_charrefs=True)
        self.base, self.blocks, self.links, self.types, self.dates = base, [], [], set(), []
        self.title, self.description = "", ""
        self.skip = self.main = 0
        self.raw, self.is_ld, self.ld = None, False, []
        self.buf, self.kinds, self.in_title, self.headers = [], [], False, []

    def _flush(self) -> None:
        if text := " ".join("".join(self.buf).split()):
            self.blocks.append((self.kinds[-1] if self.kinds else "text", text, self.main > 0))
        self.buf = []

    def handle_starttag(self, tag, attrs) -> None:
        a = {k: v or "" for k, v in attrs}
        if tag in ("script", "style"):
            self.raw, self.is_ld = tag, tag == "script" and "ld+json" in a.get("type", "").lower()
            return
        if tag == "title":
            self.in_title = True
        elif tag == "meta":
            key = (a.get("name") or a.get("property") or a.get("itemprop") or "").lower()
            if key == "description":
                self.description = a.get("content", "")
            elif key in ("article:modified_time", "datemodified", "article:published_time", "datepublished", "date"):
                self.dates.append(a.get("content", ""))
        elif tag == "time" and a.get("datetime"):
            self.dates.append(a["datetime"])
        if tag in SKIP:
            self.skip += 1
        elif tag == "header":
            self.headers.append(self.main == 0)  # a page header outside main/article is the site's own
            self.skip += self.main == 0
        if tag == "a" and a.get("href") and not self.skip:
            self.links.append((urljoin(self.base, a["href"]), self.main > 0))
        if tag in BLOCK:
            self._flush()
        if tag == "blockquote" and not self.skip:
            self.blocks.append(("bq", "", self.main > 0))
        if tag in KIND:
            self.kinds.append(tag)
        if tag in ("main", "article"):
            self.main += 1

    def handle_endtag(self, tag) -> None:
        if tag in ("script", "style"):
            if self.raw == tag and self.is_ld:
                self._ld("".join(self.ld))
            self.raw, self.is_ld, self.ld = None, False, []
            return
        if tag == "title":
            self.in_title = False
        if tag in SKIP:
            self.skip = max(0, self.skip - 1)
        elif tag == "header" and self.headers:
            self.skip -= self.headers.pop()
        if tag in ("main", "article"):
            self.main = max(0, self.main - 1)
        if tag in BLOCK:
            self._flush()
        if tag in KIND and tag in self.kinds:
            del self.kinds[len(self.kinds) - 1 - self.kinds[::-1].index(tag)]

    def handle_data(self, data) -> None:
        if self.raw:
            if self.is_ld:
                self.ld.append(data)
        elif self.in_title:
            self.title += data
        elif not self.skip:
            self.buf.append(data)

    def _ld(self, text: str) -> None:
        try:
            self._walk(json.loads(text), 0)
        except ValueError:
            pass

    def _walk(self, node, depth: int) -> None:
        if depth > 6:
            return
        if isinstance(node, list):
            for n in node:
                self._walk(n, depth + 1)
        elif isinstance(node, dict):
            kind = node.get("@type")
            self.types.update(t for t in ([kind] if isinstance(kind, str) else kind if isinstance(kind, list) else []) if isinstance(t, str))
            self.dates += [node[k] for k in ("dateModified", "datePublished") if isinstance(node.get(k), str)]
            for v in node.values():
                if isinstance(v, (list, dict)):
                    self._walk(v, depth + 1)


def parse_page(html: str, url: str, lastmod: str | None = None) -> dict:
    """The fields of one page, from its HTML. The issues are at most three plain sentences, the most useful first."""
    r = _Reader(url)
    r.feed(html)
    r.close()
    blocks = [b for b in r.blocks if b[2]] if any(b[2] for b in r.blocks) else r.blocks  # main text when the page marks one
    texts = [t for k, t, _ in blocks if k not in ("bq", "h1", "h2", "h3", "h4", "h5", "h6")]
    body = " ".join(texts)
    h1 = next((t for k, t, _ in r.blocks if k == "h1"), "")
    start = next((i + 1 for i, b in enumerate(blocks) if b[0] == "h1"), 0)
    first = []
    for k, t, _ in blocks[start:]:
        if k in ("h2", "h3", "h4", "h5", "h6"):
            break
        if k in ("p", "text"):
            first.append(len(t))
    answer_first = any(40 <= n <= 320 for n in first)
    ours = _host(url)
    own = lambda href: _under(_host(href), ours)  # noqa: E731
    outbound = {u for u, in_main in r.links if urlparse(u).scheme in ("http", "https") and not own(u) and (in_main or not any(m for _, m in r.links))}
    stats = len(NUMBER.findall(body))
    quotes = sum(1 for k, _, _ in blocks if k == "bq") + len(QUOTE_AFTER.findall(body)) + len(QUOTE_BEFORE.findall(body))
    types = sorted(r.types)
    updated = _day(lastmod) or next((d for d in map(_day, r.dates) if d), None)
    issues = []
    if not answer_first:
        issues.append("No direct answer near the top")
    if not stats or not outbound:
        issues.append("No statistics with a source")
    if not quotes:
        issues.append("No quotation")
    if updated and updated < (db.utcnow().date() - timedelta(days=FRESH_DAYS)).isoformat():
        issues.append(f"Not updated for over {FRESH_DAYS} days")
    if not ARTICLE_TYPES & set(types):
        issues.append("No Article or FAQ markup")
    return {"title": " ".join(r.title.split()), "h1": h1, "description": " ".join(r.description.split()), "words": len(body.split()) + sum(len(t.split()) for k, t, _ in blocks if k in ("h1", "h2", "h3", "h4", "h5", "h6")),
            "answer_first": int(answer_first), "statistics": stats, "quotes": quotes, "sources": len(outbound), "schema": types, "updated": updated, "issues": issues[:3]}


def _locs(xml: str) -> list[tuple[str, str, str | None]]:
    """(kind, url, lastmod) of every <url> and <sitemap> entry. Read with patterns, not an XML parser: nothing in the file is ever executed or expanded."""
    out = []
    for m in re.finditer(r"<(url|sitemap)\b[^>]*>(.*?)</\1\s*>", xml, re.S | re.I):
        loc, mod = (re.search(rf"<{t}\b[^>]*>\s*(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?\s*</{t}\s*>", m.group(2), re.S | re.I) for t in ("loc", "lastmod"))
        if loc:
            out.append((m.group(1).lower(), htmllib.unescape(loc.group(1).strip()), mod.group(1).strip() if mod else None))
    return out


def _get(c, url: str):
    return c.get(url, headers={"User-Agent": AGENT}, follow_redirects=True)


def sitemap_urls(c, sc: dict) -> tuple[list[tuple[str, str | None]], int]:
    """The page addresses of our own site from the sitemap and the sitemaps it names, in file order, and how many addresses were left alone as foreign."""
    site, queue, seen, found, foreign = _host(sc["site"]), [sc["sitemap"]], set(), {}, 0
    while queue and len(seen) < MAX_SITEMAPS:
        url = queue.pop(0)
        if url in seen or _host(url) != site:
            continue
        seen.add(url)
        r = _get(c, url)
        if r.status_code != 200:
            if url == sc["sitemap"]:
                raise RuntimeError(f"the sitemap answered {r.status_code}")
            continue
        for kind, loc, mod in _locs(r.text[:MAX_BYTES * 5]):
            if _host(loc) != site or urlparse(loc).scheme not in ("http", "https"):
                foreign += 1
            elif kind == "sitemap":
                queue.append(loc)
            else:
                found.setdefault(loc, mod)
    return list(found.items()), foreign


def crawl(conn, app: str, http=None) -> dict:
    """Read our own pages: the sitemap, then at most `max_pages` pages, one at a time. A page that does not load is skipped and counted.
    Pages that left the sitemap are dropped. Safe to run twice: each page is stored once, by its address."""
    sc = scfg(app)
    done, failed, now = 0, 0, db.iso()
    with sources._http(http) as c:
        try:
            urls, foreign = sitemap_urls(c, sc)
        except (httpx.HTTPError, RuntimeError) as e:
            event(conn, app, "Our pages read", f"The sitemap could not be read: {config.redact(str(e))[:150]}")
            return {"found": 0, "pages": 0, "failed": 0, "foreign": 0, "stopped": f"The sitemap could not be read: {config.redact(str(e))[:150]}"}
        keep = urls[:sc["max_pages"]]
        for url, mod in keep:
            try:
                r = _get(c, url)
                if r.status_code != 200 or "html" not in r.headers.get("content-type", "html").lower() or _host(str(r.url)) != _host(sc["site"]):
                    raise ValueError
                page = parse_page(r.text[:MAX_BYTES], str(r.url), mod)
            except (httpx.HTTPError, ValueError):
                failed += 1
                continue
            conn.execute("INSERT INTO search_page(app,url,title,h1,description,words,answer_first,statistics,quotes,sources,schema,updated,issues,fetched_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
                         "ON CONFLICT(app,url) DO UPDATE SET title=excluded.title,h1=excluded.h1,description=excluded.description,words=excluded.words,answer_first=excluded.answer_first,"
                         "statistics=excluded.statistics,quotes=excluded.quotes,sources=excluded.sources,schema=excluded.schema,updated=excluded.updated,issues=excluded.issues,fetched_at=excluded.fetched_at",
                         (app, url, page["title"], page["h1"], page["description"], page["words"], page["answer_first"], page["statistics"], page["quotes"], page["sources"],
                          json.dumps(page["schema"]), page["updated"], json.dumps(page["issues"]), now))
            done += 1
    listed = {u for u, _ in urls}
    gone = [r[0] for r in conn.execute("SELECT url FROM search_page WHERE app=?", (app,)) if r[0] not in listed]
    conn.executemany("DELETE FROM search_page WHERE app=? AND url=?", [(app, u) for u in gone])
    event(conn, app, "Our pages read", f"{done} of {len(urls)} pages in the sitemap read" + (f"; {failed} could not be loaded" if failed else "") + (f"; {len(urls) - len(keep)} over the limit of {sc['max_pages']}" if len(urls) > len(keep) else "")
          + (f"; {foreign} addresses of other sites left alone" if foreign else ""))
    return {"found": len(urls), "pages": done, "failed": failed, "foreign": foreign, "stopped": None}


# ---- panel ------------------------------------------------------------------------------------------------------------

GEMINI_MODEL = "gemini-2.5-flash"


def engine_enabled(conn, name: str) -> bool:
    """True only when the owner has switched this engine on in Settings. The key is checked separately."""
    return db.get_setting(conn, f"search.engine.{name}") == "on"


def _engines(conn, pc: dict) -> list[str]:
    """Claude, plus Gemini and ChatGPT when each has its key and the owner has switched it on."""
    out = [e for e in pc["engines"] if e == "claude"]
    if engine_enabled(conn, "gemini") and config.secret_or_none("GOOGLE_API_KEY"):
        out.append("gemini")
    if engine_enabled(conn, "chatgpt") and not openai_api.why_off(conn=conn):
        out.append("chatgpt")
    return out


def _gemini_used(conn) -> tuple[str, int]:
    month = db.iso()[:7]
    raw = db.get_setting(conn, "search.gemini.used") or ""
    used = int(raw.split(":", 1)[1]) if raw.startswith(month + ":") and raw.split(":", 1)[1].isdigit() else 0
    return month, used


def _engine_stop(conn, eng: str) -> tuple[str, str]:
    if eng == "gemini":
        limit = 5000
        return f"Gemini's monthly limit of {limit} requests is used up.", "max"
    return "ChatGPT's monthly maximum is used up.", "max"


def _ask_other(conn, app: str, eng: str, question: str, client, room: float | None = None):
    """One Gemini or ChatGPT answer, or None when that engine's monthly limit is already used. `client` is the HTTP stand-in in tests."""
    sc = scfg(app)
    limits = sc.get("engines") or {}
    if eng == "gemini":
        limit = int((limits.get("gemini") or {}).get("monthly_requests") or 5000)
        month, used = _gemini_used(conn)
        if used >= limit:
            return None
        worst = pricing.gemini_call_usd()  # a Gemini answer is paid and capped like the rest (REVIEW R52); a failed call keeps its reservation
        with money.paid_call(conn, "gemini", worst, app=app, label="search gemini") as t:
            res = ask_gemini(question, config.secret("GOOGLE_API_KEY"), client)
            t.settle(worst, {"model": GEMINI_MODEL, "estimate": True})
        db.set_setting(conn, "search.gemini.used", f"{month}:{used + 1}")
        return res
    cap = float((limits.get("chatgpt") or {}).get("max_usd") or 4)
    if db.month_spend(conn, "openai") >= cap:
        return None
    return ask_chatgpt(conn, question, app, client if hasattr(client, "post") and not hasattr(client, "messages") else None, room)


def _reply_from(text: str, cited: list[dict]) -> Reply:
    return Reply(answer=text.strip(), names=[], cited=[Source(url=c["url"], title=c.get("title") or "") for c in cited if c.get("url")])


def ask_gemini(question: str, key: str, http) -> llm.LLMResult:
    """One Gemini answer with Google Search. `http` is a client whose post() returns the API's JSON. Tests pass a fake."""
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent"
    r = http.post(url, headers={"x-goog-api-key": key}, json={"contents": [{"role": "user", "parts": [{"text": question}]}], "tools": [{"google_search": {}}]})
    data = r.json() if hasattr(r, "json") else r
    parts = (((data.get("candidates") or [{}])[0].get("content") or {}).get("parts") or [])
    text = "\n".join(p.get("text", "") for p in parts if p.get("text"))
    chunks = ((data.get("candidates") or [{}])[0].get("groundingMetadata") or {}).get("groundingChunks") or []
    cited = [{"url": (c.get("web") or {}).get("uri") or "", "title": (c.get("web") or {}).get("title") or ""} for c in chunks]
    return llm.LLMResult(text=text, parsed=_reply_from(text, cited), model=GEMINI_MODEL, usage={}, cost_usd=0.0, trace_id=None, dry_run=False)


def ask_chatgpt(conn, question: str, app: str, http=None, room: float | None = None) -> llm.LLMResult:
    """One ChatGPT answer with web search, on OpenAI inside the run's quote (`room`, in dollars). The model is whichever allowed, priced one
    `openai_api.pick("search")` finds; none means the panel is locked (`Declined`). Billed into `spend` by openai_api."""
    model = openai_api.pick("search", http, conn=conn)
    if not model:
        raise Declined(openai_api.why_off(http, conn=conn) or "No allowed OpenAI model to answer with")
    r = openai_api.respond(conn, model, user_content=question, max_tokens=1500, web_search=True, max_searches=3, app=app, label="search panel", max_usd=room, client=http)
    return llm.LLMResult(text=r["text"], parsed=_reply_from(r["text"], r["cited"]), model=f"openai:{model}", usage=r["usage"], cost_usd=r["cost_usd"], trace_id=None, dry_run=False)


def _mentions(text: str, ours: dict) -> bool:
    low = text.lower()
    return any(re.search(rf"(?<!\w){re.escape(n.lower())}(?!\w)", low) for n in ours["names"]) or any(d.lower() in low for d in ours["domains"])


def decide(ours: dict, answer: str, names: list[str], cited: list[dict]) -> tuple[bool, bool, int | None]:
    """(named, cited_us, position) from the answer text, the names and the cited addresses. A link to us does not make us named."""
    place = next((i + 1 for i, n in enumerate(names) if _mentions(n, ours)), None)
    return place is not None or _mentions(answer, ours), any(_under(_host(c.get("url")), d.lower()) for c in cited for d in ours["domains"]), place


def panel(conn, app: str, max_usd: float | None = None, client=None, limit: int | None = None, qs: list[dict] | None = None) -> dict:
    """Every question, `repeats` times, one web-search call each. Before each call the worst case is added to what this run has spent; it stops
    before that passes `max_usd`, and stops cleanly on the stop switch or the monthly cap. A refused, cut-off or malformed answer is skipped and counted."""
    sc = scfg(app)
    pc = sc["panel"]
    cap = float(pc["max_usd"] if max_usd is None else max_usd)
    run_id, spent, asked, kept, named, failed, stopped, why = "sr_" + uuid.uuid4().hex[:10], 0.0, 0, 0, 0, 0, None, None
    plan = [(q, rep, eng) for q in (qs if qs is not None else questions(app))[:limit] for eng in _engines(conn, pc) for rep in range(1, pc["repeats"] + 1)]
    for q, rep, eng in plan:
        kw = dict(user_content=q["text"], prompt_name=PANEL_PROMPT, schema=Reply, max_tokens=3000, app=app, label="search panel", conn=conn, web_search={"max_uses": pc["searches"]})
        try:
            if eng == "claude":
                worst = llm.call(pc["role"], dry_run=True, **kw).cost_usd
                if spent + worst > cap:
                    stopped, why = f"The run's maximum of ${cap:.2f} would be passed by the next call.", "max"
                    break
                res = llm.call(pc["role"], client=client, **kw)
            else:
                res = _ask_other(conn, app, eng, q["text"], client, cap - spent)
                if res is None:
                    stopped, why = _engine_stop(conn, eng)
                    break
        except llm.Stopped:
            stopped, why = "The stop switch is on.", "stop"
            break
        except openai_api.RunMax:
            stopped, why = f"The run's maximum of ${cap:.2f} would be passed by the next call.", "max"
            break
        except (Declined, openai_api.NotAllowed) as e:
            stopped, why = f"ChatGPT is locked: {e}", "locked"
            break
        except llm.CapExceeded:
            stopped, why = "The monthly model budget is used up.", "cap"
            break
        except (llm.Refused, llm.Truncated, ValueError, RuntimeError):  # RuntimeError: the reply was not the fixed shape (llm wraps the parse error)
            failed += 1
            asked += 1
            continue
        asked += 1
        spent += res.cost_usd
        r = res.parsed
        if not r.answer.strip():
            failed += 1
            continue
        names = [n.strip() for n in r.names if n.strip()]
        cited = [{"url": s.url.strip(), "title": s.title.strip()} for s in r.cited if s.url.strip()]
        is_named, cited_us, place = decide(sc["ours"], r.answer, names, cited)
        conn.execute("INSERT INTO search_answer(app,run_id,engine,question_id,repeat,at,named,cited_us,position,names,cited,answer,usd) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                     (app, run_id, eng, q["id"], rep, db.iso(), int(is_named), int(cited_us), place, json.dumps(names), json.dumps(cited), r.answer.strip()[:ANSWER_CHARS], round(res.cost_usd, 6)))
        kept += 1
        named += is_named
    if asked:
        event(conn, app, "Engines asked", f"{kept} answers kept of {asked} asked ({named} name us" + (f", {failed} skipped" if failed else "") + f") for ${spent:.2f}" + (f". {stopped}" if stopped else ""))
    return {"run_id": run_id, "asked": asked, "answers": kept, "named": named, "failed": failed, "spent_usd": round(spent, 4), "stopped": stopped, "stop_kind": why}


# ---- the view ---------------------------------------------------------------------------------------------------------

def _rows(conn, app: str, ids: set[str]) -> list[dict]:
    """The stored answers: for each question the answers of the newest run that asked it (after one full run, that is the run's answers)."""
    out = []
    for r in conn.execute("SELECT a.* FROM search_answer a WHERE a.app=? AND a.run_id=(SELECT b.run_id FROM search_answer b WHERE b.app=a.app AND b.question_id=a.question_id ORDER BY b.id DESC LIMIT 1) ORDER BY a.id", (app,)):
        if r["question_id"] in ids:
            out.append({**dict(r), "names": json.loads(r["names"] or "[]"), "cited": json.loads(r["cited"] or "[]")})
    return out


def _kind_of(host: str, sc: dict) -> str:
    if any(_under(host, d.lower()) for d in sc["ours"]["domains"]):
        return "ours"
    return next((k for k, ds in sc["domain_kinds"].items() if any(_under(host, d.lower()) for d in ds)), "other")


def _domains_of(row: dict, sc: dict) -> set[str]:
    """The domains one answer cites, plus any name it gives that is itself a site address."""
    hosts = {_host(c.get("url")) for c in row["cited"]} | {_host("//" + n.lower()) for n in row["names"] if "." in n and " " not in n}
    return {h for h in hosts if h}


def _competitors(rows: list[dict], sc: dict) -> list[str]:
    seen: Counter = Counter()
    first: dict[str, str] = {}
    for r in rows:
        for n in dict.fromkeys(x for x in r["names"] if not _mentions(x, sc["ours"])):
            seen[n.lower()] += 1
            first.setdefault(n.lower(), n)
    return [first[k] for k, _ in sorted(seen.items(), key=lambda kv: (-kv[1], list(first).index(kv[0])))][:6]


def _cards(conn, app: str, qs: list[dict]) -> dict[str, dict]:
    """The waiting or running card made for each question: a web-lane card whose page address is the question's own."""
    by_slug = {lanes._slug(q["query"]): q["id"] for q in qs}
    out = {}
    for r in conn.execute(f"SELECT id, status, card FROM mission WHERE app=? AND lane IN ('seo','aeo') AND status IN ({','.join('?' * len(OPEN))}) ORDER BY created_at, id", (app, *OPEN)):
        step = next((s for s in json.loads(r["card"]).get("steps") or [] if s.get("type") == "web.write"), None)
        if step and (qid_ := by_slug.get((step.get("input") or {}).get("slug"))):
            out[qid_] = {"id": r["id"], "status": r["status"]}
    return out


def _our_page(pages: list[dict], query: str) -> dict | None:
    """Our page whose title or address shares the most words with the question's search: at least half of them."""
    words = {w for w in re.findall(r"[a-z0-9]+", query.lower()) if len(w) > 2}
    best, score = None, 0
    for p in pages:
        hay = set(re.findall(r"[a-z0-9]+", f"{p['title']} {p['h1']} {urlparse(p['url']).path}".lower()))
        s = len(words & hay)
        if s > score:
            best, score = p, s
    return best if best and words and score * 2 >= len(words) else None


def _page_clicks(pages: dict, url: str) -> int | None:
    """Clicks for one of our pages from a Search Console pull, matching the address or its path."""
    want = url.rstrip("/")
    path = urlparse(url).path.rstrip("/") or "/"
    for raw, n in pages.items():
        if raw.rstrip("/") == want or (urlparse(raw).path.rstrip("/") or "/") == path:
            return int(round(n))
    return None


def _pages(conn, app: str, clicks: dict | None = None) -> list[dict]:
    from cc import console
    got = console.numbers(conn, app)["pages"] if clicks is None else clicks
    return [{"url": r["url"], "title": r["title"] or r["h1"] or "", "h1": r["h1"] or "", "words": r["words"] or 0, "answer_first": bool(r["answer_first"]), "statistics": r["statistics"] or 0,
             "quotes": r["quotes"] or 0, "sources": r["sources"] or 0, "schema": json.loads(r["schema"] or "[]"), "updated": r["updated"], "clicks": _page_clicks(got, r["url"]),
             "issues": json.loads(r["issues"] or "[]")}
            for r in conn.execute("SELECT * FROM search_page WHERE app=? ORDER BY url", (app,))]


def _query_match(queries: list[dict], text: str) -> dict | None:
    low = text.lower()
    exact = [q for q in queries if q["query"].lower() == low]
    if exact:
        return exact[0]
    near = [q for q in queries if q["query"].lower() in low or low in q["query"].lower()]
    return max(near, key=lambda q: q.get("clicks") or 0) if near else None


def _reads(conn, app: str) -> dict[str, dict]:
    try:
        rows = conn.execute("SELECT * FROM search_cited WHERE app=?", (app,)).fetchall()
    except Exception:
        return {}
    return {r["url"]: {"words": r["words"] or 0, "answer_first": bool(r["answer_first"]), "statistics": r["statistics"] or 0, "quotes": r["quotes"] or 0,
                       "sources": r["sources"] or 0, "updated": r["updated"]} for r in rows}


def _question_rows(conn, app: str, sc: dict, qs: list[dict], rows: list[dict], pages: list[dict], cards: dict, queries: list[dict] | None = None) -> list[dict]:
    out = []
    for q in qs:
        mine = [r for r in rows if r["question_id"] == q["id"]]
        engines = []
        for eng in dict.fromkeys(r["engine"] for r in mine):
            e = [r for r in mine if r["engine"] == eng]
            cited = {}
            for r in e:
                for c in r["cited"]:
                    cited.setdefault(c["url"], {"domain": _host(c["url"]), "url": c["url"], "title": c.get("title") or ""})
            places = [r["position"] for r in e if r["position"]]
            reads = _reads(conn, app)
            for item in cited.values():
                item["read"] = reads.get(item["url"])
            engines.append({"engine": eng, "asked": len(e), "named": sum(r["named"] for r in e), "best_position": min(places) if places else None, "competitors": _competitors(e, sc),
                            "cited": list(cited.values())[:8], "answer": e[-1]["answer"][:ANSWER_CHARS], "at": e[-1]["at"]})
        named = sum(r["named"] for r in mine)
        share = named / len(mine) if mine else 0.0
        verdict = "named" if share >= 0.5 else "sometimes" if named else "cited only" if any(r["cited_us"] for r in mine) else "absent"
        top = Counter(d for r in mine for d in _domains_of(r, sc) if _kind_of(d, sc) != "ours")
        page = _our_page(pages, q["query"])
        hit = _query_match(queries or [], q["query"])
        out.append({"id": q["id"], "text": q["text"], "query": q["query"], "group": q["group"],
                    "demand": int(round(hit["clicks"])) if hit and hit.get("clicks") is not None else None,
                    "google_position": round(hit["position"], 1) if hit and hit.get("position") is not None else None,
                    "visibility": round(share, 2), "verdict": verdict,
                    "our_page": {"url": page["url"], "title": page["title"]} if page else None, "engines": engines,
                    "top_domains": [d for d, _ in sorted(top.items(), key=lambda kv: (-kv[1], kv[0]))][:5], "card_id": (cards.get(q["id"]) or {}).get("id")})
    return out


def _engine_state(conn, name: str, env: str) -> str:
    if config.secret_or_none(env) is None or (name == "chatgpt" and openai_api.why_off(conn=conn)):
        return "locked"
    return "live" if engine_enabled(conn, name) else "off"


def _matrix(conn, sc: dict, qs: list[dict], rows: list[dict], live: bool, gsc: dict | None = None) -> dict:
    groups = list(dict.fromkeys(q["group"] for q in qs))
    google_live = bool(gsc and gsc.get("queries"))
    states = {"google": "live" if google_live else "locked", "ai_overviews": "locked", "claude": "live" if live else "locked",
              "gemini": _engine_state(conn, "gemini", "GOOGLE_API_KEY"), "chatgpt": _engine_state(conn, "chatgpt", "OPENAI_API_KEY")}
    cols = [{"id": s, "label": {"google": "Google", "ai_overviews": "AI Overviews", "claude": "Claude", "gemini": "Gemini", "chatgpt": "ChatGPT"}[s],
             "state": states[s]} for s in SURFACES]
    cells = []
    for g in groups:
        ids = {q["id"] for q in qs if q["group"] == g}
        for col in cols:
            if col["state"] != "live" or col["id"] == "google":
                continue
            cell = [r for r in rows if r["question_id"] in ids and r["engine"] == col["id"]]
            ours = sum(r["named"] for r in cell) / len(cell) if cell else 0.0
            cites = Counter(d for r in cell for d in _domains_of(r, sc) if _kind_of(d, sc) != "ours")
            theirs = [{"domain": d, "share": round(n / len(cell), 2)} for d, n in sorted(cites.items(), key=lambda kv: (-kv[1], kv[0]))[:3]]
            cells.append({"group": g, "surface": col["id"], "questions": len(ids), "ours": round(ours, 2), "theirs": theirs,
                          "gap": bool(cell) and ours < 0.2 and any(t["share"] >= 0.4 for t in theirs)})
        if google_live:
            places = [h["position"] for q in qs if q["group"] == g and (h := _query_match(gsc["queries"], q["query"])) and h.get("position") is not None]
            if places:
                avg = sum(places) / len(places)
                cells.append({"group": g, "surface": "google", "questions": len(ids), "ours": 1.0 if avg <= 10 else 0.0, "theirs": [], "gap": avg > 10,
                              "position": round(avg, 1)})
    return {"rows": groups, "cols": cols, "cells": cells}


def _domain_rows(sc: dict, rows: list[dict]) -> list[dict]:
    stats: dict[str, dict] = {}
    for r in rows:
        for d in _domains_of(r, sc):
            s = stats.setdefault(d, {"answers": 0, "qs": set(), "examples": []})
            s["answers"] += 1
            s["qs"].add(r["question_id"])
            for c in r["cited"]:
                if _host(c["url"]) == d and c["url"] not in s["examples"] and len(s["examples"]) < 3:
                    s["examples"].append(c["url"])
    ranked = sorted(stats.items(), key=lambda kv: (-kv[1]["answers"], kv[0]))
    return [{"domain": d, "kind": _kind_of(d, sc), "answers": s["answers"], "share": round(s["answers"] / len(rows), 2), "questions": len(s["qs"]), "examples": s["examples"]} for d, s in ranked]


def _visits(conn, app: str) -> dict:
    since = (db.utcnow().date() - timedelta(days=27)).isoformat()
    got = {r["dim"]: r["v"] for r in conn.execute("SELECT dim, SUM(value) AS v FROM metric_daily WHERE app=? AND source='posthog_web' AND metric='pageviews' AND day>=? AND dim LIKE 'ref:%' GROUP BY dim", (app, since))}
    return {"days": 28, **{k: round(got[f"ref:{k}"]) if f"ref:{k}" in got else None for k in ("search", "ai", "social", "direct")}}


def run_state(conn, app: str | None = None) -> dict:
    """This app's run. Other apps keep theirs. With no app, the only stored state."""
    return runstate.one(conn, RUN_KEY, app)


running = runstate.running


def view(conn, app: str) -> dict:
    """The whole Search screen in one read, from the stored tables only: nothing is fetched, asked or written."""
    from cc import api, console
    sc = scfg(app)
    qs = questions(app)
    rows = _rows(conn, app, {q["id"] for q in qs})
    gsc = console.numbers(conn, app)
    pages, cards = _pages(conn, app, gsc["pages"]), _cards(conn, app, qs)
    live = config.secret_or_none("ANTHROPIC_API_KEY") is not None
    rq = _question_rows(conn, app, sc, qs, rows, pages, cards, gsc["queries"])
    domains = _domain_rows(sc, rows)
    visits = _visits(conn, app)
    matrix = _matrix(conn, sc, qs, rows, live, gsc)
    cited_n = conn.execute("SELECT COUNT(*) FROM search_cited WHERE app=?", (app,)).fetchone()[0]
    last = run_state(conn, app)
    state_ = "running" if running(last) else "stopped" if last.get("state") == "stopped" else "idle"
    run = {"state": state_, "started_at": last.get("started_at"), "spent_usd": round(last.get("spent_usd") or 0, 4),
           "max_usd": sc["panel"]["max_usd"], "note": last.get("note")}
    step = last.get("step") if state_ == "running" else None
    n_named = sum(r["named"] for r in rows)
    gaps = sum(1 for q in rq if q["engines"] and q["verdict"] != "named")
    waiting = sum(1 for c in cards.values() if c["status"] == "waiting")
    open_cards = len(cards)
    seen_visits = any(visits[k] is not None for k in ("search", "ai", "social", "direct"))
    reads = conn.execute("SELECT COUNT(*) FROM metric_daily WHERE app=? AND source='posthog_web'", (app,)).fetchone()[0] > 0
    gemini_state, chatgpt_state = _engine_state(conn, "gemini", "GOOGLE_API_KEY"), _engine_state(conn, "chatgpt", "OPENAI_API_KEY")
    console_on = bool(gsc["queries"] or gsc["pages"])
    srcs = [{"id": "site", "label": "Our own pages", "state": "live", "note": None},
            {"id": "claude", "label": "Claude with web search", "state": "live" if live else "locked", "note": f"{sc['panel']['repeats']} answers a question" if live else "Needs an Anthropic key"},
            {"id": "visits", "label": "Site visits by source", "state": "live" if reads else "idle", "note": None if reads else "No site visits collected yet"},
            {"id": "search_console", "label": "Google Search Console", "state": "live" if console_on else "locked", "note": None if console_on else LOCKED["search_console"][1]},
            {"id": "gemini", "label": "Gemini with Google Search", "state": gemini_state, "note": {"locked": "Needs a Google API key (GOOGLE_API_KEY)", "off": "Switched off in Settings", "live": "On, with Google Search"}[gemini_state]},
            {"id": "chatgpt", "label": "ChatGPT with search", "state": chatgpt_state, "note": {"locked": openai_api.why_off(conn=conn), "off": "Switched off in Settings", "live": "On, inside its monthly maximum"}[chatgpt_state]},
            {"id": "ai_overviews", "label": LOCKED["ai_overviews"][0], "state": "locked", "note": LOCKED["ai_overviews"][1]}]
    st = lambda did, *names: "running" if step in names else "done" if did else "idle"  # noqa: E731
    nodes = [api.node("site", "source", "Our own pages", "Sitemap, one page at a time", st(bool(pages), "crawl"), f"{len(pages)} pages", "Command Center"),
             api.node("search_console", "source", "Google Search Console", "Clicks and queries", "running" if step == "console" else "live" if console_on else "locked", f"{len(gsc['queries'])} queries" if console_on else "locked", "Search Console"),
             api.node("visits", "source", "Site visits by source", "Search, AI, social, direct", "live" if seen_visits else "idle", f"{visits['ai'] or 0} from AI in 28 days" if seen_visits else "not collected", "PostHog"),
             api.node("claude", "source", "Claude with web search", f"{sc['panel']['repeats']} answers a question", "running" if step == "panel" else "live" if live else "locked", f"{len(rows)} answers" if live else "locked", "Anthropic"),
             api.node("gemini", "source", "Gemini with Google Search", "Google Search, when switched on", gemini_state if step != "panel" else "running", "on" if gemini_state == "live" else gemini_state, "Google"),
             api.node("chatgpt", "source", "ChatGPT with search", "Web search, when switched on", chatgpt_state if step != "panel" else "running", "on" if chatgpt_state == "live" else chatgpt_state, "OpenAI"),
             api.node("collector", "rule", "Collector", "Read, ask, record who is named and cited", st(bool(rows), "crawl", "panel"), f"{len(rows)} answers, {len(domains)} domains", "Command Center"),
             api.node("gap_finder", "rule", "Gap finder", "Questions where the answers do not name us", st(bool(rows), "gaps"), f"{gaps} questions without us", "Command Center"),
             api.node("page_reader", "agent", "Page reader", "Reads the pages that win", st(cited_n > 0, "cited"), f"{cited_n} pages read" if cited_n else "none read yet", "Command Center"),
             api.node("planner", "agent", "Planner", "Picks the biggest gaps", "done" if open_cards else "idle", f"{open_cards} cards made", f"Claude ({sc['planner']['role']})"),
             api.node("approval", "person", "Your yes", "You decide on each card", "idle", f"{waiting} waiting for you", "You"),
             api.node("writer", "agent", "Page writer", "A page entry and a handoff brief", "idle", "writes after your yes", "Claude (worker)"),
             api.node("checks", "rule", "Checks", "The site's gates and the claims scan", "idle", "run on the pull request", "Command Center"),
             api.node("publish", "store", "Pull request", "You merge; nothing goes live from here", "idle", "you merge", "GitHub"),
             api.node("measure", "rule", "Measure", "Search clicks after 28 days", "live" if console_on else "locked", "clicks are in" if console_on else "needs Search Console", "Search Console")]
    links = [{"from": s, "to": "collector", "label": label} for s, label in (("site", "our pages"), ("search_console", "clicks and queries"), ("visits", "visits by source"), ("claude", "answers"), ("gemini", "answers"), ("chatgpt", "answers"))]
    links += [{"from": a, "to": b, "label": label} for a, b, label in (("collector", "gap_finder", "who is named and cited"), ("gap_finder", "page_reader", "the pages that win"), ("page_reader", "planner", "what they do"),
                                                                       ("planner", "approval", "cards"), ("approval", "writer", "approved cards"), ("writer", "checks", "page entries"), ("checks", "publish", "passed pages"), ("publish", "measure", "merged pages"))]
    trace = [dict(r) for r in conn.execute("SELECT at, title, text FROM search_event WHERE app=? ORDER BY id DESC LIMIT ?", (app, TRACE))]
    steps = [("Reads our own pages", f"{len(pages)} pages", st(bool(pages), "crawl")),
             ("Asks the engines", f"{len(rows)} answers to {len({r['question_id'] for r in rows})} questions", st(bool(rows), "panel")),
             ("Reads site visits", f"{sum(visits[k] or 0 for k in ('search', 'ai', 'social', 'direct'))} visits in 28 days" if seen_visits else "not collected yet", "done" if seen_visits else "idle"),
             ("Finds the gaps", f"{gaps} questions without us", st(bool(rows), "gaps")),
             ("Reads the pages that win", f"{cited_n} pages read" if cited_n else "none read yet", st(cited_n > 0, "cited")),
             ("Plans the cards", f"{open_cards} cards made", "done" if open_cards else "idle"),
             ("Your yes", f"{waiting} waiting for you", "idle"),
             ("Measures after 28 days", "clicks are in" if console_on else "needs Search Console", "live" if console_on else "locked")]
    return {"app": app,
            "totals": {"questions": len(qs), "answers": len(rows), "named_share": round(n_named / len(rows), 2) if rows else None, "pages": len(pages), "cited_domains": len(domains),
                       "cards_waiting": waiting, "last_run": max((r["at"] for r in rows), default=None)},
            "steps": [{"n": i, "title": t, "stat": s, "state": z} for i, (t, s, z) in enumerate(steps, 1)], "run": run, "sources": srcs, "questions": rq, "matrix": matrix, "domains": domains[:MAX_DOMAINS],
            "mentions": mention_places(domains),
            "pages": [{k: v for k, v in p.items() if k != "h1"} for p in pages][:sc["max_pages"]], "visits": visits, "latest": latest_notes(conn, app), "graph": {"state": "running" if state_ == "running" else "complete" if last.get("finished_at") and rows else "idle", "nodes": nodes, "links": links}, "trace": trace}


def mention_places(domains: list[dict]) -> list[dict]:
    """Sites the answers cite, other than ours, and the move that could earn a link back to us."""
    return [{"domain": d["domain"], "kind": d["kind"], "answers": d["answers"], "examples": [u for u in d["examples"] if str(u).startswith("https://")][:2],
             "move": MOVES.get(d["kind"], MOVES["other"])} for d in domains if d["kind"] != "ours"][:12]


# ---- gaps and cards ---------------------------------------------------------------------------------------------------

def _gap_rows(conn, app: str) -> list[dict]:
    """Questions asked whose answers do not (mostly) name us and that have no card: the table the planner reads."""
    sc = scfg(app)
    qs = questions(app)
    rows = _rows(conn, app, {q["id"] for q in qs})
    pages, cards = _pages(conn, app), _cards(conn, app, qs)
    out = []
    for q in _question_rows(conn, app, sc, qs, rows, pages, cards):
        if q["engines"] and q["verdict"] != "named" and not q["card_id"]:
            page = next((p for p in pages if q["our_page"] and p["url"] == q["our_page"]["url"]), None)
            out.append({"id": q["id"], "text": q["text"], "query": q["query"], "group": q["group"], "verdict": q["verdict"], "visibility": q["visibility"],
                        "competitors": sorted({c for e in q["engines"] for c in e["competitors"]})[:6], "top_domains": q["top_domains"],
                        "our_page": {"url": page["url"], "title": page["title"], "issues": page["issues"]} if page else None})
    return out


def gaps(conn, app: str) -> dict:
    """Read the stored answers for what is missing and note it in the trace. Reads and notes only."""
    sc = scfg(app)
    qs = questions(app)
    rows = _rows(conn, app, {q["id"] for q in qs})
    todo = _gap_rows(conn, app)
    cells = _matrix(conn, sc, qs, rows, True)["cells"]
    asked = len({r["question_id"] for r in rows})
    event(conn, app, "Gaps found", f"{len(todo)} of {asked} questions asked have no card and are not mostly named; {sum(c['gap'] for c in cells)} group cells are gaps")
    return {"gaps": len(todo), "asked": asked, "cells": sum(c["gap"] for c in cells)}


def refresh_facts(conn, app: str, slug: str, url: str) -> dict:
    """What the brief for a page rewrite carries: the page as last crawled and what the stored answers say about the question whose slug this is."""
    sc, qs = scfg(app), questions(app)
    q = next((x for x in qs if lanes._slug(x["query"]) == slug), None)
    page = next((p for p in _pages(conn, app) if p["url"] == url), None)
    if q is None or page is None:
        raise ValueError(f"the question or the page {url} is no longer stored: crawl or ask again")
    row = next(r for r in _question_rows(conn, app, sc, qs, _rows(conn, app, {q["id"]}), [page], {}) if r["id"] == q["id"])
    return {"kind": "refresh", "url": url, "title": page["title"], "question": q["text"], "issues": page["issues"],
            "counts": {k: page[k] for k in ("words", "answer_first", "statistics", "quotes", "sources", "schema", "updated")},
            "engines": [{"engine": e["engine"], "asked": e["asked"], "named": e["named"], "competitors": e["competitors"], "cited": [c["domain"] for c in e["cited"]]} for e in row["engines"]]}


def _slug_for(q: dict) -> str:
    return lanes._slug(q["query"])


def _why(q: dict, row: dict) -> str:
    asked = sum(e["asked"] for e in row["engines"])
    named = sum(e["named"] for e in row["engines"])
    comp = sorted({c for e in row["engines"] for c in e["competitors"]})
    text = f"{named} of {asked} stored answers to \"{q['text']}\" name us."
    text += f" They name {', '.join(comp[:4])} instead." if comp else " They name no other app."
    text += f" They cite {', '.join(row['top_domains'][:3])}." if row["top_domains"] else ""
    return text + (f" Our nearest page is {row['our_page']['url']}." if row["our_page"] else " We have no page near this question.")


def card(conn, app: str, question_id: str, kind: str, client=None) -> dict:
    """One web-lane card for a question, through the existing page templates, then the Constitution's review, the critic and the queue limits as
    `brain.promote` does. Raises Declined, in plain words, when it cannot be made."""
    sc = scfg(app)
    qs = questions(app)
    q = next((x for x in qs if x["id"] == question_id), None)
    if q is None:
        raise Declined("There is no such question.")
    if kind not in KINDS:
        raise Declined("The card kind must be page, refresh or compare.")
    rows = _rows(conn, app, {x["id"] for x in qs})
    pages, cards = _pages(conn, app), _cards(conn, app, qs)
    row = next(r for r in _question_rows(conn, app, sc, qs, rows, pages, cards) if r["id"] == question_id)
    if question_id in cards:
        c = cards[question_id]
        raise Declined(f"A card for this question is already {c['status']} ({c['id']}).")
    if not row["engines"]:
        raise Declined("Ask the engines first: no answer is stored for this question yet.")
    slug = _slug_for(q)
    if kind == "refresh":
        if not row["our_page"]:
            raise Declined("There is no page of ours near this question to rewrite.")
    elif exists := next((p["url"] for p in pages if p["url"].rstrip("/").rsplit("/", 1)[-1] == slug), None):
        raise Declined(f"A page for this already exists: {exists}.")
    template, _ = KINDS[kind]
    comp = _competitors([r for r in rows if r["question_id"] == question_id], sc)
    title = f"Demo compared with {', '.join(comp[:3])}" if kind == "compare" and comp else f"Demo compared with other apps for {q['query']}" if kind == "compare" else q["text"].rstrip("?")
    kws = list(dict.fromkeys([q["query"], q["text"].rstrip("?").lower(), *( [f"best {q['query']}"] if not q["query"].startswith("best") else []), *( [f"{q['query']} app"] if "app" not in q["query"] else [])]))
    if kind == "refresh":
        title = f"Rewrite {row['our_page']['title'] or row['our_page']['url']} for \"{q['text']}\""
    draft = Draft(template=template, title=title, why=_why(q, row), page_key=row["our_page"]["url"] if kind == "refresh" else slug, keywords=kws)
    draft = draft.from_source("Search", question_id, question=q["text"], query=q["query"],
                             page=row["our_page"]["url"] if row["our_page"] else "", competitors=", ".join(comp),
                             answer_runs=", ".join(dict.fromkeys(r["run_id"] for r in rows if r["question_id"] == question_id)))
    try:
        c = build_card(conn, app, draft)
        if why := Room(conn, app).why_not(c):
            raise ValueError(f"No free slot, so no card was made: {why}. Answer one of those first.")
        if reasons := constitution.review(conn, app, c, state.scoreboard(conn, app), state.metric_ids(conn, app)):
            missions.propose(conn, app=app, card=c, critic={"by": "code", "reasons": reasons}, status="rejected")
            raise ValueError("The review turned it down: " + "; ".join(reasons))
        asked = brain._ask("critic", brain.CRITIC, {"snapshot": brain.snapshot(conn, app), "cards": [c.model_dump()]}, brain.Verdicts, conn, app=app, client=client, rules=True)
        s = next((x for x in asked.parsed.scores if x.index == 0), None) or brain.Score(index=0, score=0, reasons=["the critic did not score this card"])
        critic, trace = {"by": "model", "score": s.score, "reasons": s.reasons, "asked_by_owner": True}, getattr(asked, "trace_id", None)  # the owner asked: the score sits on the card
        mid = missions.propose(conn, app=app, card=c, critic=critic, trace_id=trace)
    except ValueError as e:
        raise Declined(str(e)) from None
    event(conn, app, "Card made", f"{kind} card for \"{q['text']}\": {mid}")
    return {"ok": True, "id": mid, "title": c.result}


def _spent(conn) -> float:
    return conn.execute("SELECT COALESCE(SUM(usd),0) FROM spend").fetchone()[0]


def mention_card(conn, app: str, domain: str) -> dict:
    """A decision card for one cited site. Yes only records that the owner will ask for the link. Nothing is posted or sent."""
    domain = domain.lower().strip().removeprefix("www.")
    if not re.fullmatch(r"[a-z0-9.-]{1,80}", domain) or ".." in domain:
        raise Declined("That is not a site name.")
    sc = scfg(app)
    qs = questions(app)
    rows = _rows(conn, app, {q["id"] for q in qs})
    found = next((d for d in _domain_rows(sc, rows) if d["domain"] == domain), None)
    if found is None or found["kind"] == "ours":
        raise Declined("That site is not one the answers cite, or it is our own.")
    theme = f"mention:{domain}"
    if conn.execute("SELECT 1 FROM mission WHERE app=? AND theme=? AND status='waiting'", (app, theme)).fetchone():
        raise Declined(f"A card for {domain} is already waiting.")
    card = missions.Card(result=f"Ask {domain} to link to us", lane="decision", theme=theme, steps=[],
                         why=f"{domain} shows up in {found['answers']} stored answers. A link from there to our page is a backlink: another site pointing search engines at us.",
                         question=f"{MOVES.get(found['kind'], MOVES['other'])} Yes only records that you will do it. Nothing is posted or sent from here.",
                         on_yes={"subject": theme, "predicate": "wanted", "value": domain}).from_source("Search", domain, cited_answers=str(found["answers"]))
    if why := Room(conn, app).why_not(card):
        raise Declined(why)
    if reasons := constitution.review(conn, app, card, state.scoreboard(conn, app), state.metric_ids(conn, app)):
        raise Declined("The review turned it down: " + "; ".join(reasons))
    mid = missions.propose(conn, app=app, card=card, critic={"by": "code", "reasons": []})
    event(conn, app, "Mention card", f"{domain}: {mid}")
    return {"ok": True, "id": mid, "title": card.result}


def propose(conn, app: str, client=None) -> dict:
    """One model call reads the gap table and our pages' issues and picks at most `max_cards`; each pick goes through `card`.
    Returns the cards made, the picks held back with a reason, and the model spend (the pick and the critic's scores)."""
    sc = scfg(app)
    todo = _gap_rows(conn, app)
    if not todo:
        raise Declined("There is no gap to plan from: ask the engines first, or every question is named or has a card.")
    before = _spent(conn)
    pc = sc["planner"]
    brief = {"max_cards": pc["max_cards"], "gaps": todo[:30], "kinds": {"page": "a new question-and-answer page", "compare": "a new comparison page", "refresh": "a rewrite of our existing page"},
             "page_issues": [{"url": p["url"], "issues": p["issues"]} for p in _pages(conn, app) if p["issues"]][:30]}
    res = llm.call(pc["role"], user_content=json.dumps(brief), prompt_name=PLANNER_PROMPT, schema=Picks, max_tokens=2000, app=app, label="search planner", conn=conn, client=client)
    by_id, made, held, used, text = {g["id"]: g for g in todo}, [], [], set(), {q["id"]: q["text"] for q in questions(app)}
    for p in res.parsed.picks[:pc["max_cards"]]:
        if p.question_id not in by_id or p.question_id in used:
            held.append({"title": text.get(p.question_id) or p.question_id, "reason": "The planner picked a question that is not a gap here." if p.question_id not in by_id else "The planner picked the same question twice."})
            continue
        used.add(p.question_id)
        try:
            out = card(conn, app, p.question_id, p.kind, client=client)
            made.append({"id": out["id"], "title": out["title"]})
        except Declined as e:
            held.append({"title": by_id[p.question_id]["text"], "reason": str(e)})
    return {"cards": made, "held": held, "usd": round(_spent(conn) - before, 4)}


def status(conn, app: str) -> dict:
    """What `cc search status` prints: what is stored and the last run."""
    qs = questions(app)
    rows = _rows(conn, app, {q["id"] for q in qs})
    return {"questions": len(qs), "pages": conn.execute("SELECT COUNT(*) FROM search_page WHERE app=?", (app,)).fetchone()[0], "answers": len(rows),
            "named": sum(r["named"] for r in rows), "cards": len(_cards(conn, app, qs)), "last_answer": max((r["at"] for r in rows), default=None), "run": run_state(conn, app)}


# ---- a run ------------------------------------------------------------------------------------------------------------

def _patch(conn, app: str, **fields) -> None:
    runstate.patch(conn, RUN_KEY, app, **fields)


def claim(conn, app: str) -> None:
    """Take the single flight: refuses while the stop switch is on or a run is going."""
    runstate.claim(conn, RUN_KEY, app, "crawl", Declined)


CITED_CAP = 30
MEASURE_DAYS = 28
WORKED_CLICKS = 10


def _public(url: str) -> bool:
    """A public https page. Local, private and non-web addresses are refused."""
    if not (url or "").lower().startswith("https://"):
        return False
    host = _host(url)
    if not host or host in {"localhost"} or host.endswith((".local", ".internal")):
        return False
    try:
        return bool(ipaddress.ip_address(host).is_global)
    except ValueError:
        return "." in host


def read_cited(conn, app: str, http=None) -> dict:
    """Fetch the pages the engines cite most: one address per domain, at most 30, public pages only. The same measures as our own pages."""
    sc = scfg(app)
    rows = _rows(conn, app, {q["id"] for q in questions(app)})
    counts: Counter = Counter()
    titles: dict[str, str] = {}
    for r in rows:
        for c in r["cited"]:
            url = (c.get("url") or "").strip()
            if not _public(url) or _kind_of(_host(url), sc) == "ours":
                continue
            counts[url] += 1
            titles.setdefault(url, c.get("title") or "")
    best: dict[str, tuple] = {}
    for url, n in counts.items():
        host = _host(url)
        if host not in best or n > best[host][0]:
            best[host] = (n, url)
    picked = [url for _, url in sorted(best.values(), key=lambda t: (-t[0], t[1]))][:CITED_CAP]
    done, failed, now = 0, 0, db.iso()
    with sources._http(http) as c:
        for url in picked:
            try:
                r = _get(c, url)
                if r.status_code != 200 or "html" not in r.headers.get("content-type", "").lower():
                    raise ValueError
                if not _public(str(r.url)):
                    raise ValueError
                page = parse_page(r.text[:MAX_BYTES], str(r.url))
            except (httpx.HTTPError, ValueError, RuntimeError):
                failed += 1
                continue
            conn.execute("INSERT INTO search_cited(app,url,domain,title,h1,description,words,answer_first,statistics,quotes,sources,schema,updated,issues,fetched_at) "
                         "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(app,url) DO UPDATE SET title=excluded.title,h1=excluded.h1,description=excluded.description,"
                         "words=excluded.words,answer_first=excluded.answer_first,statistics=excluded.statistics,quotes=excluded.quotes,sources=excluded.sources,"
                         "schema=excluded.schema,updated=excluded.updated,issues=excluded.issues,fetched_at=excluded.fetched_at",
                         (app, url, _host(url), page["title"] or titles.get(url) or "", page["h1"], page["description"], page["words"], page["answer_first"], page["statistics"],
                          page["quotes"], page["sources"], json.dumps(page["schema"]), page["updated"], json.dumps(page["issues"]), now))
            done += 1
    if picked:
        event(conn, app, "Pages that win", f"{done} of {len(picked)} cited pages read" + (f"; {failed} could not be loaded" if failed else ""))
    return {"picked": len(picked), "pages": done, "failed": failed, "stopped": None}


def console_step(conn, app: str) -> dict:
    from cc import console
    if not console.signed_in():
        return {"skipped": "not signed in", "queries": 0, "pages": 0, "stopped": None}
    try:
        return {**console.pull(conn, app, scfg(app)["site"]), "stopped": None}
    except (console.NotSignedIn, RuntimeError, OSError) as e:
        return {"skipped": config.redact(str(e))[:150], "queries": 0, "pages": 0, "stopped": None}


def page_verdict(conn, app: str, url: str | None, started: str | None) -> tuple[str, dict]:
    """A page card's verdict from Search Console clicks, once 28 days have passed and a pull exists. Otherwise inconclusive."""
    from cc import console
    if not url or not started:
        return "inconclusive", {}
    try:
        began = datetime.fromisoformat(started.replace("Z", "+00:00"))
    except ValueError:
        return "inconclusive", {}
    if began.tzinfo is None:
        began = began.replace(tzinfo=timezone.utc)
    if db.utcnow() < began + timedelta(days=MEASURE_DAYS):
        return "inconclusive", {"reason": f"Search clicks are read after {MEASURE_DAYS} days"}
    observed = console.numbers(conn, app)
    if (observed.get("day") or "") < (began.date() + timedelta(days=MEASURE_DAYS)).isoformat():
        return "inconclusive", {"reason": "No Search Console window entirely after delivery yet"}
    clicks = _page_clicks(observed["pages"], url)
    if clicks is None:
        return "inconclusive", {"reason": "No Search Console pull for this page yet"}
    verdict = "scale" if clicks >= WORKED_CLICKS else "kill" if clicks == 0 else "repeat"
    return verdict, {"clicks": clicks, "days": MEASURE_DAYS}


def latest_notes(conn, app: str) -> list[dict]:
    return [{"at": r["at"], "title": r["title"], "text": r["text"]} for r in
            conn.execute("SELECT at, title, text FROM search_event WHERE app=? AND title LIKE 'Note:%' ORDER BY id DESC LIMIT 3", (app,))]


def weekly_notes(conn, app: str) -> list[dict]:
    """At most three dated notes a week about search and AI answers, each tied to a stored number. A week that already has three writes nothing."""
    from cc import console
    year, week, _ = db.utcnow().isocalendar()
    have = []
    for r in conn.execute("SELECT at, title FROM search_event WHERE app=? AND title LIKE 'Note:%' ORDER BY id DESC", (app,)):
        try:
            d = datetime.fromisoformat(r["at"].replace("Z", "+00:00"))
        except ValueError:
            continue
        if d.isocalendar()[:2] == (year, week):
            have.append(r["title"])
    room = 3 - len(have)
    if room <= 0:
        return []
    qs = questions(app)
    rows = _rows(conn, app, {q["id"] for q in qs})
    ideas = []
    if rows:
        named = sum(r["named"] for r in rows)
        ideas.append(("Note: who names us", f"The stored answers name us in {named} of {len(rows)}."))
    domains = _domain_rows(scfg(app), rows)
    if domains:
        top = domains[0]
        ideas.append(("Note: most cited", f"{top['domain']} is in {top['answers']} of {len(rows)} answers."))
    gsc = console.numbers(conn, app)
    if gsc["queries"]:
        best = max(gsc["queries"], key=lambda q: q.get("clicks") or 0)
        ideas.append(("Note: search clicks", f"The query \"{best['query']}\" had {int(round(best.get('clicks') or 0))} clicks in the last pull."))
    written = []
    for title, text in ideas:
        if room <= 0:
            break
        if title in have:
            continue
        event(conn, app, title, text)
        written.append({"title": title, "text": text})
        room -= 1
    return written


STEPS = {"crawl": crawl, "panel": panel, "console": console_step, "cited": read_cited, "gaps": gaps}


def _after(conn, app: str):
    def on_step(step: str, out: dict):
        if step == "panel":
            _patch(conn, app, spent_usd=round(out[step]["spent_usd"], 4))
            if out[step]["stop_kind"] in ("stop", "cap"):
                return "stopped", out[step]["stopped"]
            if out[step]["stopped"]:
                return None, out[step]["stopped"]
        elif step == "crawl" and out[step]["stopped"]:
            return None, out[step]["stopped"]
    return on_step


def run(app: str, claimed: bool = False) -> dict:
    """crawl, panel, gaps, in order, on its own connection (it runs in a background thread). Records state, step and spend in the `search.run`
    setting; stops between steps when the stop switch goes on. Planning cards is not part of a run: it is its own action."""
    conn = db.connect()
    try:
        if not claimed:
            claim(conn, app)
        res = runstate.run_steps(conn, RUN_KEY, app, STEPS, _after(conn, app))
        if res["state"] == "idle":
            weekly_notes(conn, app)
        return res
    finally:
        conn.close()


def start_run(app: str) -> dict:
    """Claim the single flight, start the run in a daemon thread and return at once."""
    conn = db.connect()
    try:
        claim(conn, app)
    finally:
        conn.close()
    return runstate.start_thread("search-run", run, app)
