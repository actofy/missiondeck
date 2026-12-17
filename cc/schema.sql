CREATE TABLE IF NOT EXISTS metric_daily(app TEXT, day TEXT, source TEXT, metric TEXT, dim TEXT DEFAULT '', value REAL, fetched_at TEXT, PRIMARY KEY(app,day,source,metric,dim));
CREATE TABLE IF NOT EXISTS fact(id INTEGER PRIMARY KEY, app TEXT, subject TEXT, predicate TEXT, value TEXT, valid_from TEXT, valid_to TEXT, recorded_at TEXT, source TEXT);
CREATE TABLE IF NOT EXISTS mission(id TEXT PRIMARY KEY, app TEXT, user_id TEXT NOT NULL DEFAULT 'me', lane TEXT, theme TEXT, title TEXT, status TEXT, card TEXT, card_sig TEXT, critic TEXT, approved_sig TEXT, approved_at TEXT, decline_reason TEXT, parent_id TEXT, cooldown_until TEXT, verdict TEXT, lesson TEXT, result TEXT, pause_reason TEXT, trace_id TEXT, created_at TEXT, updated_at TEXT, template TEXT, template_inferred INTEGER DEFAULT 0, pinned_at TEXT);
CREATE TABLE IF NOT EXISTS app_account(app_id TEXT PRIMARY KEY, user_id TEXT NOT NULL, kind TEXT NOT NULL, name TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS outreach_idea(id TEXT PRIMARY KEY, user_id TEXT NOT NULL, app_id TEXT NOT NULL, market TEXT NOT NULL, who TEXT NOT NULL, ask TEXT NOT NULL, why TEXT NOT NULL, source_url TEXT NOT NULL, evidence TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'new', mission_id TEXT, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS outreach_person(id TEXT PRIMARY KEY, user_id TEXT NOT NULL, app_id TEXT NOT NULL, mission_id TEXT, idea_id TEXT, name TEXT NOT NULL, email TEXT, why TEXT NOT NULL, source_url TEXT, status TEXT NOT NULL, thread_id TEXT, sent_ids TEXT, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS outreach_touch(id TEXT PRIMARY KEY, user_id TEXT NOT NULL, app_id TEXT NOT NULL, mission_id TEXT, person_id TEXT NOT NULL, day INTEGER NOT NULL, channel TEXT NOT NULL, intent TEXT NOT NULL, subject TEXT, body TEXT NOT NULL, status TEXT NOT NULL, run_after TEXT, job_id TEXT, outcome TEXT, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS outreach_event(id INTEGER PRIMARY KEY, user_id TEXT NOT NULL, app_id TEXT NOT NULL, at TEXT NOT NULL, title TEXT NOT NULL, text TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS ix_outreach_idea_app ON outreach_idea(app_id, status);
CREATE INDEX IF NOT EXISTS ix_outreach_person_mission ON outreach_person(mission_id);
CREATE INDEX IF NOT EXISTS ix_outreach_touch_mission ON outreach_touch(mission_id, day);
CREATE TABLE IF NOT EXISTS mission_lock(lock_key TEXT PRIMARY KEY, mission_id TEXT, until TEXT);
CREATE TABLE IF NOT EXISTS job(id TEXT PRIMARY KEY, mission_id TEXT, app TEXT, type TEXT, seq INTEGER DEFAULT 0, input TEXT, status TEXT, run_after TEXT, attempts INTEGER DEFAULT 0, idem_key TEXT UNIQUE, locked_at TEXT, heartbeat_at TEXT, worker TEXT, output TEXT, error TEXT, cost_usd REAL DEFAULT 0, dry_run INTEGER DEFAULT 0, created_at TEXT, updated_at TEXT);
CREATE TABLE IF NOT EXISTS asset(id TEXT PRIMARY KEY, app TEXT, kind TEXT, theme TEXT, mission_id TEXT, title TEXT, path TEXT, tags TEXT, status TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS post(id TEXT PRIMARY KEY, app TEXT, asset_id TEXT, channel TEXT, platform_post_id TEXT, url TEXT, scheduled_at TEXT, posted_at TEXT, status TEXT, link_code TEXT);
CREATE TABLE IF NOT EXISTS spend(id INTEGER PRIMARY KEY, at TEXT, provider TEXT, app TEXT, mission_id TEXT, job_id TEXT, label TEXT, usd REAL, detail TEXT);
CREATE TABLE IF NOT EXISTS setting(key TEXT PRIMARY KEY, value TEXT);
CREATE INDEX IF NOT EXISTS ix_metric_app_day ON metric_daily(app, metric, day);
-- Per-post coverage is shared by the queue, ads and product health views.
CREATE INDEX IF NOT EXISTS ix_metric_app_dim_source ON metric_daily(app, dim, source);
CREATE INDEX IF NOT EXISTS ix_fact_lookup ON fact(app, subject, predicate, valid_from);
CREATE INDEX IF NOT EXISTS ix_mission_status ON mission(status, updated_at);
-- Human-readable annotations for an exact approved revision. Never used to authorize or run work.
CREATE TABLE IF NOT EXISTS mission_display(
 mission_id TEXT PRIMARY KEY REFERENCES mission(id) ON DELETE CASCADE,
 app TEXT NOT NULL, card_sig TEXT NOT NULL, intake TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_job_due ON job(status, run_after, seq);
CREATE INDEX IF NOT EXISTS ix_job_mission ON job(mission_id);
CREATE TABLE IF NOT EXISTS run_event(id INTEGER PRIMARY KEY AUTOINCREMENT, mission_id TEXT, job_id TEXT, at TEXT, kind TEXT, step TEXT, text TEXT, cost_usd REAL DEFAULT 0, data TEXT);
CREATE INDEX IF NOT EXISTS ix_run_event_mission ON run_event(mission_id, id);
CREATE TABLE IF NOT EXISTS template_setting(template TEXT, version INTEGER, settings TEXT, note TEXT, changes TEXT, created_at TEXT, PRIMARY KEY(template, version));
CREATE INDEX IF NOT EXISTS ix_asset_mission ON asset(mission_id);
CREATE INDEX IF NOT EXISTS ix_post_asset ON post(asset_id, channel);
CREATE INDEX IF NOT EXISTS ix_spend_provider ON spend(provider, at);
-- One row per post: its asset's details (imported flat keys or the app's own tags.* / spec.* shape) and its latest per-post numbers.
DROP VIEW IF EXISTS post_result;
CREATE VIEW post_result AS
WITH last AS (
  SELECT dim, CASE metric WHEN 'saved' THEN 'saves' ELSE metric END AS m, value,
         ROW_NUMBER() OVER (PARTITION BY dim, CASE metric WHEN 'saved' THEN 'saves' ELSE metric END ORDER BY day DESC) AS rn
  FROM metric_daily WHERE source IN ('postiz','meta','youtube') AND dim LIKE 'post:%'),
res AS (
  SELECT dim, MAX(CASE WHEN m='views' THEN value END) AS views, MAX(CASE WHEN m='avg_watch_time_ms' THEN value END) AS avg_watch_time_ms,
         MAX(CASE WHEN m='likes' THEN value END) AS likes, MAX(CASE WHEN m='comments' THEN value END) AS comments,
         MAX(CASE WHEN m='shares' THEN value END) AS shares, MAX(CASE WHEN m='saves' THEN value END) AS saves
  FROM last WHERE rn=1 GROUP BY dim),
f AS (
  SELECT p.id AS post_id, p.app, p.channel, p.asset_id, a.mission_id, p.posted_at, p.scheduled_at,
         NULLIF(substr(COALESCE(json_extract(a.tags,'$.book'), json_extract(a.tags,'$.spec.book')),1,3),'') AS book,
         COALESCE(json_extract(a.tags,'$.format'), json_extract(a.tags,'$.spec.format')) AS format,
         COALESCE(json_extract(a.tags,'$.length_s'), json_extract(a.tags,'$.tags.length_s')) AS length_s,
         COALESCE(json_extract(a.tags,'$.hook'), json_extract(a.tags,'$.spec.hook_text')) AS hook,
         COALESCE(json_extract(a.tags,'$.hook_type'), json_extract(a.tags,'$.tags.hook_type')) AS hook_type,
         json_extract(a.tags,'$.series') AS series,
         CASE WHEN COALESCE(json_extract(a.tags,'$.control'), json_extract(a.tags,'$.tags.control'), 0) THEN 1 ELSE 0 END AS control,
         res.views, res.avg_watch_time_ms, res.likes, res.comments, res.shares, res.saves
  FROM post p LEFT JOIN asset a ON a.id=p.asset_id LEFT JOIN res ON res.dim='post:'||p.id)
SELECT *, CASE WHEN avg_watch_time_ms IS NOT NULL AND length_s > 0 THEN avg_watch_time_ms / 1000.0 / length_s END AS watch_ratio FROM f;
-- One row per stored part (opening, story or ending) and channel: the posted reels that used it (an asset's tags.parts lists part ids) and their numbers.
DROP VIEW IF EXISTS part_result;
CREATE VIEW part_result AS
WITH link AS (
  SELECT pt.id AS part_id, pt.app, r.channel, r.post_id, r.views, r.watch_ratio, r.shares, r.saves, COALESCE(r.posted_at, r.scheduled_at) AS at
  FROM asset ra, json_each(CASE WHEN json_valid(ra.tags) THEN ra.tags ELSE '{}' END, '$.parts') j
  JOIN asset pt ON pt.id = j.value AND pt.kind = 'part'
  JOIN post p ON p.asset_id = ra.id AND p.status = 'posted'
  JOIN post_result r ON r.post_id = p.id),
ranked AS (
  SELECT part_id, channel, views, ROW_NUMBER() OVER (PARTITION BY part_id, channel ORDER BY views) AS rn, COUNT(*) OVER (PARTITION BY part_id, channel) AS cnt
  FROM link WHERE views IS NOT NULL),
med AS (
  SELECT part_id, channel, AVG(views) AS median_views FROM ranked WHERE rn IN ((cnt + 1) / 2, (cnt + 2) / 2) GROUP BY part_id, channel)
SELECT l.part_id, l.app, l.channel, COUNT(*) AS posts, COUNT(l.views) AS posts_with_views, med.median_views, AVG(l.watch_ratio) AS mean_watch_ratio,
       SUM(CASE WHEN l.views IS NOT NULL THEN COALESCE(l.shares, 0) + COALESCE(l.saves, 0) END) * 1.0 / NULLIF(SUM(l.views), 0) AS shares_saves_per_view,
       MAX(l.at) AS last_used
FROM link l LEFT JOIN med ON med.part_id = l.part_id AND med.channel = l.channel
GROUP BY l.part_id, l.channel;
-- Reel engine v2 (cc/market.py): every short video the sweep captured, the patterns decoded from the kept ones, and the live trace of a run.
CREATE TABLE IF NOT EXISTS market_item(id TEXT PRIMARY KEY, app TEXT, platform TEXT, kind TEXT, url TEXT, video_id TEXT, account_id TEXT, account TEXT, account_url TEXT, account_subs INTEGER, account_usual_views REAL, title TEXT, caption TEXT, thumb TEXT, query TEXT, views INTEGER, likes INTEGER, comments INTEGER, posted_at TEXT, length_s REAL, outlier REAL, rank INTEGER, of_n INTEGER, kept INTEGER DEFAULT 0, dna TEXT, pattern_id TEXT, first_seen TEXT, fetched_at TEXT, decoded_at TEXT, transcript TEXT, days_live INTEGER);
CREATE TABLE IF NOT EXISTS market_pattern(id TEXT PRIMARY KEY, app TEXT, hook_type TEXT, format TEXT, template TEXT, why TEXT, status TEXT DEFAULT 'new', decided_at TEXT, created_at TEXT, updated_at TEXT);
CREATE TABLE IF NOT EXISTS market_event(id INTEGER PRIMARY KEY, app TEXT, at TEXT, title TEXT, text TEXT);
CREATE INDEX IF NOT EXISTS ix_market_item_app ON market_item(app, kept, views);
CREATE INDEX IF NOT EXISTS ix_market_item_pattern ON market_item(app, pattern_id);
CREATE INDEX IF NOT EXISTS ix_market_item_account ON market_item(app, account_id);
CREATE INDEX IF NOT EXISTS ix_market_pattern_app ON market_pattern(app, status);
CREATE INDEX IF NOT EXISTS ix_market_event_app ON market_event(app, id);
-- Market lanes (cc/market_lanes.py): each lane's live runs and the cards they leave. Cards are only ever added: a find points at a market_item
-- (never copies its YouTube fields, so the 30-day blanking still holds) and is added once per lane; an idea is one of Suggest's picks.
CREATE TABLE IF NOT EXISTS market_lane_run(id TEXT PRIMARY KEY, app TEXT NOT NULL, lane TEXT NOT NULL, kind TEXT NOT NULL, state TEXT NOT NULL, started_at TEXT NOT NULL, finished_at TEXT, found INTEGER DEFAULT 0, added INTEGER DEFAULT 0, spent_usd REAL DEFAULT 0, mission_id TEXT, note TEXT);
CREATE TABLE IF NOT EXISTS market_lane_card(id TEXT PRIMARY KEY, app TEXT NOT NULL, lane TEXT NOT NULL, run_id TEXT NOT NULL, kind TEXT NOT NULL, source_kind TEXT NOT NULL, ref TEXT NOT NULL, best INTEGER DEFAULT 0, title TEXT, data TEXT, created_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS ix_market_lane_run_app ON market_lane_run(app, lane, started_at);
CREATE INDEX IF NOT EXISTS ix_market_lane_card_app ON market_lane_card(app, lane, created_at);
CREATE UNIQUE INDEX IF NOT EXISTS ux_market_lane_find ON market_lane_card(app, lane, ref) WHERE kind='find';
-- The owner's rulebook (cc/editing.py): one general, checkable sentence per rule, made from a comment on a reel; active rules go into the writer's brief and the picture check.
CREATE TABLE IF NOT EXISTS rule(id TEXT PRIMARY KEY, app TEXT, n INTEGER, text TEXT, applies_to TEXT, check_kind TEXT, active INTEGER DEFAULT 1, source TEXT, created_at TEXT, updated_at TEXT);
CREATE INDEX IF NOT EXISTS ix_rule_app ON rule(app, active);

-- SEO, AEO and GEO (cc/search.py): our own pages as read, what AI engines answered to a fixed list of questions, and the live trace of a run.
CREATE TABLE IF NOT EXISTS search_page(app TEXT, url TEXT, title TEXT, h1 TEXT, description TEXT, words INTEGER, answer_first INTEGER, statistics INTEGER, quotes INTEGER, sources INTEGER, schema TEXT, updated TEXT, issues TEXT, fetched_at TEXT, clicks INTEGER, PRIMARY KEY(app, url));
CREATE TABLE IF NOT EXISTS search_cited(app TEXT, url TEXT, domain TEXT, title TEXT, h1 TEXT, description TEXT, words INTEGER, answer_first INTEGER, statistics INTEGER, quotes INTEGER, sources INTEGER, schema TEXT, updated TEXT, issues TEXT, fetched_at TEXT, PRIMARY KEY(app, url));
CREATE TABLE IF NOT EXISTS search_answer(id INTEGER PRIMARY KEY, app TEXT, run_id TEXT, engine TEXT, question_id TEXT, repeat INTEGER, at TEXT, named INTEGER, cited_us INTEGER, position INTEGER, names TEXT, cited TEXT, answer TEXT, usd REAL);
CREATE TABLE IF NOT EXISTS search_event(id INTEGER PRIMARY KEY, app TEXT, at TEXT, title TEXT, text TEXT);
CREATE INDEX IF NOT EXISTS ix_search_answer_run ON search_answer(app, run_id, question_id);
CREATE INDEX IF NOT EXISTS ix_search_event_app ON search_event(app, id);

-- The system instructions of completed named model calls. User inputs and outputs stay out of this index.
CREATE TABLE IF NOT EXISTS prompt_snapshot(digest TEXT PRIMARY KEY, body TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS prompt_use(id INTEGER PRIMARY KEY, app TEXT NOT NULL, mission_id TEXT, job_id TEXT,
 at TEXT NOT NULL, name TEXT NOT NULL, source TEXT NOT NULL, version INTEGER, digest TEXT NOT NULL REFERENCES prompt_snapshot(digest),
 role TEXT NOT NULL, model TEXT NOT NULL, cost_usd REAL NOT NULL, trace_id TEXT);
CREATE INDEX IF NOT EXISTS prompt_use_app ON prompt_use(app,id);
CREATE INDEX IF NOT EXISTS prompt_use_mission ON prompt_use(app,mission_id,id);

-- One approved continuation per source decision, including when the original is an immutable historical answer.
CREATE TABLE IF NOT EXISTS decision_route(
 source_id TEXT PRIMARY KEY REFERENCES mission(id), task_id TEXT NOT NULL UNIQUE REFERENCES mission(id),
 source_card TEXT NOT NULL, source_sig TEXT NOT NULL, plan_sig TEXT NOT NULL, template TEXT NOT NULL, historical INTEGER NOT NULL
);

-- The stores, read (cc/stores.py): one row per thing read, with where it came from (api, public, agent) and when. `kind` source rows say what could not be read, in words.
CREATE TABLE IF NOT EXISTS store_snapshot(app TEXT NOT NULL, store TEXT NOT NULL, kind TEXT NOT NULL, key TEXT NOT NULL, value TEXT NOT NULL, source TEXT NOT NULL, fetched_at TEXT NOT NULL, status TEXT DEFAULT 'ok', note TEXT, PRIMARY KEY(app, store, kind, key));
CREATE INDEX IF NOT EXISTS ix_store_snapshot_app ON store_snapshot(app, store, kind);
-- What the owner did with a suggestion (cc/aso_brain.py): dismissed, or made into a card.
CREATE TABLE IF NOT EXISTS aso_suggestion(app TEXT NOT NULL, id TEXT NOT NULL, status TEXT NOT NULL, mission_id TEXT, at TEXT NOT NULL, PRIMARY KEY(app, id));

CREATE TABLE IF NOT EXISTS billing_followup(
 mission_id TEXT PRIMARY KEY REFERENCES mission(id), app TEXT NOT NULL, anchor_at TEXT NOT NULL,
 version TEXT, scope TEXT NOT NULL, state TEXT NOT NULL, due_at TEXT, attempts INTEGER NOT NULL DEFAULT 0,
 claim TEXT, checked_at TEXT, result TEXT NOT NULL DEFAULT '{}');
CREATE INDEX IF NOT EXISTS ix_billing_followup_due ON billing_followup(due_at) WHERE due_at IS NOT NULL;

-- A committed transition and its event are one SQLite write, including transitions made by provider adapters.
CREATE TABLE IF NOT EXISTS workflow_event(
 id INTEGER PRIMARY KEY, app TEXT NOT NULL, mission_id TEXT NOT NULL, job_id TEXT, step TEXT,
 entity TEXT NOT NULL, prior TEXT, state TEXT NOT NULL, at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS ix_workflow_task ON workflow_event(app,mission_id,id);
CREATE TRIGGER IF NOT EXISTS workflow_mission_created AFTER INSERT ON mission BEGIN
 INSERT INTO workflow_event(app,mission_id,entity,state,at) VALUES(NEW.app,NEW.id,'card',NEW.status,strftime('%Y-%m-%dT%H:%M:%SZ','now'));
END;
CREATE TRIGGER IF NOT EXISTS workflow_mission_changed AFTER UPDATE OF status ON mission WHEN OLD.status IS NOT NEW.status BEGIN
 INSERT INTO workflow_event(app,mission_id,entity,prior,state,at) VALUES(NEW.app,NEW.id,'card',OLD.status,NEW.status,strftime('%Y-%m-%dT%H:%M:%SZ','now'));
END;
CREATE TRIGGER IF NOT EXISTS workflow_job_created AFTER INSERT ON job WHEN NEW.mission_id IS NOT NULL AND NEW.dry_run=0 BEGIN
 INSERT INTO workflow_event(app,mission_id,job_id,step,entity,state,at)
 SELECT NEW.app,NEW.mission_id,NEW.id,NEW.type,'step',NEW.status,strftime('%Y-%m-%dT%H:%M:%SZ','now')
 WHERE EXISTS(SELECT 1 FROM mission WHERE id=NEW.mission_id AND app=NEW.app);
END;
CREATE TRIGGER IF NOT EXISTS workflow_job_changed AFTER UPDATE OF status ON job
 WHEN NEW.mission_id IS NOT NULL AND NEW.dry_run=0 AND OLD.status IS NOT NEW.status BEGIN
 INSERT INTO workflow_event(app,mission_id,job_id,step,entity,prior,state,at)
 SELECT NEW.app,NEW.mission_id,NEW.id,NEW.type,'step',OLD.status,NEW.status,strftime('%Y-%m-%dT%H:%M:%SZ','now')
 WHERE EXISTS(SELECT 1 FROM mission WHERE id=NEW.mission_id AND app=NEW.app);
END;
CREATE TABLE IF NOT EXISTS workflow_result(
 mission_id TEXT PRIMARY KEY REFERENCES mission(id), app TEXT NOT NULL, signature TEXT NOT NULL,
 job_id TEXT, body TEXT NOT NULL, verdict TEXT, judgement TEXT, at TEXT NOT NULL);

-- A downstream step stores references to the successful steps it received. Outputs remain in the producing job.
CREATE TABLE IF NOT EXISTS workflow_input(
 app TEXT NOT NULL, mission_id TEXT NOT NULL, consumer_id TEXT NOT NULL, producer_id TEXT NOT NULL,
 event_id INTEGER, digest TEXT NOT NULL, PRIMARY KEY(app,mission_id,consumer_id,producer_id));

-- A child can reuse only the authorization proven by its parent template's resolver.
CREATE TABLE IF NOT EXISTS workflow_child_approval(
 app TEXT NOT NULL, child_id TEXT PRIMARY KEY, parent_id TEXT NOT NULL, child_signature TEXT NOT NULL,
 parent_signature TEXT NOT NULL, source_job TEXT NOT NULL, event_id INTEGER, allow_first_draft INTEGER NOT NULL);

-- Flows the owner builds from units (cc/recipes.py): reel templates (family 'reels') and parts (family 'part'), reusable pieces a reel flow
-- uses as one step. Each save is a new version; a card carries the checked steps it runs in its own signed steps.
CREATE TABLE IF NOT EXISTS recipe(id TEXT NOT NULL, app TEXT NOT NULL, version INTEGER NOT NULL, family TEXT NOT NULL, name TEXT NOT NULL, note TEXT,
 spec TEXT NOT NULL, archived INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, PRIMARY KEY(app, id, version));
-- The workspace's own name for a unit (cc/units.py); no row means the unit's own name.
CREATE TABLE IF NOT EXISTS unit_label(app TEXT NOT NULL, unit TEXT NOT NULL, name TEXT NOT NULL, note TEXT, updated_at TEXT NOT NULL, PRIMARY KEY(app, unit));
-- the library's blocks (cc/blocks.py): one unit's saved settings, a new row per version; templates pin the version they use
CREATE TABLE IF NOT EXISTS block(id TEXT NOT NULL, app TEXT NOT NULL, version INTEGER NOT NULL, unit TEXT NOT NULL, name TEXT NOT NULL, note TEXT,
 tags TEXT NOT NULL DEFAULT '[]', settings TEXT NOT NULL, archived INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, PRIMARY KEY(app, id, version));
-- a workspace's settings (cc/workspaces.py), one document per part (main, market, lanes, reels, pages, search), a new row per save.
-- The newest version is live; config.apps()/app_yaml() read it before apps/*.yaml, which is only the seed.
CREATE TABLE IF NOT EXISTS workspace_doc(app TEXT NOT NULL, part TEXT NOT NULL, version INTEGER NOT NULL, body TEXT NOT NULL, note TEXT,
 saved_at TEXT NOT NULL, PRIMARY KEY(app, part, version));
