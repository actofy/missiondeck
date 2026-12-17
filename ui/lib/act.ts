// The one path from this interface to the engine's POST routes. Pure: the engine call and the token reader are passed in,
// so the tests run it with fakes. The token is read here, on the server, and never leaves it.
// The UI's own port: 3450, or the one the container sandbox (ops/container) serves it on. Only the server reads it; a page always gets 3450.
const UI_PORT = /^[1-9][0-9]{1,4}$/.test(process.env.CC_UI_PORT ?? "") ? process.env.CC_UI_PORT : "3450";
export const ALLOWED_HOSTS = [`127.0.0.1:${UI_PORT}`, `localhost:${UI_PORT}`];
export const CHECK_HEADER = "x-cc-ui";
export const NO_ID = "-"; // the id every action without a card or item id sends (the route ignores it)
export const DEFAULT_ENGINE_URL = "http://127.0.0.1:3440";

const ID = /^m_[0-9a-f]{10}$/; // the engine's mission ids: "m_" and ten hex digits
const SIG = /^[0-9a-f]{64}$/; // a card signature (sha-256)
const MAX_BODY = 4000; // most actions; an op that sends a prompt or a template sets its own maxBody
const MAX_ANY = 70_000; // nothing larger is read at all (a prompt's full text)
const APP = /^[a-z0-9_-]{1,40}$/;
const BOOK = /^\d{3}-[a-z0-9-]{1,80}$/; // a book folder: three digits and a slug
const PART = /^part_[0-9a-f]{10}$/; // a stored part's id
const PATTERN = /^mp_[0-9a-f]{10}$/; // a market pattern's id
export const LANE = /^[a-z0-9][a-z0-9_-]{0,31}$/; // a market lane's id, from the market settings: "big-ideas"
const BOOK_CODE = /^\d{3}$/; // a book's three-digit code
const RULE = /^rule_[0-9a-f]{10}$/; // an editing rule's id
const QUESTION = /^q_[0-9a-f]{10}$/; // a search question's id
const IDEA = /^oi_[0-9a-f]{10}$/; // an outreach idea
const TOUCH = /^ot_[0-9a-f]{10}$/; // one note in a series
const DOMAIN = /^[a-z0-9.-]{1,80}$/; // a cited site, such as reddit.com
const ASSET = /^a_[A-Za-z0-9_.:-]{1,80}$/; // an asset's id, e.g. "a_s1205-s1r-09"
const JOB = /^[a-z0-9_.-]{1,60}$/; // a schedule job: "brain.morning"
const TEMPLATE = /^[a-z0-9_.]{1,40}$/; // a template id: "reels.daily"
const STEP = /^[a-z0-9_.]{1,40}$/;
const ROLE = /^[a-z_]{1,30}$/;
const MODEL = /^[A-Za-z0-9_.:\/-]{1,80}$/; // claude-sonnet-5-5, local:qwen3:8b
const DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"];
const SUGGESTION = /^[A-Za-z0-9_.:-]{1,80}$/; // a store suggestion's id
const POST_ID = /^[A-Za-z0-9:_.-]{1,80}$/; // one of our posts: "s1205-s1r-09:instagram"
const HOOK_WORDS = /^[a-z_ ]{1,30}$/; // a hook type or a format
const CARD_KINDS = ["page", "refresh", "compare"];
const PATTERN_ACTIONS = ["approve", "hold", "reject", "reset"];
const CHANNEL = /^[a-z0-9_]{1,20}$/;
const SIGNAL = /^sig_[A-Za-z0-9_.:-]{1,120}$/;
const RECIPE_ID = /^(new|[a-z0-9][a-z0-9-]{0,47})$/; // a reel template or part built from units ("new" makes one)
const UNIT = /^[a-z][a-z0-9_]{1,40}$/; // a unit: "draw_picture"
const STEP_UNIT = /^((part|block):[a-z0-9][a-z0-9-]{0,47}|[a-z][a-z0-9_]{1,40})$/; // a flow step: a unit, "part:<id>" or "block:<id>"
const WS_PART = /^[a-z0-9][a-z0-9_-]{0,31}\/(main|market|lanes|reels|pages|search)$/; // a workspace's settings document: "acme/main"
const BLOCK_ID = /^(new|[a-z0-9][a-z0-9-]{0,47})$/; // a saved block ("new" makes one)
const TAG = /^[a-z0-9][a-z0-9 -]{0,23}$/; // a block's tag: a short word or two
const MODEL_ID = /^[a-z0-9][a-z0-9:._-]{0,59}$/; // "anthropic", "openai:gpt-5.4", "gpt-image-2"
const LISTS = ["scenes", "visuals", "voices", "clips"];
const MEMBER = /^(recipe:[a-z0-9][a-z0-9-]{0,47}|[a-z0-9_.]{1,40})$/; // a template of a family: "reels.still" or "recipe:<id>"
const PROMPT_NAME = /^[A-Za-z0-9_][A-Za-z0-9_.\/-]{2,199}$/; // a named prompt: "projects/<workspace>/command-center/reel-still.md"
const THEME = /^[a-z0-9_ -]{1,40}$/i;
const KEY_NAME = /^[A-Z][A-Z0-9_]{2,60}$/; // an env key's name: "OPENAI_API_KEY"
const KEY_VALUE = /^[\x21\x23-\x26\x28-\x5b\x5d-\x5f\x61-\x7e]{8,600}$/; // printable, no spaces, quotes or backslash
 // a problem the engine found: "sig_" and a short name (see detected_signals)
export const MIX_FORMATS = ["promo", "text_hook", "glimpse"]; // the formats that draw the opening and the ending
export const MIX_PICKS = 6; // openings, and endings, in one mix

type Body = Record<string, unknown>;
export type Deps = { engineUrl: string; fetchEngine: typeof fetch; readToken: () => Promise<string> };

const isInt = (v: unknown, lo: number, hi: number): v is number => typeof v === "number" && Number.isInteger(v) && v >= lo && v <= hi;
const text = (v: unknown, max: number): v is string => typeof v === "string" && v.trim().length > 0 && v.length <= max;

function decisionWorkBody(b: Body): Body | string {
  if (typeof b.template_id !== "string" || !TEMPLATE.test(b.template_id)) return "Choose a workflow in this workspace.";
  if (typeof b.plan_signature !== "string" || !SIG.test(b.plan_signature) || typeof b.source_signature !== "string" || !SIG.test(b.source_signature)) return "Review the current plan before approving it.";
  if (b.include_repair !== undefined && typeof b.include_repair !== "boolean") return "Choose the repair scope.";
  return { app: b.app, template_id: b.template_id, source_signature: b.source_signature, plan_signature: b.plan_signature,
    ...(b.include_repair === true ? {include_repair:true} : {}) };
}
function reviewEvidenceBody(b: Body): Body | string {
  if (!text(b.summary,1500) || !text(b.reference,500)) return "Add a review finding and its reference.";
  return { app: b.app, summary: b.summary.trim(), reference: b.reference.trim() };
}
function acceptanceBody(b: Body): Body | string {
  if (!text(b.version,160) || typeof b.passed !== "boolean" ||
      !text(b.summary,1500) || !text(b.reference,500)) return "Enter a release, check result and evidence reference.";
  if (b.summary.trim().length < 12) return "Describe what was tested and what happened.";
  try {
    const url = new URL(b.reference);
    if (url.protocol !== "https:" || url.username || url.password || url.search || url.hash || url.pathname === "/") return "Use a direct HTTPS artifact link without credentials.";
  } catch { return "Use a direct HTTPS artifact link."; }
  return {app:b.app, version:b.version.trim(), passed:b.passed, summary:b.summary.trim(), reference:b.reference.trim()};
}
function releaseEvidenceBody(b: Body): Body | string {
  if (!text(b.version,160)) return "Enter a release version or deployment ID.";
  if (typeof b.checks !== "string" || b.checks.length > 1500 || typeof b.pr_url !== "string" || b.pr_url.length > 500) return "Check the release evidence.";
  if (b.pr_url && !/^https:\/\/[^\s]+$/.test(b.pr_url)) return "Use an HTTPS pull request URL.";
  return { app: b.app, version: b.version.trim(), checks: b.checks.trim(), pr_url: b.pr_url.trim() };
}
function codingBody(b: Body, field: "report" | "evidence"): Body | string {
  if (!text(b.job_id, 80) || !text(b.recorded_at, 64))
    return "Review the current coding step first.";
  const note = b[field];
  if (!text(note, field === "report" ? 2000 : 1000)) return field === "report" ? "Describe why no code changed." : "Describe the new evidence.";
  return { app: b.app, job_id: b.job_id, recorded_at: b.recorded_at, [field]: note.trim() };
}

