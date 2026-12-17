import type { Whiteboard } from "./whiteboard";
// Only the fields the screens read. Shapes follow docs/api-v1.md in the engine repo.
export type AppAccount = { app_id: string; user_id: string; kind: "store" | "outreach" | string; name: string };

export type Status = {
  stop: boolean;
  timer: { installed: boolean; last_tick: string | null };
  spend: { month: string; spent_usd: number; cap_usd: number | null };
  // Phase 3: each provider against its own cap. Missing on an older engine.
  spend_by_provider?: Record<string, ProviderSpend>;
  missions: { running: number; limit: number };
  posting?: Posting; // false when the planner is off and nothing that posts is waiting, running or booked
  user_id?: string;
  apps?: AppAccount[];
  worker?: Worker; // the engine sends it; the board's own poll no longer needs a separate read
};

export type ProviderSpend = { name?: string; models_allowed?: number | null; month_usd: number; cap_usd: number | null };

export type RateRow = [number, number, number];
export type ProviderPricing = { name: string; key_saved: boolean; source: string; text: Record<string, RateRow>;
  image: Record<string, RateRow>; long_context: Record<string, { above: number; rates: RateRow }>;
  cache_write_factor: number | null; search_usd: number };

export type Stage = {
  key: "make" | "check" | "post" | "measure" | "learn" | "ad_candidate";
  count: number;
  unit: string;
  fact: string;
  detail: { no_results?: number; gate_open?: boolean };
};

export type Flow = {
  app: string;
  kind?: "store" | "outreach" | string;
  next_up: { title: string | null; channel_name: string; at: string; timezone: string } | null;
  stages: Stage[];
  pass_line: {
    channel_name: string;
    min_s: number;
    max_s: number;
    own_history: boolean;
    posts: number;
    first_day: string | null;
    last_day: string | null;
    median: number | null;
    pass: number | null;
    stop: number | null;
    target: { value: number } | null;
    basis: string;
  };
  best: {
    short_s: number;
    top: { post_id: string; hook: string | null; length_s: number; views: number; watch_ratio: number }[];
    median_watch_ratio: { under_short: number | null; from_short: number | null };
  };
  waiting: { decisions: { waiting: number; limit: number; free: number }; cards: number; ideas: number };
  blockers: { key: string; text: string }[];
  platforms: {
    channels: { channel: string; name: string; posts: number; with_views: number; median_views: number | null; watch_known: boolean }[];
    lanes_off: Record<string, string>;
  };
  openings: {
    channel_name: string;
    min_posts: number;
    rows: { hook_type: string; posts: number; mean_watch_ratio: number; enough: boolean }[];
  };
};

export type CodingStep = { job_id: string; recorded_at: string } & (
  | { mode: "handoff"; retry_context: string }
  | { mode: "finding"; category: string; reason: string; body: string; truncated: boolean; checks?: string | null }
);

export type BillingScope = { repair_scope?:{repo:string; model:string; max_usd:number; local_cache?:{max_days:number; series:string[]}}; max_usd?:number; sources?: Record<string,string>; local_snapshot?: {day:string; source:string; metric:string; value:number}[];
  missing_proof?:string; permissions?: string; previous_evidence?: {summary?:string; checked_at?:string} | null };
export type TaskBrief = {
  version: 1; title: string; description: string; rationale: string;
  source: { area: string | null; reference: string | null; facts: Record<string, string> };
  request: string; outcome: string | null; question: string | null; evidence: string[];
  limits: {days: number; purchase_usd: number; model_usd: number | null; publishes: {channel: string; count: number}[]};
  template: string | null; template_inferred?: boolean; template_version: number | null; steps: string[]; acceptance: string[];
};
export type PublishChanges = {
  pages: {name: string; change: string; screens: string}[];
  screens: {design: string; labels: string[]}[];
  kept: string;
  skipped: {name: string; why: string}[];
};
export type Card = {
  app?: string;
  actions?: Action[];
  coding?: CodingStep | null;
  brief?: TaskBrief;
  completion_policy?:{release?:boolean;observe_hours?:number;checks:{label:string;kind:string;window_days?:number}[]}|null;
  source_question?: string | null;
  billing_scope?: BillingScope | null;
  /** A CPP publish card (cc/cpp_publish.py::changes): what each page gets, in a few words. */
  publish_changes?: PublishChanges | null;
  engineering_brief?: {repo_label?:string; root_cause?:string; plan?:string[]; files?:string[]; tests?:string[]; success_note?:string; rollback?:string} | null;
  id: string;
  status?: string;
  lane: string;
  title: string;
  theme: string | null;
  result: string | null;
  why: string | null;
  question: string | null;
  cites: string[];
  days: number;
  day: number | null;
  lines: { metric: string | null; baseline: number | null; pass: number | null; stop: number | null; min_sample: number | null; decide_on: string | null };
  basis: string | null;
  target: number | null;
  kill_rule: string;
  locks: { keys: string[]; cooldown_days: number };
  show_me_first: boolean;
  costs: { buys: { provider: string; what: string; unit_price: string; max_usd: number }[]; max_usd: number; spent_usd: number; model_usd: number };
  steps: { type: string; publishes: boolean }[];
  publishes: { channel: string; count: number }[];
  checks: string[];
  // pass_mark: the score a card the planner proposes needs (8). asked_by_owner: the owner asked for this card, so a lower score did not hold it back.
  critic: { by: string | null; score: number | null; reasons: string[]; pass_mark?: number | null; asked_by_owner?: boolean } | null;
  pause_reason: string | null;
  later: boolean;
  back_at: string | null;
  signature: string;
  series?: { people: { name: string; email: string; why: string; touches: { day: number; channel: string; subject: string; body: string }[] }[] } | null;
  sheet: Sheet | null;
  pipeline?: Pipeline | null; // what has run so far; null or missing on a card that has not started
  // The engine's own reading of where the card is.
  phase: Phase;
  need: Need | null;
  phase_why?: string | null;
  pr_url?: string | null; // the draft PR the agent opened, on a card that waits for review
  step?: string | null;
  heartbeat_s?: number | null;
  handoff_path?: string | null;
  now?: { kind: string; text: string; at: string } | null;
  spent_usd?: number;
  // Phase 2: how it runs, what it would cost, and whether it can start.
  run?: RunSettings | null;
  template?: string | null;
  template_version?: number | null;
  template_key?: string | null;
  template_name?: string | null;
  template_inferred?: boolean;
  quote?: Quote | null;
  preflight?: Preflight | null;
  release_prefill?: ReleasePrefill | null;
  pinned_at?: string | null; // the owner pinned it to the top of its column; null or missing is not pinned
  created_at?: string | null;
  updated_at?: string | null;
};