function adoptPrBody(b: Body): Body | string {
  if (!text(b.pr_url, 500) || !/^https:\/\/[^\s]+$/.test(b.pr_url.trim())) return "Paste the pull request's HTTPS link.";
  if (b.accept_scope !== true) return "Confirm that you looked at the pull request's changes and accept them for this card.";
  return { app: b.app, pr_url: b.pr_url.trim(), accept_scope: true };
}
const CLOSE_KINDS = ["satisfied", "not_needed", "duplicate"];
function closeBody(b: Body): Body | string {
  if (typeof b.kind !== "string" || !CLOSE_KINDS.includes(b.kind)) return "Say why the card is closing.";
  if (b.note !== undefined && b.note !== null && b.note !== "" && !text(b.note, 300)) return "The note must be 300 characters or fewer.";
  if (b.kind === "duplicate" && (typeof b.duplicate_of !== "string" || !ID.test(b.duplicate_of))) return "Pick the card this duplicates.";
  return { app: b.app, kind: b.kind, ...(typeof b.note === "string" && b.note.trim() ? { note: b.note.trim() } : {}), ...(b.kind === "duplicate" ? { duplicate_of: b.duplicate_of } : {}) };
}
function clearHoldBody(b: Body): Body | string {
  return text(b.job_id, 80) ? { app: b.app, job_id: b.job_id } : "Review the current step first.";
}
function markSentBody(b: Body): Body | string {
  return typeof b.sent === "boolean" ? { app: b.app, sent: b.sent } : "Say whether it was sent.";
}

function decideBody(b: Body): Body | string {
  if (b.action !== "yes" && b.action !== "no" && b.action !== "later" && b.action !== "back") return "The answer must be yes, no, later or bring it back.";
  if (typeof b.sig !== "string" || !SIG.test(b.sig)) return "The card's signature is missing.";
  if (b.action === "no" && !text(b.reason, 300)) return "Say in a few words why not.";
  return { action: b.action, sig: b.sig, ...(text(b.reason, 300) ? { reason: b.reason.trim() } : {}) };
}

const list = (v: unknown, ok: (s: string) => boolean, max: number): v is string[] =>
  Array.isArray(v) && v.length >= 1 && v.length <= max && v.every((x) => typeof x === "string" && ok(x)) && new Set(v).size === v.length;

function mixBody(b: Body): Body | string {
  if (typeof b.book !== "string" || !BOOK.test(b.book)) return "That is not a book.";
  if (!isInt(b.chapter, 1, 99)) return "The chapter must be a whole number from 1 to 99.";
  if (!list(b.openings, (s) => PART.test(s), MIX_PICKS)) return `Choose 1 to ${MIX_PICKS} different openings.`;
  if (!list(b.endings, (s) => PART.test(s), MIX_PICKS)) return `Choose 1 to ${MIX_PICKS} different endings.`;
  if (typeof b.format !== "string" || !MIX_FORMATS.includes(b.format)) return "That format cannot show an opening and an ending.";
  if ("channels" in b && !list(b.channels, (s) => CHANNEL.test(s), 6)) return "Channels must be a short list of names.";
  return { app: b.app, book: b.book, chapter: b.chapter, openings: b.openings, endings: b.endings, format: b.format, ...("channels" in b ? { channels: b.channels } : {}) };
}

// Any of the five run settings, each checked on its own. At least one must be present.
function runSettings(v: unknown): Body | string {
  if (typeof v !== "object" || v === null || Array.isArray(v)) return "Say how it should run.";
  const r = v as Body;
  const out: Body = {};
  for (const k of Object.keys(r)) if (!["show_me_first", "ask_before", "retries", "claude_max_usd", "models", "agent"].includes(k)) return "That is not a setting.";
  if ("show_me_first" in r) { if (typeof r.show_me_first !== "boolean") return "Show me first must be on or off."; out.show_me_first = r.show_me_first; }
  if ("ask_before" in r) {
    if (!Array.isArray(r.ask_before) || r.ask_before.length > 30 || !r.ask_before.every((x) => typeof x === "string" && STEP.test(x)) || new Set(r.ask_before).size !== r.ask_before.length) return "Ask before must be a short list of steps.";
    out.ask_before = r.ask_before;
  }
  if ("agent" in r) { if (typeof r.agent !== "boolean") return "The agent setting must be on or off."; out.agent = r.agent; }
  if ("retries" in r) { if (!isInt(r.retries, 1, 5)) return "Tries must be a whole number from 1 to 5."; out.retries = r.retries; }
  if ("claude_max_usd" in r) {
    const c = r.claude_max_usd;
    if (typeof c !== "number" || !Number.isFinite(c) || c < 0 || c > 20) return "Claude's most must be from $0 to $20.";
    out.claude_max_usd = Math.round(c * 100) / 100;
  }
  if ("models" in r) {
    const m = r.models;
    if (typeof m !== "object" || m === null || Array.isArray(m)) return "Models must say a model for each role.";
    const e = Object.entries(m as Body);
    if (e.length > 12 || !e.every(([k, x]) => ROLE.test(k) && typeof x === "string" && MODEL.test(x))) return "That is not a model.";
    out.models = Object.fromEntries(e);
  }
  return Object.keys(out).length ? out : "Nothing was changed.";
}

function templateBody(b: Body): Body | string {
  const settings = runSettings(b.settings);
  if (typeof settings === "string") return settings;
  if (b.note !== undefined && b.note !== null && !(typeof b.note === "string" && b.note.length <= 300)) return "The note must be 300 characters or fewer.";
  return { settings, ...(typeof b.note === "string" && b.note.trim() ? { note: b.note.trim() } : {}) };
}

function planBody(b: Body): Body | string {
  const run = runSettings(b.run);
  return typeof run === "string" ? run : { run };
}

function quickFixBody(b: Body): Body | string {
  if (typeof b.signal_id !== "string" || !SIGNAL.test(b.signal_id)) return "That is not a problem the engine found.";
  return { app: b.app, signal_id: b.signal_id };
}

function editingCommentBody(b: Body): Body | string {
  const asset = b.asset_id !== undefined && b.asset_id !== null;
  const post = b.post_id !== undefined && b.post_id !== null;
  if (asset === post) return "Say which reel the comment is about.";
  if (asset && (typeof b.asset_id !== "string" || !ASSET.test(b.asset_id))) return "That is not a reel of ours.";
  if (post && (typeof b.post_id !== "string" || !POST_ID.test(b.post_id))) return "That is not a post of ours.";
  if (typeof b.at_s !== "number" || !Number.isFinite(b.at_s) || b.at_s < 0 || b.at_s > 3600) return "The second must be a number from 0 to 3600.";
  const note = typeof b.text === "string" ? b.text.trim() : "";
  if (note.length < 3 || note.length > 300) return "The comment must be 3 to 300 characters.";
  return { app: b.app, ...(asset ? { asset_id: b.asset_id } : { post_id: b.post_id }), at_s: b.at_s, text: note };
}

function editingRuleBody(b: Body): Body | string {
  const active = b.active !== undefined && b.active !== null;
  const reword = b.text !== undefined && b.text !== null;
  if (active === reword) return "Switch the rule or reword it, one at a time.";
  if (active) return typeof b.active === "boolean" ? { app: b.app, active: b.active } : "Switched on or off must be yes or no.";
  const note = typeof b.text === "string" ? b.text.trim() : "";
  if (note.length < 3 || note.length > 300) return "The rule must be 3 to 300 characters.";
  return { app: b.app, text: note };
}