export type RunSettings = { show_me_first: boolean; ask_before: string[]; retries: number; claude_max_usd: number; models: Record<string, string>; agent?: boolean };
export type Quote = { conditional_repair_usd?:number; claude_max_usd: number; buys_max_usd: number; total_max_usd: number; typical_usd: number | null; typical_n: number };
export type Preflight = { ok: boolean; items: { name: string; ok: boolean; fix: string }[] };
type TemplateConn = { id: string; name: string; state: ConnState; note: string; any_of: boolean };
export type FlowStep = {
  order: number; type: string; label?: string; what?: string;
  code?: { file: string; line: number | null; function: string | null } | null;
  gated?: boolean; publishes?: boolean; when?: string;
  roles?: (string | { role: string; model?: string })[]; connections?: (string | { id?: string; name?: string })[];
  stops_for_you?: string | boolean | null;
};
type TemplateCounts = { waiting: number; ready: number; running: number; blocked: number; results: number; done: number };
export type Template = {
  prompts?: {name: string; title: string}[];
  key?: string; name?: string; flow?: FlowStep[]; counts?: TemplateCounts; recent?: { mission_id: string; title: string; phase: string; at: string }[];
  agent_capable?: boolean;
  id: string; what: string; covers: string; version: number;
  settings: RunSettings; defaults: RunSettings; locked: boolean; locked_why: string | null;
  steps: string[]; askable: string[]; roles: { role: string; default: string }[]; model_choices: string[];
  connections: TemplateConn[]; history: { version: number; at: string; note: string; changes: string[] }[]; cards: number;
};
export type ConnState = "live" | "idle" | "missing" | "locked";
export type Connection = { id: string; name: string; kind: string; check: string; state: ConnState; note: string; fix: string; used_by: string[] };

export type Phase = "idea" | "you" | "ready" | "running" | "stalled" | "blocked" | "results" | "done";
export type Need = "acceptance" | "review_evidence" | "release" | "outreach_review" | "yes" | "answer" | "preview" | "handoff" | "retry" | "go" | "limit" | "review" | "look";
// What the owner can do on a card now: the engine sends the list (cc/actions.py) and the screens draw buttons only from it.
export const ACTION_OPS = ["go", "retry", "resume", "merged", "retry_evidence", "adopt_pr", "replan", "close", "raise_limit", "record_delivery", "record_release", "cursor_edits", "agent_version", "clear_hold", "answer", "approve", "scout", "stop"] as const;
export type ActionOp = (typeof ACTION_OPS)[number];
export type Action = { op: ActionOp; label: string; primary?: boolean; hint?: string; job_id?: string }; // job_id: the step to clear, when the engine names it (clear_hold)
export type Worker = { on: boolean; heartbeat_s: number | null; job_id: string | null };

// One run, read from /runs/{id}: the steps with their state, and the trace of what happened.
export type RunStepState = "todo" | "queued" | "running" | "stalled" | "done" | "failed" | "paused" | "canceled";
export type RunStep = { job_id?: string; type: string; label: string; state: RunStepState; attempts: number; started_at: string | null; finished_at: string | null; run_after: string | null; note: string | null };
export type RunEvent = { job_id?: string | null; mission_id?: string; id: number; at: string; kind: string; step: string | null; text: string; cost_usd: number; data: unknown };
export type Investigation = {state: "no_change"; reason?:string; category?:"scope_conflict"|"already_satisfied"|"missing_evidence"|"unclassified"; job_id: string; body: string; truncated: boolean; historical_excerpt: boolean;
  checks: "not_run" | "failed"; model: string | null; repo: string | null; tool_uses: number | null; cost_usd: number | null; recorded_at: string};
type CursorHandoff = {workspace: string; brief_path: string; instructions: string; can_verify?: boolean};
export type BillingFollowup = {mission_id:string; scope:string; anchor_at:string; state:string; due_at:string|null; checked_at:string|null;
  attempts:number; max_attempts:number; summary:string; window_start?:string;window_end?:string|null;
  collector:{state:string;summary:string}; delivery:{state:string;summary:string}};
export type WorkflowStatus = { app:string; mission_id:string; before:number|null; state:string; delivered:boolean; due_at:string|null;
  checks:{label:string;passed:boolean;reference:string|null;detail?:string|null}[];
  inputs:{consumer_id:string;producer_id:string;event_id:number|null;producer:string;consumer:string}[];
  children:{id:string;title:string;status:string}[];
  transitions:{id:number;entity:string;prior:string|null;state:string;step:string|null;at:string}[] };