function scheduleBody(b: Body): Body | string {
  const out: Body = { app: b.app };
  const has = (k: string) => b[k] !== undefined && b[k] !== null;
  if (!has("enabled") && !has("every") && !has("reset")) return "Nothing was changed.";
  if (has("reset")) {
    if (b.reset !== true) return "Back to the default must be yes.";
    if (has("enabled") || has("every")) return "Go back to the default on its own.";
    return { ...out, reset: true };
  }
  if (has("enabled")) { if (typeof b.enabled !== "boolean") return "On or off must be yes or no."; out.enabled = b.enabled; }
  if (has("every")) {
    const e = b.every;
    if (typeof e !== "object" || e === null || Array.isArray(e)) return "That is not a frequency.";
    const v = e as Body;
    const hour = () => isInt(v.hour, 0, 23);
    if (v.kind === "hours") { if (!isInt(v.hours, 1, 168)) return "Hours must be a whole number from 1 to 168."; out.every = { kind: "hours", hours: v.hours }; }
    else if (v.kind === "daily") { if (!hour()) return "The hour must be from 0 to 23."; out.every = { kind: "daily", hour: v.hour }; }
    else if (v.kind === "weekly") {
      if (typeof v.day !== "string" || !DAYS.includes(v.day)) return "The day must be Monday to Sunday.";
      if (!hour()) return "The hour must be from 0 to 23.";
      out.every = { kind: "weekly", day: v.day, hour: v.hour };
    } else if (v.kind === "monthly") {
      if (!isInt(v.day_of_month, 1, 28)) return "The day of the month must be from 1 to 28.";
      if (!hour()) return "The hour must be from 0 to 23.";
      out.every = { kind: "monthly", day_of_month: v.day_of_month, hour: v.hour };
    } else return "That kind of frequency is not allowed.";
  }
  return out;
}

function editingGapBody(b: Body): Body | string {
  if (typeof b.hook_type !== "string" || !HOOK_WORDS.test(b.hook_type)) return "That is not a hook type.";
  if (typeof b.format !== "string" || !HOOK_WORDS.test(b.format)) return "That is not a format.";
  return { app: b.app, hook_type: b.hook_type, format: b.format };
}

const MAKE_KINDS = ["gap", "pattern", "reel"];
const MAKE_REF = /^[A-Za-z0-9_:.-]{1,80}$/;
// One new reel from a gap cell ("hook:format"), a pattern (mp_…) or a decoded market reel (mi_…). With `preview` the engine only prices it.
function marketMakeBody(b: Body): Body | string {
  if (typeof b.kind !== "string" || !MAKE_KINDS.includes(b.kind)) return "Make the reel from a gap, a pattern or a market reel.";
  if (typeof b.ref !== "string" || !MAKE_REF.test(b.ref)) return "That is not a place on the Market.";
  if (b.channels !== undefined && !list(b.channels, (s) => CHANNEL.test(s), 6)) return "Choose 1 to 6 different channels.";
  if (b.post_from !== undefined && (typeof b.post_from !== "string" || !/^\d{4}-\d{2}-\d{2}$/.test(b.post_from))) return "The first day to post must be a date.";
  return { app: b.app, kind: b.kind, ref: b.ref, preview: b.preview === true, ...(b.channels !== undefined ? { channels: b.channels } : {}),
    ...(b.post_from !== undefined ? { post_from: b.post_from } : {}) };
}

function searchCardBody(b: Body): Body | string {
  if (typeof b.kind !== "string" || !CARD_KINDS.includes(b.kind)) return "The card must be a page, a refresh or a comparison.";
  return { app: b.app, kind: b.kind };
}

function mentionBody(b: Body): Body | string {
  if (typeof b.domain !== "string" || !DOMAIN.test(b.domain) || b.domain.includes("..")) return "That is not a site name.";
  return { app: b.app, domain: b.domain };
}

function prefsBody(b: Body): Body | string {
  const reset = b.reset === true;
  const values = b.values;
  if (reset && values !== undefined && values !== null) return "Go back to the file on its own.";
  if (!reset && (values === undefined || values === null)) return "Nothing was changed.";
  if (!reset && (typeof values !== "object")) return "That is not a setting change.";
  return reset ? { app: b.app, reset: true } : { app: b.app, values };
}

function commandBody(b: Body): Body | string {
  const ask = typeof b.text === "string" ? b.text.trim() : "";
  if (ask.length < 3 || ask.length > 500) return "Say what the card is for, in a sentence.";
  return { app: b.app, text: ask };
}

const TOPIC = /^[a-z0-9_]{1,40}$/;
// The price the owner accepted, if any (quote first, then run with the accepted price).
function priced(b: Body, extra: Body = {}): Body | string {
  if (b.accept_usd !== undefined && !(typeof b.accept_usd === "number" && b.accept_usd >= 0 && b.accept_usd <= 100)) return "That price is not valid.";
  return { app: b.app, ...extra, ...(b.accept_usd !== undefined ? { accept_usd: b.accept_usd } : {}) };
}
const storesFetchBody = (b: Body) => (typeof b.topic !== "string" || !TOPIC.test(b.topic) ? "Choose what the agent should read." : priced(b, { topic: b.topic }));
const storesMoreBody = (b: Body) => priced(b);
const appOnlyBody = (b: Body): Body => ({ app: b.app });
const CPP_FAMILY = /^(main|stoic|habits|mind|money|business|visual|breaks)$/;
const CPP_VERSION = /^v[1-9]\d?-r[1-9]\d*-[a-f0-9]{10}$/;
const CPP_STATUS = /^(unreviewed|changes-requested|design-approved)$/;
function cppReviewBody(b: Body): Body | string {
  if (typeof b.version_id !== "string" || !CPP_VERSION.test(b.version_id)) return "That is not a design version.";
  if (typeof b.family !== "string" || !CPP_FAMILY.test(b.family)) return "That is not a design family.";
  if (typeof b.status !== "string" || !CPP_STATUS.test(b.status)) return "That is not a review status.";
  if (typeof b.notes !== "string" || b.notes.length > 10000) return "Notes must be 10,000 characters or fewer.";
  if (!isInt(b.revision, 0, 1_000_000)) return "Reload this design before saving. The review changed.";
  return { app: b.app, version_id: b.version_id, family: b.family, status: b.status, notes: b.notes, revision: b.revision };
}
function cppPublishBody(b: Body): Body | string {
  return typeof b.fingerprint === "string" && /^[a-f0-9]{16}$/.test(b.fingerprint) ? { app: b.app, fingerprint: b.fingerprint } : "Open Publish again: the list it showed is missing.";
}
function cppCurrentBody(b: Body): Body | string {
  if (typeof b.family !== "string" || !CPP_FAMILY.test(b.family)) return "That is not a design family.";
  if (b.version_id !== null && (typeof b.version_id !== "string" || !CPP_VERSION.test(b.version_id))) return "That is not a design version.";
  if (!isInt(b.revision, 0, 1_000_000)) return "Reload this design before choosing again. The choice changed.";
  return { app: b.app, family: b.family, version_id: b.version_id, revision: b.revision };
}

function appCreateBody(b: Body): Body | string {
  if (!text(b.name, 80)) return "The app needs a name.";
  if (typeof b.slug !== "string" || !APP.test(b.slug)) return "Use a short id of letters, numbers and dashes.";
  if (b.kind !== "store" && b.kind !== "outreach") return "An app is either iOS and Google or outreach.";
  return { name: b.name.trim(), slug: b.slug, kind: b.kind };
}

function outreachBriefBody(b: Body): Body | string {
  if (!text(b.offer, 600) || !text(b.who, 300) || !text(b.ask, 300)) return "The brief needs the offer, who you reach, and the ask.";
  return { app: b.app, offer: b.offer.trim(), who: b.who.trim(), ask: b.ask.trim() };
}

const OUTCOMES = ["reached", "voicemail", "meeting", "not_interested", "replied", "would_pay", "would_not", "stop"];

function outreachLogBody(b: Body): Body | string {
  if (typeof b.outcome !== "string" || !OUTCOMES.includes(b.outcome)) return "That outcome is not one this series records.";
  return { app: b.app, outcome: b.outcome };
}

function marketDecideBody(b: Body): Body | string {
  if (typeof b.action !== "string" || !PATTERN_ACTIONS.includes(b.action)) return "The answer must be approve, hold, reject or reset.";
  return { app: b.app, action: b.action };
}

function marketWriteBody(b: Body): Body | string {
  if (typeof b.book !== "string" || !BOOK_CODE.test(b.book)) return "That is not a book.";
  return { app: b.app, book: b.book };
}

const SLUG = /^[a-z0-9_]{1,40}$/;
function studioBody(b: Body): Body | string {
  if (!list(b.channels, (s) => CHANNEL.test(s), 6)) return "Choose 1 to 6 different channels.";
  if (typeof b.engine !== "string" || !SLUG.test(b.engine)) return "That is not a video engine.";
  if (typeof b.archetype !== "string" || !SLUG.test(b.archetype)) return "That is not a style.";
  if (!isInt(b.count, 1, 6)) return "How many must be a whole number from 1 to 6.";
  if ("focus" in b && b.focus !== undefined && b.focus !== null && b.focus !== "" && !text(b.focus, 200)) return "The focus line must be at most 200 characters.";
  if (typeof b.confirm !== "boolean") return "Say whether this is the price check or the real run.";
  const focus = typeof b.focus === "string" ? b.focus.trim() : "";
  return { app: b.app, channels: b.channels, engine: b.engine, archetype: b.archetype, count: b.count, focus, confirm: b.confirm };
}

function stopBody(b: Body): Body | string {
  return text(b.reason, 300) ? { reason: b.reason.trim() } : {};
}

function tweakBody(b: Body): Body | string {
  const out: Body = {};
  if ("per_day" in b) { if (!isInt(b.per_day, 1, 50)) return "Per day must be a whole number."; out.per_day = b.per_day; }
  if ("days" in b) { if (!isInt(b.days, 1, 14)) return "Days must be a whole number from 1 to 14."; out.days = b.days; }
  if ("channels" in b) { if (typeof b.channels !== "string" || !/^[a-z0-9_, -]{1,200}$/i.test(b.channels)) return "Channels must be a comma-separated list of names."; out.channels = b.channels; }
  if ("show_me_first" in b) { if (typeof b.show_me_first !== "boolean") return "Show me first must be yes or no."; out.show_me_first = b.show_me_first; }
  if ("buy_max" in b) {
    const m = b.buy_max;
    if (!Array.isArray(m) || m.length > 10 || !m.every((x) => typeof x === "number" && Number.isFinite(x) && x >= 0 && x <= 10000)) return "Each maximum spend must be a number.";
    out.buy_max = m;
  }
  return Object.keys(out).length ? out : "Nothing was changed.";
}

// A reel card's brief: only the fields given change; the engine checks them again and remakes the card from it.
const BRIEF_KEYS = ["book", "chapter", "hook", "angle", "format", "theme", "channels", "per_day", "days"];
function briefBody(b: Body): Body | string {
  const v = b.brief;
  if (typeof v !== "object" || v === null || Array.isArray(v)) return "Say what changes in the brief.";
  const r = v as Body;
  const out: Body = {};
  for (const k of Object.keys(r)) if (!BRIEF_KEYS.includes(k)) return "That is not part of a reel brief.";
  if ("book" in r) { if (typeof r.book !== "string" || !BOOK.test(r.book)) return "That is not a book."; out.book = r.book; }
  if ("chapter" in r) { if (r.chapter !== null && !isInt(r.chapter, 1, 99)) return "The chapter must be a whole number from 1 to 99, or none."; out.chapter = r.chapter; }
  for (const [k, what] of [["hook", "hook type"], ["format", "film cut"]] as const) {
    if (!(k in r)) continue;
    if (r[k] !== null && (typeof r[k] !== "string" || !HOOK_WORDS.test(r[k] as string))) return `That is not a ${what}.`;
    out[k] = r[k];
  }
  if ("theme" in r) { if (r.theme !== null && (typeof r.theme !== "string" || !THEME.test(r.theme))) return "The theme must be a short word."; out.theme = r.theme; }
  if ("angle" in r) { if (typeof r.angle !== "string" || r.angle.length > 300) return "The angle must be 300 characters or fewer."; out.angle = r.angle.trim(); }
  if ("channels" in r) { if (!list(r.channels, (s) => CHANNEL.test(s), 8)) return "Choose 1 to 8 different channels."; out.channels = r.channels; }
  if ("per_day" in r) { if (!isInt(r.per_day, 1, 4)) return "Reels a day must be a whole number from 1 to 4."; out.per_day = r.per_day; }
  if ("days" in r) { if (!isInt(r.days, 1, 14)) return "Days must be a whole number from 1 to 14."; out.days = r.days; }
  return Object.keys(out).length ? { app: b.app, brief: out } : "Nothing was changed.";
}