export type Run = {
  brief?: TaskBrief;
  workflow?:WorkflowStatus;
  source_question?:string | null;
  billing_followup?: BillingFollowup | null;
  verification?: {state:string;criterion:string;due_at:string|null;metric:string|null;receipt_error:string|null;
    observations?:{day:string;source:string;metric:string;dim:string|null;value:number|null}[];
    acceptance:{checked_at:string; passed:boolean;summary:string;reference:string;source:string}|null;
    release:{version:string;commit?:string;pr_url?:string;checks:string;shipped_at:string}|null} | null;
  investigation?: Investigation | null; billing_recovery?: boolean; cursor_handoff?: CursorHandoff | null;
  billing_report?: {summary?: string; next?: string; [key:string]: unknown} | null;
  parent_id?: string | null; answer_only?: boolean;
  outcome?: { verdict: string | null; numbers: string[]; summary: string | null; lesson: string | null; next: string | null };
  prompt_uses?: PromptUse[]; app?: string;
  mission_id: string;
  title: string;
  lane: string;
  template: string | null;
  template_key?: string | null;
  template_name?: string | null;
  template_inferred?: boolean;
  template_version?: number | null;
  phase: Phase;
  need: Need | null;
  phase_why: string | null;
  heartbeat_s: number | null;
  worker: Worker | null;
  steps: RunStep[];
  events: RunEvent[];
  spent_usd: number;
  max_usd: number;
};

// The sheet read before a yes. The first five fields are on every reels card; the rest are filled on a card made from a market pattern.
type SheetReel = { id: string; title: string; account: string | null; url: string | null; thumb: string | null; outlier: number | null; views: number | null; opening: string | null };
export type SheetSource = {
  pattern: { id: string; template: string; why: string | null; hook_type: string | null; format: string | null; reels: number; accounts: number; median_outlier: number | null; score: number };
  reels: SheetReel[];
};
// A card with several videos (a pattern card: seven, one a day across the books) lists each in `videos`; then `book` names every book and `chapter` is null.
type SheetVideo = { n: number; book: string; chapter: number | null; chapter_title: string | null; opening: string; when: string | null };
export type SheetOurs = { book: string; chapter: number | null; chapter_title: string | null; format: string; seconds: string | null; opening: string | null; closing: string | null; beats: { at: string; what: string }[]; videos?: SheetVideo[] };
export type Sheet = {
  script: string;
  shots: string[];
  voice: string;
  music: string;
  price: string;
  source?: SheetSource | null;
  ours?: SheetOurs | null;
  made?: { route: string; how: string; note: string | null } | null;
  posting?: { channels: string[]; when: string | null; note: string | null } | null;
};

// A card's own pipeline: its steps in order with what each has done, and the reels it has made so far.
type PipelineStep = { type: string; state: "done" | "running" | "waiting" | "failed" | "todo" | string; at: string | null; note: string | null };
type PipelineReel = {
  id: string;
  hook: string | null;
  book: string | null;
  format: string | null;
  stage: "written" | "made" | "checked" | "held" | "booked" | "posted" | string;
  poster: boolean; // a picture can be read at /media/{id}/poster on the engine
  checks: { name: string; value: string | null; ok: boolean; note: string | null }[];
  booked: { channel: string; when: string | null }[];
  posts: { channel: string; url: string | null; views: number | null; watch_ratio: number | null }[];
};
type Pipeline = { steps: PipelineStep[]; reels: PipelineReel[] };

export type Result = Card & { verdict: string | null; numbers: string[]; cost_usd: number; lesson: string | null; next_step: string | null };

type ReleasePrefill = { version: string; pr_url: string; checks: string; merged: boolean };
type YourTurnItem = { id: string; app: string; title: string; need: string | null; verb: string; why: string | null; days_waiting: number; created_at: string; max_usd: number; step: string | null };
// Every card that waits for the owner, from the engine's one list (cc/inbox.py). Today's block and the Queue badge both read it.
export type YourTurn = { count: number; ids: string[]; items: YourTurnItem[]; timezone: string; window: string; source: string };
export type Queue = { app?: string; waiting: Card[]; running: Card[]; paused: Card[]; results: Result[]; worker?: Worker; your_turn?: YourTurn };

export type Idea = { id: string; title: string; why: string | null; theme: string | null; created_at: string; expires_at: string };
export type Ideas = {
  stored: number;
  free_total: number;
  per_lane_limit: number;
  total_limit: number;
  lanes: { lane: string; free: number; ideas: Idea[] }[];
};

type ProductSignal = { id: string; severity: string | null; kind: string | null; title: string; why: string | null; source_label: string | null; repo: string | null; cites: string[] | null };
export type Product = {
  tracking_checks?: BillingFollowup[];
  app: string;
  signals: ProductSignal[];
  health: {
    errors: { id: string; type: string | null; message: string | null; users: number | null; count: number | null; source: string | null; screen: string | null }[];
    reviews: { id: string; title: string | null; body: string | null; rating: number | null; theme: string | null }[];
  };
  experiments: {
    posthog: { id: string; name: string | null; flag_key: string | null; status: string | null; rollout_pct: number | null }[];
    revenuecat: { id: string; name: string | null; lookup_key: string | null; is_current: boolean | null }[];
  };
  shipped: { mission_id: string | null; title: string | null; version: string | null; pr_url: string | null; metric_label: string | null; unit: string | null; baseline: number | null; current: number | null; verdict: string | null; days_since: number }[];
  linear: { ready: boolean; project: string; state: string };
  repos: { id: string; label: string; exists: boolean; default_branch: string }[];
  kinds: { id: string; label: string; lane: string; desc: string }[];
  cards: (Pick<Card, "id" | "lane" | "title" | "why"> & { status: string })[];
  missions: Record<"waiting" | "running" | "ideas" | "done", ProductMission[]>;
};
export type ProductMission = { id: string; lane: string; title: string; status: string; why: string | null; result: string | null; created_at: string };