// A flow built from units (a reel template or a part): a name, a note, its kind, whether it books, and 1 to 16 steps, each a unit with simple
// params, a model choice, what it repeats over and how many candidates. The engine checks the order, every param and every model again.
const settingValue = (x: unknown) => typeof x === "boolean" || (typeof x === "number" && Number.isFinite(x)) || (typeof x === "string" && x.length <= 400);
function choiceOf(v: unknown): Body | null | string {
  if (v === undefined || v === null) return null;
  if (typeof v !== "object" || Array.isArray(v)) return "A model choice is a provider and a model.";
  const c = v as Body;
  for (const k of Object.keys(c)) if (!["provider", "model"].includes(k)) return "A model choice is a provider and a model.";
  for (const k of ["provider", "model"]) if (c[k] !== undefined && c[k] !== null && (typeof c[k] !== "string" || !MODEL_ID.test(c[k] as string))) return "That is not a model.";
  return Object.fromEntries(Object.entries(c).filter(([, x]) => typeof x === "string"));
}
function paramsOf(v: unknown): Body | string {
  const s = v ?? {};
  if (typeof s !== "object" || s === null || Array.isArray(s)) return "A step's settings must be simple values.";
  const e = Object.entries(s as Body);
  if (e.length > 12 || !e.every(([k, x]) => /^[a-z_]{1,30}$/.test(k) && settingValue(x))) return "A step's settings must be simple values.";
  return Object.fromEntries(e);
}
export function flowOf(r: unknown): Body | string {
  if (typeof r !== "object" || r === null || Array.isArray(r)) return "Send the template.";
  const t = r as Body;
  for (const k of Object.keys(t)) if (!["name", "note", "kind", "book", "steps"].includes(k)) return "That is not part of a template.";
  if (typeof t.name !== "string" || t.name.trim().length < 3 || t.name.length > 60) return "The name must be 3 to 60 characters.";
  if (t.note !== undefined && t.note !== null && (typeof t.note !== "string" || t.note.length > 400)) return "The note must be 400 characters or fewer.";
  if (t.kind !== undefined && t.kind !== "reel" && t.kind !== "part") return "A flow is a reel template or a part.";
  if (t.book !== undefined && typeof t.book !== "boolean") return "Say whether it books posts.";
  if (!Array.isArray(t.steps) || t.steps.length < 1 || t.steps.length > 16) return "A template has 1 to 16 steps.";
  const steps: Body[] = [];
  for (const x of t.steps) {
    if (typeof x !== "object" || x === null || Array.isArray(x)) return "Each step must be a step.";
    const u = x as Body;
    for (const k of Object.keys(u)) if (!["unit", "version", "name", "params", "model", "for_each", "candidates", "judge"].includes(k)) return "That is not part of a step.";
    if (typeof u.unit !== "string" || !STEP_UNIT.test(u.unit)) return "That is not a unit.";
    if (u.version !== undefined && u.version !== null && (!u.unit.startsWith("block:") || !isInt(u.version, 1, 100_000))) return "Only a block step is pinned to a version.";
    if (u.name !== undefined && u.name !== null && (typeof u.name !== "string" || u.name.length > 60)) return "A step's name must be 60 characters or fewer.";
    const params = paramsOf(u.params);
    if (typeof params === "string") return params;
    const model = choiceOf(u.model);
    const judge = choiceOf(u.judge);
    if (typeof model === "string") return model;
    if (typeof judge === "string") return judge;
    if (u.for_each !== undefined && u.for_each !== null && !LISTS.includes(u.for_each as string)) return "A step repeats over scenes, visuals, voices or clips.";
    if (u.candidates !== undefined && !isInt(u.candidates, 1, 4)) return "A step makes 1 to 4 candidates.";
    steps.push({ unit: u.unit, ...(typeof u.version === "number" ? { version: u.version } : {}), ...(typeof u.name === "string" && u.name.trim() ? { name: u.name.trim() } : {}), params, ...(model ? { model } : {}),
      ...(typeof u.for_each === "string" ? { for_each: u.for_each } : {}), ...(u.candidates !== undefined ? { candidates: u.candidates } : {}), ...(judge ? { judge } : {}) });
  }
  return { name: t.name.trim(), note: typeof t.note === "string" ? t.note.trim() : "", kind: t.kind ?? "reel", book: t.book === true, steps };
}
// A block: one unit with its chosen settings, a name, a note and up to 6 tags. The engine checks the settings against the unit again.
function blockBody(b: Body): Body | string {
  const v = b.block;
  if (typeof v !== "object" || v === null || Array.isArray(v)) return "Send the block.";
  const x = v as Body;
  for (const k of Object.keys(x)) if (!["unit", "name", "note", "tags", "params", "model", "candidates", "judge"].includes(k)) return "That is not part of a block.";
  if (typeof x.unit !== "string" || !UNIT.test(x.unit)) return "That is not a unit.";
  if (typeof x.name !== "string" || x.name.trim().length < 3 || x.name.length > 60) return "The name must be 3 to 60 characters.";
  if (x.note !== undefined && x.note !== null && (typeof x.note !== "string" || x.note.length > 400)) return "The note must be 400 characters or fewer.";
  const tags = x.tags ?? [];
  if (!Array.isArray(tags) || tags.length > 6 || !tags.every((t) => typeof t === "string" && TAG.test(t.trim().toLowerCase()))) return "Up to 6 tags, each a short word or two.";
  const params = paramsOf(x.params);
  if (typeof params === "string") return params;
  const model = choiceOf(x.model);
  const judge = choiceOf(x.judge);
  if (typeof model === "string") return model;
  if (typeof judge === "string") return judge;
  if (x.candidates !== undefined && !isInt(x.candidates, 1, 4)) return "A block makes 1 to 4 candidates.";
  return { app: b.app, block: { unit: x.unit, name: x.name.trim(), note: typeof x.note === "string" ? x.note.trim() : "", tags: [...new Set((tags as string[]).map((t) => t.trim().toLowerCase()))],
    params, ...(model ? { model } : {}), ...(x.candidates !== undefined ? { candidates: x.candidates } : {}), ...(judge ? { judge } : {}) } };
}
// A unit the drafter found missing, as it described it: the engine checks it again before it makes the card.
function unitAskBody(b: Body): Body | string {
  const m = b.missing;
  if (typeof m !== "object" || m === null || Array.isArray(m)) return "Say which unit is missing.";
  const x = m as Body;
  for (const k of Object.keys(x)) if (!["name", "label", "what", "reads", "makes", "capability", "settings"].includes(k)) return "That is not part of a unit.";
  if (typeof x.name !== "string" || !UNIT.test(x.name)) return "A unit's name is a short snake_case word.";
  for (const k of ["label", "what", "makes", "capability"]) if (typeof x[k] !== "string" || (x[k] as string).length > 400) return "Describe the unit in short words.";
  const words = (v: unknown, max: number, len: number) => v === undefined || (Array.isArray(v) && v.length <= max && v.every((w) => typeof w === "string" && w.length <= len));
  if (!words(x.reads, 6, 40) || !words(x.settings, 8, 120)) return "A unit reads up to 6 things and has up to 8 settings.";
  return { app: b.app, missing: { name: x.name, label: x.label, what: x.what, reads: x.reads ?? [], makes: x.makes, capability: x.capability, settings: x.settings ?? [] } };
}
function recipeBody(b: Body): Body | string {
  const f = flowOf(b.recipe);
  return typeof f === "string" ? f : { app: b.app, recipe: f };
}

// A brief for a try or a rehearsal: the same fields and limits as a card's brief, all optional (the engine fills the rest from the workspace).
function tryBrief(v: unknown): Body | null | string {
  if (v === undefined || v === null) return null;
  const r = briefBody({ brief: v });
  return typeof r === "string" ? (r === "Nothing was changed." ? null : r) : (r.brief as Body);
}
export const BUILT_IN_FLOWS = ["reels.still"]; // the built-in templates made of units: the engine tests them as their cards run them
function flowRunBody(b: Body): Body | string {
  const brief = tryBrief(b.brief);
  if (typeof brief === "string") return brief;
  if (b.builtin !== undefined) return typeof b.builtin === "string" && BUILT_IN_FLOWS.includes(b.builtin) ? { app: b.app, builtin: b.builtin, ...(brief ? { brief } : {}) } : "That built-in template is not made of units.";
  if (typeof b.recipe === "string") return RECIPE_ID.test(b.recipe) && b.recipe !== "new" ? { app: b.app, recipe: b.recipe, ...(brief ? { brief } : {}) } : "That is not a reel template.";
  const f = flowOf(b.flow);
  return typeof f === "string" ? f : { app: b.app, flow: f, ...(brief ? { brief } : {}) };
}
// A flow checked without saving: the flow as it stands, or a saved or built-in template by its id (its worst cost, before a live test).
function flowCheckBody(b: Body): Body | string {
  if (b.flow !== undefined) { const f = flowOf(b.flow); return typeof f === "string" ? f : { app: b.app, flow: f }; }
  if (b.recipe === undefined && b.builtin === undefined) return "Send the template.";
  return flowRunBody({ app: b.app, recipe: b.recipe, builtin: b.builtin });
}
// A whole template tested step by step: on stand-ins for $0, or live for the capabilities named (each a model call the flow makes), inside an
// amount the owner accepted. The source decode and the booking are always stand-ins; nothing is booked or posted.
const CAPS = ["text", "vision", "image", "speech"];
export const TEST_ID = /^\d{8}-\d{6}-test-[0-9a-f]{6}$/; // a test's id: when it started, and six hex digits
function flowTestBody(b: Body): Body | string {
  const run = flowRunBody(b);
  if (typeof run === "string") return run;
  const mode = b.mode ?? "rehearse";
  if (mode !== "rehearse" && mode !== "live") return "A test runs on stand-ins or live.";
  if (mode === "rehearse") return { ...run, mode };
  if (!list(b.live, (x) => CAPS.includes(x), 4)) return "Choose what runs live: the script, the pictures, the voice.";
  const accept = b.accept_usd;
  if (typeof accept !== "number" || !Number.isFinite(accept) || accept < 0 || accept > 5) return "A live test spends money: accept from $0 to $5 first.";
  return { ...run, mode, live: b.live, accept_usd: Math.round(accept * 10000) / 10000 };
}
function unitTryBody(b: Body): Body | string {
  const params = paramsOf(b.params);
  if (typeof params === "string") return params;
  const model = choiceOf(b.model);
  const judge = choiceOf(b.judge);
  if (typeof model === "string") return model;
  if (typeof judge === "string") return judge;
  const brief = tryBrief(b.brief);
  if (typeof brief === "string") return brief;
  const mode = b.mode ?? "rehearse";
  if (!["rehearse", "dry", "live"].includes(mode as string)) return "A try is rehearsed, dry or live.";
  if (b.candidates !== undefined && !isInt(b.candidates, 1, 4)) return "A try makes 1 to 4 candidates.";
  const accept = b.accept_usd ?? 0;
  if (typeof accept !== "number" || !Number.isFinite(accept) || accept < 0 || accept > 5) return "Accept from $0 to $5 for a live try.";
  if (mode === "live" && b.accept_usd === undefined) return "A live try spends money: accept its worst cost first."; // $0 is fine for Claude, inside its monthly limit; the engine refuses less than the worst cost
  return { app: b.app, params, mode, accept_usd: accept, ...(model ? { model } : {}), ...(judge ? { judge } : {}), ...(brief ? { brief } : {}),
    ...(b.candidates !== undefined ? { candidates: b.candidates } : {}) };
}