export type Part = {
  id: string;
  kind: "opening" | "story" | "ending";
  text: string;
  book: string | null;
  hook_type: string | null;
  chapter: number | null;
  length_s: number | null;
  clean_master: boolean | null;
  source: string | null;
  posts: number;
  posts_with_views: number;
  median_views: number | null;
  mean_watch_ratio: number | null;
  shares_saves_per_view: number | null;
  last_used: string | null;
  enough: boolean;
};
export type Parts = {
  channel_name: string;
  min_posts: number;
  counts: Record<Part["kind"], number>;
  books: { code: string; name: string }[];
  parts: Part[];
};

export type BoardItem = {
  id: string | null;
  line: string | null;
  book: string | null;
  book_name: string | null;
  format: string | null;
  length_s: number | null;
  parts: { id: string; kind: Part["kind"]; text: string }[];
  held?: boolean;
  reason?: string | null;
  channels?: { channel: string; channel_name: string; at: string }[];
  at?: string | null;
  post_id?: string;
  channel?: string;
  channel_name?: string;
  url?: string | null;
  views?: number | null;
  watch_ratio?: number | null;
};
type BoardColumn = { total: number; items: BoardItem[] };
export type Board = {
  cap: number;
  timezone: string;
  parts: Record<Part["kind"], number>;
  written: BoardColumn;
  stitched: BoardColumn;
  checked: BoardColumn;
  complete: BoardColumn;
  posted: BoardColumn;
  measured: BoardColumn;
  ad_candidate: { total: number; gate_open: boolean; gate: { have: number; need: number } | null; items: { id: string; line: string; tracking_name: string | null; source_reel: string | null }[] };
};

export type Settings = {
  app: string;
  timezone: string;
  default_channels: string[];
  mix: { max_picks: number; within_days: number; formats: string[]; books: { slug: string; code: string; name: string; chapters: { n: number; title: string }[] }[] };
  // What the engine also reports, read only on the Settings screen. Any of it may be missing.
  limits?: Record<string, number>;
  caps_monthly_usd?: Record<string, number>;
  provider_pricing?: Record<string, ProviderPricing>;
  lanes?: { active: string[]; off: Record<string, string> };
  channels?: Record<string, { slots: string[]; route: string }>;
  judged_channel?: string;
  formats?: Record<string, { min_s: number; max_s: number; needs_buy: string | null }>;
  default_formats?: string[];
  scoring?: Record<string, number>;
  targets?: { metric: string; max_s: number; value: number; source: string; since: string }[];
  editable?: {
    limits: { values: Record<string, number>; default: Record<string, number>; changed_at: string | null };
    lanes: { values: string[]; default: string[]; known: string[]; changed_at: string | null };
    routes: { values: Record<string, string>; default: Record<string, string>; changed_at: string | null };
    formats: { default: string[]; file_default: string[]; ranges: Record<string, { min_s: number; max_s: number }>; changed_at: string | null };
    scoring: { values: Record<string, number>; default: Record<string, number>; changed_at: string | null };
    search_engines: { values: { gemini: boolean; chatgpt: boolean }; changed_at: string | null; gemini_key: boolean; chatgpt_key: boolean };
    changes: { at: string; group: string; from: string; to: string }[];
  };
};

// GET /api/v1/schedules (docs/api-v1.md)
export type Every = { kind: "hours" | "daily" | "weekly" | "monthly" | string; hours?: number; hour?: number; day?: string; day_of_month?: number };
export type ScheduleJob = {
  id: string;
  group: string;
  title: string;
  what: string | null;
  calls: { role: string; model: string }[];
  uses_model: boolean;
  est_usd: number | null;
  est_note: string | null;
  enabled: boolean;
  every: Every;
  default: { enabled: boolean; every: Every } | null;
  choices: string[];
  last_run: string | null;
  last_result: string | null;
  next_due: string | null;
  changed_at: string | null;
};
export type Schedules = {
  app: string;
  timer: { installed: boolean; every_minutes: number | null; last_tick: string | null } | null;
  timezone: string | null;
  month: { spent_usd: number | null; cap_usd: number | null; scheduled_usd: number | null };
  jobs: ScheduleJob[];
  changes: { at: string; id: string; from: string; to: string; by: string | null }[];
};

export type MixPreview = {
  book_name: string;
  chapter_title: string;
  max_videos: number;
  videos: { n: number; opening: { id: string; text: string }; ending: { id: string; text: string }; when: string }[];
  schedule: {
    last: string;
    span_days: number;
    reason: string;
    pauses_after: number | null;
    fits_in_14_days: number;
    within_14_days: boolean;
    suggestion: { openings: number; endings: number; videos: number } | null;
  };
  card: { title: string; days: number; per_day: number; review: string[]; no_free_slot: string | null };
  cost: { worst_case_usd: number; what: string };
};

type MarketDna = {
  opening: string | null;
  opening_from: string | null;
  on_screen: string | null;
  visual: string | null;
  hook_type: string | null;
  template: string | null;
  format: string | null;
  beats: string[];
  proof: string | null;
  ask: string | null;
  ask_type: string | null;
  why: string | null;
  basis: string[];
};
export type MarketItem = {
  id: string;
  platform: string;
  kind: "organic" | "ad";
  url: string | null;
  account: string;
  title: string;
  thumb: string | null;
  query: string | null;
  views: number | null;
  likes: number | null;
  comments: number | null;
  posted_at: string | null;
  age_days: number | null;
  length_s: number | null;
  views_per_day: number | null;
  outlier: number | null;
  rank: number | null;
  of: number | null;
  top_pct: number | null;
  kept: boolean;
  verdict: "strong" | "study" | "ordinary";
  pattern_id: string | null;
  dna: MarketDna | null;
};
export type MarketSource = { id: string; label: string; state: "live" | "locked" | string; items: number; note: string | null };
type MarketAccount = {
  account: string;
  platform: string;
  url: string | null;
  subs: number | null;
  items: number;
  kept: number;
  median_outlier: number | null;
  top_share: number | null;
  median_views_per_day: number | null;
  thumbs: string[];
};
export type GraphNode = { id: string; kind: "source" | "rule" | "agent" | "store" | "person"; title: string; sub: string | null; state: "live" | "running" | "done" | "idle" | "locked" | "off"; stat: string | null; tool: string | null };
export type GraphLink = { from: string; to: string; label: string | null };
export type Market = {
  app: string;
  totals: { captured: number; kept: number; decoded: number; accounts: number; patterns: number; approved: number; median_age_days: number | null; gate_x: number; last_sweep: string | null };
  decoding: { done: number; of: number; running: boolean };
  run: { state: "idle" | "running" | "stopped"; started_at: string | null; spent_usd: number; max_usd: number };
  sources: MarketSource[];
  items: MarketItem[];
  accounts: MarketAccount[];
  graph: { state: "idle" | "running" | "complete"; nodes: GraphNode[]; links: GraphLink[] };
  trace: { at: string; title: string; text: string }[];
};

type PatternExample = { id: string; title: string; account: string; thumb: string | null; url: string | null; outlier: number | null; opening: string | null };
type PatternOpening = { id: string; text: string; book: string | null };
export type Pattern = {
  id: string;
  hook_type: string | null;
  format: string | null;
  template: string;
  why: string | null;
  reels: number;
  accounts: number;
  median_outlier: number | null;
  score: number;
  ours: { posts: number; watch_ratio: number | null } | null;
  status: "new" | "approved" | "held" | "rejected";
  decided_at: string | null;
  examples: PatternExample[];
  openings: PatternOpening[];
  card_format?: string | null; // the format of ours a card from this pattern would be made in; null when none fits
  cards?: { id: string; title: string; status: string }[]; // cards already made from this pattern that are waiting, running or paused
};
export type Patterns = {
  app: string;
  counts: { new: number; approved: number; held: number; rejected: number };
  books: { code: string; slug: string; title: string }[];
  patterns: Pattern[];
  // What making one card from a pattern costs at most, in model calls. `blocked` is the plain reason no card can be made right now (old numbers,
  // a failing health check) or null; `stale` names the number sources that are too old; `refresh` is the state of the free re-read of those numbers.
  card?: {
    usd: number | null;
    what: string;
    blocked?: string | null;
    stale?: string[];
    refresh?: { state: "idle" | "running" | string; started_at: string | null; finished_at: string | null; errors: { source: string; reason: string }[] } | null;
  } | null;
  judge?: { model: string; state: "off" | "on"; exam: { at: string; model: string; pairs: number; consistent: number; correct: number; baseline_shorter: number; pass_at: number; passed: boolean } | null };
};

type StudioEngine = { id: string; label: string; what: string; price: string; usd_per_reel: number | null; ready: boolean; missing_keys: string[] };
export type Studio = {
  app: string;
  engines: StudioEngine[];
  archetypes: { id: string; label: string }[];
  channels: (string | { id: string; label: string })[];
  cards: { id: string; title: string; status: string; created_at: string }[];
  propose: { max_count: number };
};

// The Editing and Search tabs (docs/api-v1.md). Every field may be missing while the engine is built, so the
// screens read them through lib/editing.ts and lib/search.ts, which fill what is absent.
export type Graph = { state: "idle" | "running" | "complete"; nodes: GraphNode[]; links: GraphLink[] };
export type Trace = { at: string; title: string; text: string }[];
export type Step = { n: number; title: string; stat: string | null; state: "done" | "idle" | "running" | "locked" | "off" | string };
type EngineRun = { state: "idle" | "running" | "stopped" | string; started_at: string | null; spent_usd: number; max_usd: number; note: string | null };

export type EditingItem = {
  id: string;
  asset_id: string | null;
  channel: string;
  book: string | null;
  book_title: string | null;
  format: string | null;
  length_s: number | null;
  hook: string | null;
  hook_type: string | null;
  series: string | null;
  posted_at: string | null;
  age_days: number | null;
  views: number | null;
  hold: number | null;
  likes: number | null;
  shares: number | null;
  saves: number | null;
  above_line: boolean;
  url: string | null;
  thumb: string | null;
  pattern_id: string | null;
  parts: { opening: string | null; story: string | null; ending: string | null } | null;
  comments: number | null;
};
type EditingCell = {
  hook_type: string;
  format: string;
  ours: { posts: number; median_hold: number | null; best_hold: number | null };
  market: { reels: number; accounts: number; median_outlier: number | null; pattern_ids: string[] };
  gap: boolean;
  why: string | null;
};
type EditingCheck = { name: string; value: string | null; ok: boolean; note: string | null };
export type EditingRule = {
  id: string;
  n: number;
  text: string;
  applies_to: string;
  check: string | null;
  active: boolean;
  created_at: string | null;
  source: { asset_id: string | null; post_id: string | null; at_s: number | null; comment: string | null } | null;
};
export type Editing = {
  app: string;
  totals: { posts: number; measured: number; above_line: number; median_hold: number | null; rules: number; gaps: number; last_pull: string | null };
  pass_line: { value: number | null; kill: number | null; kind: string | null; channel: string | null };
  steps: Step[];
  items: EditingItem[];
  matrix: { rows: string[]; cols: string[]; cells: EditingCell[]; note: string | null };
  making: { done: number; of: number; tools: { step: string; tool: string }[]; items: { asset_id: string; title: string; book: string | null; format: string | null; status: string; step: string | null; thumb: string | null }[] };
  inspector: { asset_id: string; title: string; verdict: "ship" | "held" | string; checked_at: string | null; checks: EditingCheck[] }[];
  rules: EditingRule[];
  posting: {
    slots: { channel: string; when: string; title: string | null; status: string; route: string | null }[];
    limits: { per_platform_per_day: number | null; min_hours_between: number | null; same_book_gap_days: number | null };
    reads: { label: string; due: number; done: number }[];
  };
  graph: Graph;
  trace: Trace;
  run: EngineRun;
};