function unitNameBody(b: Body): Body | string {
  if (typeof b.name !== "string" || b.name.length > 60) return "A unit's name must be 60 characters or fewer (empty goes back to its own).";
  if (b.note !== undefined && b.note !== null && (typeof b.note !== "string" || b.note.length > 300)) return "The note must be 300 characters or fewer.";
  return { app: b.app, name: b.name.trim(), ...(typeof b.note === "string" && b.note.trim() ? { note: b.note.trim() } : {}) };
}

function promptSaveBody(b: Body): Body | string {
  if (typeof b.name !== "string" || !PROMPT_NAME.test(b.name) || b.name.includes("..")) return "That is not a prompt of this workspace.";
  if (typeof b.body !== "string" || b.body.trim().length < 40 || b.body.length > 60_000) return "A prompt is 40 to 60,000 characters.";
  if (b.note !== undefined && b.note !== null && (typeof b.note !== "string" || b.note.length > 300)) return "The note must be 300 characters or fewer.";
  return { app: b.app, name: b.name, body: b.body, ...(typeof b.note === "string" && b.note.trim() ? { note: b.note.trim() } : {}) };
}

function workspaceSaveBody(b: Body): Body | string {
  if (!b.body || typeof b.body !== "object" || Array.isArray(b.body)) return "Settings are a mapping of names to values.";
  if (b.note !== undefined && (typeof b.note !== "string" || b.note.length > 200)) return "The note must be 200 characters or fewer.";
  if (b.base !== undefined && !isInt(b.base, 0, 1_000_000)) return "Load the settings again first.";
  return { body: b.body, ...(typeof b.note === "string" && b.note.trim() ? { note: b.note.trim() } : {}), ...(b.base !== undefined ? { base: b.base } : {}) };
}

// The only engine routes this app may call. Nothing else is reachable through it.
type OpSpec = { path: (id: string) => string; body: (b: Body) => Body | string; app?: true; noId?: true; idPattern?: RegExp; idMessage?: string;
  maxBody?: number; notFound?: string }; // notFound: a 404 is about this op's own thing (a template, a prompt), not a card