export type SearchEngineRead = {
  engine: string;
  asked: number;
  named: number;
  best_position: number | null;
  competitors: string[];
  cited: { domain: string; url: string | null; title: string | null; read?: { words: number; answer_first: boolean; statistics: number; quotes: number; sources: number; updated: string | null } | null }[];
  answer: string | null;
  at: string | null;
};
export type SearchQuestion = {
  id: string;
  text: string;
  query: string;
  group: string;
  demand: number | null;
  google_position: number | null;
  visibility: number;
  verdict: "named" | "sometimes" | "cited only" | "absent" | string;
  our_page: { url: string | null; title: string | null } | null;
  engines: SearchEngineRead[];
  top_domains: string[];
  card_id: string | null;
};
type SearchSource = { id: string; label: string; state: "live" | "locked" | string; note: string | null };
type SearchCell = { group: string; surface: string; questions: number; ours: number; theirs: { domain: string; share: number }[]; gap: boolean };
type SearchDomain = { domain: string; kind: "ours" | "competitor" | "store" | "publisher" | "forum" | "other" | string; answers: number; share: number; questions: number; examples: string[] };
export type SearchMention = { domain: string; kind: string; answers: number; examples: string[]; move: string };
type SearchPage = {
  url: string;
  title: string | null;
  words: number | null;
  answer_first: boolean;
  statistics: number | null;
  quotes: number | null;
  sources: number | null;
  schema: string[];
  updated: string | null;
  clicks: number | null;
  issues: string[];
};
export type Search = {
  app: string;
  totals: { questions: number; answers: number; named_share: number | null; pages: number; cited_domains: number; cards_waiting: number; last_run: string | null };
  steps: Step[];
  run: EngineRun;
  sources: SearchSource[];
  questions: SearchQuestion[];
  matrix: { rows: string[]; cols: { id: string; label: string; state: "live" | "locked" | string }[]; cells: SearchCell[] };
  domains: SearchDomain[];
  mentions: SearchMention[];
  pages: SearchPage[];
  visits: { days: number | null; search: number | null; ai: number | null; social: number | null; direct: number | null };
  latest: unknown[];
  graph: Graph;
  trace: Trace;
};

type Posting = { can_post: boolean; why: string };
export type Trust = "linked" | "reported_aggregate" | "estimated" | "unknown";
export type Reading = { value: number | null; source: string | null; day: string | null; trust: Trust; words: string };
export type FunnelStage = { key: string; label: string; trust: Trust; count: number | null; for_decision: boolean; disputed: boolean; freshness: string; words: string };
export type WeakestStep = { from: string; to: string; label: string; gain: number; words: string };
export type ProjectGate = {
  result: "running" | "pass" | "miss" | "extended" | "overridden" | string;
  words: string; started_at: string | null; override_reason: string | null;
  posts: { have: number; need: number };
  store_visits: { have: number | null; need: number; trust: Trust };
  installs: { have: number | null; need: number; trust: Trust; suppressed: boolean };
};
export type Alarm = { key: string; severity: "critical" | "warn" | "info"; title: string; text: string; action: { label: string; href?: string; op?: string } };
export type HeldCard = { id: string; title: string; lane: string; template: string | null; score: number; pass_mark: number; reasons: string[]; at: string };
export type Today = {
  your_turn?: YourTurn;
  alarms?: Alarm[]; held?: HeldCard[]; posting?: Posting; restart?: { label: string; title: string };
  app: string;
  goals: { payers: number | null; monthly_revenue: number | null; observations?: Record<string, { day: string | null; d7: number | null; fresh: boolean; source: string }>; marks: { label: string; done: boolean }[] };
  funnel: { steps: { key: string; label: string; count: number; drop: boolean }[]; drop: string; fix: string; stages?: FunnelStage[]; weakest?: WeakestStep | null };
  gate?: ProjectGate;
  payers?: { payers: Reading; first_payments: Reading; churn: Reading; mrr: Reading };
  installs: { name: string; count: number; share: number }[];
  alerts: { id: string; key?: string; text: string; ask: string }[];
};

type AdsStage = { id: string; title: string; locked: boolean; rule: string; count: number; items: { id: string; line: string; hold: number | null; views: number | null; book: string | null; format: string | null }[] };
export type Ads = { app: string; pass: number | null; winner_floor: number; gate: { open: boolean; have: number | null; need: number | null } | null; stages: AdsStage[] };

type OutreachView = {
  held?: { id: string; mission_id: string; subject: string; body: string; name: string; email: string }[];
  sending?: { id: string; mission_id?: string; name: string; email?: string; subject?: string }[]; // notes the engine could not confirm as sent
  replied?: number; outcomes?: Record<string, number>;
  app: string;
  kind: string;
  ready: boolean;
  brief: { offer: string; who: string; ask: string } | null;
  playbook: { hour: number; max_people: number; stop_on: string[]; steps: { day: number; channel: string; intent: string }[] } | null;
  ideas: { id: string; mission_id?: string | null; market: string; who: string; ask: string; why: string; source_url: string; evidence: string; status: string }[];
  calls: { id: string; name: string; email: string; why: string; body: string; status: string; outcome: string | null }[];
};
export type Endpoint = "ai-usage" | "status" | "flow" | "queue" | "ideas" | "product" | "parts" | "board" | "settings" | "market" | "patterns" | "studio" | "editing" | "search" | "schedules" | "today" | "ads" | "templates" | "connections" | "outreach" | "stores" | "stores/suggestions" | "market/lanes" | "whiteboard";
export type UsageAmount = { receipts: number; usd: number };
type TaskSpend = UsageAmount & { scope: "workspace" | "other" | "unassigned"; provider: string; mission_id: string | null;
  title: string; models: (UsageAmount & { model: string | null })[] };
export type RunReliability = {
  groups: { title: string; model: string; role: string; effort: string; kind: "cli" | "call" | "ask";
    runs: number; completed: number; outcomes: Record<string, number>; samples: number;
    percentiles: [number, number, number] | null; usd: number; cost_per_completion: number | null }[];
  review: { batches: number; reordered: number; cards: number; held: number };
};
export type AiUsage = { month: string; app: string; totals: Record<string, UsageAmount>; tasks: TaskSpend[]; reliability?: RunReliability;
  queue: { mission_id: string; title: string; status: string; calls: { role: string; model: string; note: string | null }[] }[];
  default_models: Record<string,string>; chatgpt_search: boolean | null };
export type Data = { "ai-usage": AiUsage; status: Status; flow: Flow; queue: Queue; ideas: Ideas; product: Product; parts: Parts; board: Board; settings: Settings; market: Market; patterns: Patterns; studio: Studio; editing: Editing; search: Search; schedules: Schedules; today: Today; ads: Ads; templates: Template[]; connections: Connection[]; outreach: OutreachView; stores: unknown; "stores/suggestions": unknown; "market/lanes": unknown; whiteboard: Whiteboard };

// GET /learn/{mission_id}: what this kind of card knows. Every part may be empty; rotation and judge are null off the reels lane.
export type Learn = {
  mission_id: string;
  lane: string;
  template: string | null;
  rules: { text: string; source: string; at: string | null; kind: "rule" | "fact" | "owner" | string }[];
  results: { mission_id: string; title: string; verdict: string | null; summary: string | null; at: string | null; spent_usd: number }[];
  models: { model: string; role: string | null; calls: number; spent_usd: number; last_at: string | null }[];
  rotation: null | {
    books: { book: string; last_post_at: string | null; days_since: number | null; rests_until: string | null }[];
    openings: { type: string; uses_14d: number }[];
    endings: { text: string; uses_14d: number }[];
  };
  judge: null | { state: string; correct_pct: number | null; needed_pct: number | null; steady_pct: number | null; pairs: number | null; note: string | null };
  cadence: string[];
};

export type PromptUse = { id: number; name: string; model: string; source: string; version: number | null; role: string; at: string; cost_usd: number; mission_id: string | null; trace_id: string | null };