const OPS = {
  decision_work: { app: true, path: (id) => `/api/missions/${id}/decision-work`, body: decisionWorkBody },
  review_evidence: { app: true, path: (id) => `/api/missions/${id}/review-evidence`, body: reviewEvidenceBody },
  cursor_edits: { app: true, path: (id) => `/api/missions/${id}/cursor-edits`, body: appOnlyBody },
  acceptance: { app: true, path: (id) => `/api/missions/${id}/acceptance`, body: acceptanceBody },
  release_evidence: { app: true, path: (id) => `/api/missions/${id}/shipped`, body: releaseEvidenceBody },
  decide: { path: (id) => `/api/missions/${id}/decide`, body: decideBody },
  stop_all: { path: () => "/api/settings/stop", body: (b) => (typeof b.on === "boolean" ? { on: b.on } : "Say whether to stop or start."), noId: true }, // "Stop everything" (on) or "Start again" (off): no new step starts, running steps are cut short
  alert_snooze: { path: () => "/api/alerts/snooze", body: (b) => (typeof b.key === "string" && /^[a-zA-Z0-9:_. -]{1,80}$/.test(b.key) && isInt(b.days, 1, 30) ? { key: b.key, days: b.days } : "Pick an alert and 1 to 30 days."), noId: true },
  adopt_pr: { app: true, path: (id) => `/api/missions/${id}/adopt-pr`, body: adoptPrBody }, // records a pull request made outside this card, after the owner looked at its changes
  close: { app: true, path: (id) => `/api/missions/${id}/close`, body: closeBody }, // ends a card as already done, not needed, or a duplicate: done, not killed
  clear_hold: { app: true, path: (id) => `/api/missions/${id}/clear-hold`, body: clearHoldBody }, // "I checked it, run it again" for a step parked with no receipt
  mark_sent: { app: true, path: (id) => `/api/outreach/${id}/delivery`, body: markSentBody, idPattern: TOUCH, idMessage: "That is not a note." }, // a note stuck in "sending": it was, or was not, sent
  tweak: { path: (id) => `/api/missions/${id}/tweak`, body: tweakBody },
  pin: { app: true, path: (id) => `/api/missions/${id}/pin`, body: (b) => (typeof b.on === "boolean" ? { app: b.app, on: b.on } : "Say whether to pin the card or unpin it.") }, // a view mark: the card leads its Queue column; nothing about its run changes
  coding_finding: { app: true, path: (id) => `/api/missions/${id}/coding-finding`, body: (b) => codingBody(b, "report") },
  retry_finding: { app: true, path: (id) => `/api/missions/${id}/retry-finding`, body: (b) => codingBody(b, "evidence") },
  resume: { path: (id) => `/api/missions/${id}/resume`, body: () => ({}) },
  raise_limit: { path: (id) => `/api/missions/${id}/raise_limit`, body: (b) =>
    typeof b.to_usd === "number" && Number.isFinite(b.to_usd) && b.to_usd > 0 && b.to_usd <= 20 && /^\d{1,2}(\.\d{1,2})?$/.test(String(b.to_usd)) ? { to_usd: b.to_usd }
      : "Enter the new limit in dollars, up to $20, with at most two decimal places." }, // the owner raises one card's Claude limit after a "Claude limit" pause; Resume never does
  stop: { path: (id) => `/api/missions/${id}/stop`, body: stopBody },
  agent_card: { path: (id) => `/api/missions/${id}/agent`, body: () => ({}) }, // a new waiting card, the same card with the coding agent added; it needs its own yes. Only for a card paused on a handoff
  promote: { path: (id) => `/api/ideas/${id}/promote`, body: () => ({}) },
  mix: { app: true, path: () => "/api/mix", body: mixBody, noId: true }, // makes a card from chosen parts; it is checked and scored like any other, nothing runs
  market_run: { app: true, path: () => "/api/market/run", body: appOnlyBody, noId: true }, // one loop run on free sources; the engine caps its own model spend
  editing_comment: { app: true, path: () => "/api/editing/comment", body: editingCommentBody, noId: true }, // stores a comment and turns it into a rule with one very small model call
  editing_rule: { app: true, path: (id) => `/api/editing/rules/${id}`, body: editingRuleBody, idPattern: RULE, idMessage: "That is not a rule id." }, // switches a rule on or off, or rewords it
  editing_gap: { app: true, path: () => "/api/editing/gap", body: editingGapBody, noId: true }, // makes one reels card for a gap; reviewed and queued like any card
  market_make: { app: true, path: () => "/api/market/make", body: marketMakeBody, noId: true }, // without preview: one Images + voice card that waits for the yes in the Queue; with it: what it would do and cost, nothing stored
  search_run: { app: true, path: () => "/api/search/run", body: appOnlyBody, noId: true }, // one run in the background; the engine caps its own spend
  search_card: { app: true, path: (id) => `/api/search/questions/${id}/card`, body: searchCardBody, idPattern: QUESTION, idMessage: "That is not a question id." }, // one web card for a question
  search_mention: { app: true, path: () => "/api/search/mentions", body: mentionBody, noId: true }, // a decision card for one cited site; yes only records the intent
  search_propose: { app: true, path: () => "/api/search/propose", body: appOnlyBody, noId: true }, // one model call; at most two cards
  schedule_set: { app: true, path: (id) => `/api/schedules/${id}`, body: scheduleBody, idPattern: JOB, idMessage: "That is not a scheduled job." }, // when a job runs, and nothing else
  provider_budget: { path: (id) => `/api/pricing/${id}/budget`, idPattern: /^[a-z][a-z0-9_-]{0,39}$/, idMessage: "Unknown provider.", body: (b) => {
    const v = b.cap_usd;
    return typeof v === "number" && Number.isFinite(v) && /^\d{1,12}(\.\d{1,2})?$/.test(String(v)) ? { cap_usd: v } : "Enter a nonnegative amount with at most two decimal places.";
  } },
  prefs_set: { app: true, path: (id) => `/api/prefs/${id}`, body: prefsBody, idPattern: /^(limits|lanes|routes|formats|scoring|search_engines)$/, idMessage: "That is not a setting." },
  command: { app: true, path: () => "/api/command", body: commandBody, noId: true }, // one planner call; the card still waits for a yes
  posts_confirm: { app: true, path: () => "/api/whiteboard/posts/confirm", body: appOnlyBody, noId: true }, // the posts read, once, now; free
  // A key typed on the Whiteboard: sent once to the engine on this Mac, written to its key file, never sent back. The value is checked here first,
  // so a malformed one never reaches the engine (whose validation errors would echo it).
  key_save: { path: (id) => `/api/keys/${id}`, idPattern: KEY_NAME, idMessage: "That is not a key name.", body: (b) =>
    typeof b.value === "string" && KEY_VALUE.test(b.value.trim()) ? { value: b.value.trim() } : "A key is 8 to 600 characters, with no spaces or quotes." },
  key_remove: { path: (id) => `/api/keys/${id}/remove`, idPattern: KEY_NAME, idMessage: "That is not a key name.", body: () => ({}) },
  key_test: { path: (id) => `/api/keys/${id}/test`, idPattern: KEY_NAME, idMessage: "That is not a key name.", body: () => ({}) },
  numbers_refresh: { app: true, path: () => "/api/numbers/refresh", body: appOnlyBody, noId: true }, // a free re-read of our own numbers; no model, no spend
  market_pull: { app: true, path: () => "/api/market/pull", body: appOnlyBody, noId: true }, // a priced card; nothing is bought until the yes
  market_lane_run: { app: true, path: (id) => `/api/market/lanes/${id}/run`, body: appOnlyBody, idPattern: LANE, idMessage: "That is not a lane." }, // YouTube: one capped run in the worker; a paid lane: a priced card that waits for the yes
  market_lane_suggest: { app: true, path: (id) => `/api/market/lanes/${id}/suggest`, body: appOnlyBody, idPattern: LANE, idMessage: "That is not a lane." }, // one capped model call; adds idea cards, makes no Queue card
  market_decide: { app: true, path: (id) => `/api/market/patterns/${id}/decide`, body: marketDecideBody, idPattern: PATTERN }, // only records the owner's tick
  market_write: { app: true, path: (id) => `/api/market/patterns/${id}/write`, body: marketWriteBody, idPattern: PATTERN }, // one small model call; makes openings, no card, posts nothing
  market_card: { app: true, path: (id) => `/api/market/patterns/${id}/card`, body: appOnlyBody, idPattern: PATTERN }, // one card with seven reels across the books; the engine writes the openings and the critic scores it; one card that waits for the yes in the Queue
  studio_propose: { app: true, path: () => "/api/studio/propose", body: studioBody, noId: true }, // without confirm: a price quote only; with it: waiting cards, nothing rendered or posted
  template_save: { path: (id) => `/api/templates/${id}`, body: templateBody, idPattern: TEMPLATE, idMessage: "That is not a template." }, // a new version of a template's settings; new cards use it, made cards keep theirs
  plan_set: { path: (id) => `/api/missions/${id}/plan`, body: planBody }, // how one waiting card runs; its signature changes, so the Yes must be read again
  quick_fix: { app: true, path: () => "/api/product/quick-fix", body: quickFixBody, noId: true }, // builds a fix card from a stored problem: no model, no outside service
  app_create: { path: () => "/api/apps/scaffold", body: appCreateBody, noId: true }, // one new app, store or outreach, for user me
  outreach_run: { app: true, path: () => "/api/outreach/run", body: appOnlyBody, noId: true },
  outreach_push: { app: true, path: (id) => `/api/outreach/ideas/${id}/push`, body: appOnlyBody, idPattern: IDEA, idMessage: "That is not an idea." },
  outreach_brief: { app: true, path: () => "/api/outreach/brief", body: outreachBriefBody, noId: true },
  outreach_log: { app: true, path: (id) => `/api/outreach/touches/${id}/log`, body: outreachLogBody, idPattern: TOUCH, idMessage: "That is not a note." },
  stores_refresh: { app: true, path: () => "/api/stores/refresh", body: appOnlyBody, noId: true }, // a free read of both stores; no model, no spend
  cpp_review: { app: true, path: () => "/api/cpp/review", body: cppReviewBody, noId: true, maxBody: 20_000 }, // a local design note; nothing is published or sent to a model
  cpp_current: { app: true, path: () => "/api/cpp/current-design", body: cppCurrentBody, noId: true }, // one family's current design, or a demotion; not a store write
  cpp_refresh: { app: true, path: () => "/api/cpp/refresh", body: appOnlyBody, noId: true }, // re-read registered design manifests; the request cannot name a path
  cpp_publish: { app: true, path: () => "/api/cpp/publish", body: cppPublishBody, noId: true }, // a waiting publish card for the list the owner saw; nothing reaches App Store Connect before the owner's yes and the Claude session
  stores_fetch: { app: true, path: () => "/api/stores/fetch", body: storesFetchBody, noId: true }, // the agent reads what no built path reaches; without confirm: the quote only
  stores_more: { app: true, path: () => "/api/stores/suggestions/more", body: storesMoreBody, noId: true }, // "Find more": one model pass; without the accepted price it only returns the quote
  suggestion_card: { app: true, path: (id) => `/api/stores/suggestions/${id}/card`, body: appOnlyBody, idPattern: SUGGESTION, idMessage: "That is not a suggestion." }, // one waiting card in the Queue; nothing runs
  suggestion_dismiss: { app: true, path: (id) => `/api/stores/suggestions/${id}/dismiss`, body: appOnlyBody, idPattern: SUGGESTION, idMessage: "That is not a suggestion." },
  held_send: { app: true, path: (id) => `/api/today/held/${id}/send`, body: appOnlyBody }, // moves a card the critic held to Waiting on you; it still needs his yes
  restart_posting: { app: true, path: () => "/api/today/restart-posting", body: storesMoreBody, noId: true }, // without the accepted price: the quote only; with it: one reels card that waits for his yes
  outreach_release: { app: true, path: (id) => `/api/outreach/touches/${id}/release`, body: appOnlyBody, idPattern: TOUCH, idMessage: "That is not a note." },
  template_switch: { app: true, path: (id) => `/api/missions/${id}/template`, body: (b) => (typeof b.to === "string" && MEMBER.test(b.to) ? { app: b.app, to: b.to } : "Choose a template of the same family.") }, // the card is made again from its brief with that template; it needs a new yes
  brief_set: { app: true, path: (id) => `/api/missions/${id}/brief`, body: briefBody }, // the card is made again from the changed brief; it needs a new yes
  recipe_save: { app: true, path: (id) => (id === "new" ? "/api/recipes" : `/api/recipes/${id}`), body: recipeBody, idPattern: RECIPE_ID, idMessage: "That is not a reel template.", maxBody: 16_000, notFound: "No such template in this workspace." }, // a new template or part, or a new version of one; cards already made keep theirs
  recipe_archive: { app: true, path: (id) => `/api/recipes/${id}/archive`, body: (b) => (typeof b.archived === "boolean" ? { app: b.app, archived: b.archived } : "Say whether to archive it."), idPattern: RECIPE_ID, idMessage: "That is not a reel template.", notFound: "No such template in this workspace." },
  unit_name: { app: true, path: (id) => `/api/units/${id}/name`, body: unitNameBody, idPattern: UNIT, idMessage: "That is not a unit.", notFound: "No such unit." }, // the workspace's own name for a unit
  block_save: { app: true, path: (id) => (id === "new" ? "/api/blocks" : `/api/blocks/${id}`), body: blockBody, idPattern: BLOCK_ID, idMessage: "That is not a block.", maxBody: 16_000, notFound: "No such block in this workspace." }, // a new block, or a new version of one; templates keep the version they pinned
  block_archive: { app: true, path: (id) => `/api/blocks/${id}/archive`, body: (b) => (typeof b.archived === "boolean" ? { app: b.app, archived: b.archived } : "Say whether to archive it."), idPattern: BLOCK_ID, idMessage: "That is not a block.", notFound: "No such block in this workspace." },
  block_draft: { app: true, path: () => "/api/blocks/draft", body: (b) => (typeof b.ask === "string" && b.ask.trim().length >= 10 && b.ask.length <= 600 ? { app: b.app, ask: b.ask.trim() } : "Describe the block in 10 to 600 characters."), noId: true }, // one Claude call proposes a block; code checks it; nothing is saved
  unit_ask: { app: true, path: () => "/api/units/ask", body: unitAskBody, noId: true }, // a waiting engineering card to build a missing unit; no model call
  block_upgrade: { app: true, path: (id) => `/api/blocks/${id}/upgrade`, body: (b) => ({ app: b.app }), idPattern: BLOCK_ID, idMessage: "That is not a block.", notFound: "No such block in this workspace." }, // every template and part on an older version moves to the newest, each as a new version of its own, checked first
  unit_try: { app: true, path: (id) => `/api/units/${id}/try`, body: unitTryBody, idPattern: UNIT, idMessage: "That is not a unit.", maxBody: 16_000, notFound: "No such unit." }, // one unit on its own: rehearsed or dry for free, live only inside the accepted amount
  flow_check: { app: true, path: () => "/api/flows/check", body: flowCheckBody, noId: true, maxBody: 16_000, notFound: "No such template in this workspace." }, // checks a flow without saving it; nothing runs
  flow_rehearse: { app: true, path: () => "/api/flows/rehearse", body: flowRunBody, noId: true, maxBody: 16_000, notFound: "No such template in this workspace." }, // the whole flow for $0: stand-ins for every model call, code for real
  flow_test: { app: true, path: () => "/api/flows/test", body: flowTestBody, noId: true, maxBody: 16_000, notFound: "No such template in this workspace." }, // a whole template step by step in the background; source and booking are stand-ins, nothing is booked; live only inside the accepted amount
  flow_test_stop: { app: true, path: (id) => `/api/flows/tests/${id}/stop`, body: appOnlyBody, idPattern: TEST_ID, idMessage: "That is not a test.", notFound: "No such test in this workspace." }, // the test ends after the call running now
  prompt_save: { app: true, path: () => "/api/prompts/save", body: promptSaveBody, noId: true, maxBody: MAX_ANY, notFound: "No such prompt in this workspace." }, // a new production version in Langfuse; the next call uses it
  workspace_save: { path: (id) => `/api/workspaces/${id}`, idPattern: WS_PART, idMessage: "That is not a workspace's settings.", maxBody: MAX_ANY, notFound: "Save the workspace's main settings first.", body: workspaceSaveBody }, // a new version of one settings document; refused if it changed since it was opened
  workspace_revert: { path: (id) => `/api/workspaces/${id}/revert`, idPattern: WS_PART, idMessage: "That is not a workspace's settings.", notFound: "No such version.", body: (b) => (isInt(b.version, 1, 1_000_000) ? { version: b.version } : "Pick a version.") }, // an earlier version back, as a new one
  workspace_import: { path: () => "/api/workspaces/import", noId: true, body: (b) => (b.app === undefined || (typeof b.app === "string" && /^[a-z0-9][a-z0-9_-]{0,31}$/.test(b.app)) ? (b.app ? { app: b.app } : {}) : "That is not a workspace.") }, // seed files into the database where a part is not saved yet
} satisfies Record<string, OpSpec>;
export type Op = keyof typeof OPS;