// ---- Reel templates (cc/units.py, cc/flows.py, cc/recipes.py, cc/pipelines.py): units, flows built from them, tries, one card's steps in and out ----
export type ModelChoice = { provider: string; model: string; source?: string | null };
export type UnitStepInfo = {
  unit?: string | null; model?: ModelChoice | null; capability?: string | null; for_each?: string | null; candidates?: number; judge?: ModelChoice | null;
  makes?: string; part?: string | null; from_block?: BlockRef | null;
};
// The block a step came from: which one, the version it is pinned to, and the settings the step changed for this template.
export type BlockRef = { id: string; version: number; name: string; changed: string[] };
export type ReelFlowStep = UnitStepInfo & {
  order: number; type: string; label: string; what: string | null; code?: string | null; when: string | null; connections?: string[]; stops_for_you?: string | null;
  reads: string[]; writes: string[]; provider: string | null; prompt: string | null; block: boolean; publishes: boolean; settings?: Record<string, unknown>;
};
export type FamilyMember = {
  key: string; template: string; name: string | null; recipe: string; makes: string; media: string[]; providers: { work: string; by: string }[];
  uses: string[]; own: boolean; version: number | null; note: string | null; flow: ReelFlowStep[]; ready: boolean;
};
export type Family = { id: string; title: string; what: string; fields: Record<string, string>; books: string[]; members: FamilyMember[] };
export type SettingSchema = {
  type?: string; enum?: (string | number)[]; minimum?: number; maximum?: number; minLength?: number; maxLength?: number; pattern?: string;
  description?: string; default?: unknown; title?: string;
};
export type ProviderChoice = { provider: string; models: string[]; source: string | null };
export type UnitInfo = {
  name: string; type: string; label: string; default_label: string; note: string | null; what: string; reads: string[]; uses: string[]; makes: string;
  per: "item" | "reel"; capability: string | null; choices: ProviderChoice[]; prompt: string | null; judge: string | null;
  params: Record<string, SettingSchema>; defaults: Record<string, unknown>; group?: string;
};
export type ModelPick = { provider?: string; model?: string };
// A step of a flow being built: a unit, a part ("part:<id>") or a block ("block:<id>", pinned to `version`). A block step's own params, model,
// candidates and judge change the block's for this template only.
export type FlowStepIn = {
  unit: string; version?: number | null; name?: string | null; params?: Record<string, unknown>; model?: ModelPick | null; for_each?: string | null;
  candidates?: number; judge?: ModelPick | null;
};
// A block: one unit's saved settings, versioned. Every save is a new version; templates and parts pin the version they were saved with.
export type BlockIn = { unit: string; name: string; note?: string; tags?: string[]; params?: Record<string, unknown>; model?: ModelPick | null; candidates?: number; judge?: ModelPick | null };
export type BlockVersion = {
  version: number; name: string; note: string; tags: string[]; params: Record<string, unknown>; model: ModelPick | null; candidates: number; judge: ModelPick | null; created_at: string;
};
export type BlockUse = { id: string; name: string; kind: "reel" | "part"; version: number; step: number; on: number | null; behind: boolean };
export type BlockInfo = BlockVersion & {
  id: string; unit: string; group: string; archived: boolean; ok: boolean; problem?: string; effective: Record<string, unknown>; used_by: BlockUse[];
  history: BlockVersion[];
};
export type FlowIn = { name: string; note?: string; kind?: "reel" | "part"; book?: boolean; steps: FlowStepIn[] };
export type Recipe = {
  id: string; version: number; family: string; kind: "reel" | "part"; name: string; note: string; book: boolean; steps: FlowStepIn[]; archived: boolean; created_at: string;
};
export type PartInfo = Recipe & { inputs?: string[]; makes?: string; ok: boolean; problem?: string };
export type UnitCatalog = {
  app: string; units: UnitInfo[]; types: Record<string, string>; lists: Record<string, string>; capabilities: Record<string, string>;
  models: Record<string, ProviderChoice[]>; presets: Record<string, { name: string; note: string; book: boolean; steps: string[]; kind: "reel" | "part" }>;
  parts: PartInfo[]; checks: string[]; recipes: Recipe[]; blocks?: BlockInfo[]; groups?: string[];
};
export type PaidCall = { step: string; capability: string; provider: string; model: string; source: string | null; calls: number; each_usd: number };
export type FlowCheck = { ok: boolean; problem?: string; calls?: PaidCall[]; quote_one?: Record<string, { calls: number; usd: number; what: string[] }> };
export type Would = { capability: string; provider: string; model: string; request: Record<string, unknown>; worst_usd: number };
export type TraceEntry = { step: string; unit: string; item: number | null; ms?: number; out?: unknown; usd?: number; error?: string; would?: Would; stand_in?: boolean };
export type TryFile = { path: string; bytes: number };
export type UnitTryResult = {
  id: string; unit: string; label: string; mode: string; worst_usd: number; inputs: unknown; output?: unknown; would?: Would; error?: string;
  trace: TraceEntry[]; spent: { provider: string; usd: number; what: string }[]; files: TryFile[];
};
export type Rehearsal = {
  id: string; kind: string; brief: Record<string, unknown>; error?: string; art: Record<string, unknown>; trace: TraceEntry[]; files: TryFile[];
  video: string | null; checked: { passed: boolean; reasons: string[] } | null;
};
// A whole template tested step by step (cc/flows.py): a row for the brief, each step and the booking, as each starts, runs and ends.
export type TestMedia = { path: string; item: number | null; text?: string };
export type TestRowState = "waiting" | "running" | "done" | "error" | "stopped" | "skipped";
export type TestRow = {
  key: string; n?: number; label: string; unit?: string; makes?: string; for_each?: string | null; caps?: string[]; live?: string[];
  runs: "mock" | "code" | "live" | "stand-in" | "part live"; dir?: string; state: TestRowState; started_at?: string;
  items?: { done: number; of: number }; out?: unknown; media?: TestMedia[]; error?: string; ms?: number; usd?: number;
};
export type FlowTest = {
  id: string; app: string; name: string; kind: string; book: boolean; mode: "rehearse" | "live"; live: string[]; accept_usd: number; worst_usd: number;
  state: "running" | "done" | "stopped"; started_at: string; finished_at: string | null; brief: Record<string, unknown>; rows: TestRow[];
  spent_usd: number; error: string | null; video: string | null; checked: { passed: boolean; reasons: string[] } | null; trace: TraceEntry[];
};
export type ReelBrief = {
  book: string; chapter: number | null; hook: string | null; angle: string; format: string | null; theme: string | null; channels: string[]; per_day: number; days: number;
};
export type StepPromptUse = { use_id: number; name: string; version: number | null; source: string; model: string | null; cost_usd: number };
export type StepRun = {
  job_id: string; day: string | null; status: string; attempts: number; input: unknown; output: unknown; error: string | null;
  spend: Record<string, number>; prompts: StepPromptUse[]; at: string | null;
};
export type IoStep = UnitStepInfo & {
  seq: number; type: string; label: string; what: string | null; block: boolean; settings: Record<string, unknown>; reads: string[]; writes: string[];
  provider: string | null; prompt: string | null; planned_input: unknown; publishes: boolean; runs: StepRun[];
};
export type IoAsset = {
  id: string; status: string; video: boolean; day: string; hook: string | null; format: string | null; book: string | null; chapter: number | null;
  on_screen: string[]; scenes: { on_screen: string; narration: string; image_prompt: string }[]; captions: Record<string, string>; pictures: number;
  visuals: { n: number; kind: string | null; at: number | null }[]; voice: boolean; spoken: string | null; reasons: string[]; length_s: number | null; poster: boolean;
};
export type MissionIO = {
  mission_id: string; status: string; template: string | null; key: string | null; template_name: string | null; family: string | null;
  brief: ReelBrief | null; dropped: string[]; fields: Record<string, string>; books: string[];
  switch_to: { key: string; recipe: string; name: string | null; makes: string }[]; can_change: boolean; steps: IoStep[]; assets: IoAsset[]; spent_usd: number;
};
export type PromptPreview = { name: string; source: string; version: number | null; body: string; [k: string]: unknown };