const refuse = () => new Response("Forbidden", { status: 403, headers: { "Content-Type": "text/plain" } });
const reply = (status: number, body: Body) => Response.json(body, { status, headers: { "Cache-Control": "no-store" } });
const fail = (status: number, message: string) => reply(status, { ok: false, message });

export async function handleAct(request: Request, deps: Deps): Promise<Response> {
  if (request.method !== "POST") return new Response("Read the screens with GET; actions use POST.", { status: 405, headers: { Allow: "POST" } });

  // Other websites: right host and origin, same-origin fetch, JSON, and a header a cross-site form cannot set.
  const host = request.headers.get("host");
  if (!host || !ALLOWED_HOSTS.includes(host)) return refuse();
  if (request.headers.get("origin") !== `http://${host}`) return refuse();
  const site = request.headers.get("sec-fetch-site");
  if (site !== null && site !== "same-origin") return refuse();
  if (!(request.headers.get("content-type") ?? "").toLowerCase().startsWith("application/json")) return refuse();
  if (request.headers.get(CHECK_HEADER) !== "1") return refuse();

  let input: Body;
  let raw = "";
  try {
    raw = await request.text();
    if (raw.length > MAX_ANY) return fail(413, "That request is too large.");
    const parsed: unknown = JSON.parse(raw);
    if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) throw new Error();
    input = parsed as Body;
  } catch {
    return raw.length > MAX_BODY ? fail(413, "That request is too large.") : fail(400, "That request could not be read.");
  }

  const op: OpSpec | null = typeof input.op === "string" && Object.hasOwn(OPS, input.op) ? OPS[input.op as Op] : null;
  if (!op) return fail(raw.length > MAX_BODY ? 413 : 400, raw.length > MAX_BODY ? "That request is too large." : "That action is not allowed.");
  if (raw.length > (op.maxBody ?? MAX_BODY)) return fail(413, "That request is too large.");
  if (!op.noId && (typeof input.id !== "string" || !(op.idPattern ?? ID).test(input.id))) return fail(400, op.idMessage ?? (op.idPattern ? "That is not a pattern id." : "That is not a card id."));
  const given = typeof input.payload === "object" && input.payload !== null && !Array.isArray(input.payload) ? (input.payload as Body) : {};
  if (op.app && (typeof given.app !== "string" || !APP.test(given.app))) return fail(400, "That is not an app.");
  const payload = op.body(given);
  if (typeof payload === "string") return fail(400, payload);

  let token: string;
  try {
    token = await deps.readToken();
    if (!token) throw new Error();
  } catch {
    return fail(500, "This interface cannot read the engine's key, so it cannot send anything.");
  }
  const scrub = (s: string) => s.split(token).join("");

  let res: Response;
  try {
    res = await deps.fetchEngine(`${deps.engineUrl}${op.path(String(input.id))}`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-CC-Token": token, "X-CC-Actor": "owner-ui" }, // the engine records who pressed
      body: JSON.stringify(payload),
      cache: "no-store",
      credentials: "omit",
      signal: AbortSignal.timeout(90_000), // promoting an idea waits for the critic
    });
  } catch {
    return fail(502, "The engine cannot be reached, so nothing was sent.");
  }

  let data: unknown = null;
  try {
    data = await res.json();
  } catch {
    // an engine error page: handled below
  }
  const body: Body = typeof data === "object" && data !== null && !Array.isArray(data) ? (data as Body) : {};
  // The product route answers 200 with {ok: false, reason} when it makes no card.
  if (res.ok && body.ok === false && body.needs === "accept") return reply(200, { ...body, ok: true }); // the price to accept, not a failure
  if (res.ok && body.ok === false) return fail(409, typeof body.reason === "string" && body.reason ? scrub(body.reason) : "The engine could not do that.");
  if (res.ok) return reply(200, { ...body, ok: true });

  const detail = typeof data === "object" && data !== null && "detail" in data && typeof data.detail === "string" ? scrub(data.detail) : "";
  if (res.status === 403) return fail(502, "The engine did not accept this interface's key.");
  if (res.status === 404) return fail(404, op.notFound ? detail || op.notFound : "The engine does not have that card any more.");
  return fail(res.status >= 400 && res.status < 500 ? res.status : 502, detail || "The engine could not do that.");
}
