"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { act } from "@/lib/act-client";
import {
  REVIEW_LABEL, comparison, earlierVersions, featureFrames, firstThree, goStore, megabytes, preferredVersion, revealScroll, shortDay, shortWhen,
  type CppFamilyBody, type CppImage, type CppState, type CppVersion, type StoreLocation,
} from "@/lib/cpp";
import { CppGate, useCppLibrary } from "./CppGate";
import CppPreview from "./CppPreview";

const TABS = [["first-three", "First three"], ["screens", "Full sequence"], ["books", "Books & authors"], ["features", "Planned features"], ["review", "Review & notes"], ["history", "Version history"]] as const;

type Preview = { items: CppImage[]; index: number; title: string; motion?: boolean; transparent?: boolean };

export default function CppStudio({ app, loc }: { app: string; loc: StoreLocation }) {
  const { state, error, reload } = useCppLibrary(app);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  return (
    <div className="cpp">
      <CppGate app={app} state={state} error={error}>{(ready) => (
        <Studio ready={ready} loc={loc} app={app} busy={busy} note={note} setNote={setNote} setBusy={setBusy} reload={reload} open={setPreview} />
      )}</CppGate>
      {preview && <CppPreview items={preview.items} index={preview.index} title={preview.title} motion={preview.motion === true} transparent={preview.transparent === true} onClose={() => setPreview(null)} />}
    </div>
  );
}

function Studio({ ready, loc, app, busy, note, setNote, setBusy, reload, open }: {
  ready: CppState; loc: StoreLocation; app: string; busy: boolean; note: string | null;
  setNote: (value: string | null) => void; setBusy: (value: boolean) => void; reload: () => void; open: (preview: Preview) => void;
}) {
  const family = ready.families.find((item) => item.key === loc.family);
  const options = ready.versions.filter((version) => version.payload.families[loc.family]);
  const selected = options.find((version) => version.id === loc.version) || preferredVersion(options, ready.current_designs, loc.family) || options.at(-1);
  const refresh = async () => {
    setBusy(true);
    setNote(null);
    const result = await act("cpp_refresh", "-", { app });
    setBusy(false);
    if (!result.ok) { setNote(result.plain); return; }
    const rows = Array.isArray(result.data.results) ? result.data.results as { result?: string }[] : [];
    const added = rows.filter((row) => row.result === "imported").length;
    const errors = rows.filter((row) => row.result === "error").length;
    setNote(errors ? "Some files are still being prepared. Existing designs and notes are preserved." : added ? `${added} new version${added === 1 ? "" : "s"} imported. Earlier versions kept. Nothing was published.` : "Everything is up to date. No duplicate versions were added.");
    reload();
  };
  return (
    <>
      <div className="cpp-tools">
        <p className="cpp-notice"><strong>Concept designs.</strong> Native implementation is pending. These have not been published, and choosing a current design does not publish it.</p>
        <button type="button" className="qbtn" disabled={busy} onClick={() => void refresh()}>{busy ? "Checking manifests…" : "Refresh additions"}</button>
      </div>
      {note && <p className="cpp-note" role="status">{note}</p>}
      {!family || !selected ? (
        loc.tab === "history" ? <History ready={ready} /> : <Gallery ready={ready} loc={loc} />
      ) : (
        <Detail ready={ready} loc={loc} app={app} version={selected} options={options} busy={busy} setBusy={setBusy} setNote={setNote} reload={reload} open={open} />
      )}
    </>
  );
}

function Gallery({ ready, loc }: { ready: CppState; loc: StoreLocation }) {
  const [search, setSearch] = useState("");
  const [filter, setFilter] = useState("latest");
  const [review, setReview] = useState("all");
  const versions = [...new Set(ready.versions.map((version) => version.version))];
  const mapped = ready.versions.at(-1)?.payload.surfaces?.length ?? 0;
  const cards = ready.families.map((family) => ({ family, version: versionFor(ready, family.key, filter) })).filter(({ family, version }) => {
    if (!version) return false;
    const body = version.payload.families[family.key];
    const status = ready.reviews[`${version.id}/${family.key}`]?.status || "unreviewed";
    const text = [family.name, family.description, ...body.books.flatMap((book) => [book.title, book.author, book.category || ""]), ...(body.targets || []).map((target) => target.name)].join(" ").toLowerCase();
    return text.includes(search.toLowerCase()) && (review === "all" || status === review);
  });
  return (
    <>
      <header className="cpp-head">
        <div>
          <p className="cpp-kicker">Design library</p>
          <h2>A home for every idea.</h2>
          <p>Explore, compare and review Demo custom product page designs.</p>
        </div>
        <p className="cpp-count"><strong>{ready.families.length}</strong> families <span>/</span> <strong>{mapped}</strong> mapped destinations</p>
      </header>
      <div className="cpp-controls">
        <input className="cpp-search" type="search" value={search} aria-label="Search designs" placeholder="Search families, books or authors…" onChange={(event) => setSearch(event.target.value)} />
        <select aria-label="Filter version" value={filter} onChange={(event) => setFilter(event.target.value)}>
          <option value="latest">Current / latest</option>
          {versions.map((version) => <option key={version} value={version}>V{version}{version === 3 ? " · Main only" : ""}</option>)}
        </select>
        <select aria-label="Filter review status" value={review} onChange={(event) => setReview(event.target.value)}>
          <option value="all">All review states</option>
          {Object.entries(REVIEW_LABEL).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
        </select>
        <Device loc={loc} />
      </div>
      <div className="cpp-section"><h3>Design families</h3><span>{cards.length} {cards.length === 1 ? "family" : "families"}</span></div>
      <div className="cpp-grid">
        {cards.length === 0 && <p className="cpp-empty">No designs match these filters. Try a family, book title, author or another version.</p>}
        {cards.map(({ family, version }) => {
          if (!version) return null;
          const body = version.payload.families[family.key];
          const shots = (body.sequences[loc.device] || []).slice(0, 2);
          const status = ready.reviews[`${version.id}/${family.key}`]?.status || "unreviewed";
          const current = ready.current_designs[family.key]?.version_id === version.id;
          const latest = version.id === preferredVersion(ready.versions, {}, family.key)?.id;
          return (
            <article key={family.key} className="cpp-card">
              <button type="button" className="cpp-card-open" onClick={() => goStore({ view: "cpp", family: family.key, version: version.id, tab: "first-three", device: loc.device })}>
                <span className={`cpp-card-art ${loc.device}`}>
                  <span className={current ? "is-current" : ""}>{version.label} · {current ? "Current" : latest ? "Latest draft" : "Draft"}</span>
                  {shots.map((shot) => <Shot key={shot.id + (shot.position || 0)} image={shot} alt={`${family.name}, ${shot.label || "screen"}`} />)}
                </span>
                <span className="cpp-card-copy"><strong>{family.name}</strong><small>{family.description}</small><em>{status === "unreviewed" ? "Design ready" : REVIEW_LABEL[status]} · {(body.sequences[loc.device] || []).length} screens</em></span>
              </button>
            </article>
          );
        })}
      </div>
      <div className="cpp-section"><h3>Recently added</h3><button type="button" className="qbtn" onClick={() => goStore({ view: "cpp", family: "", version: "", tab: "history" })}>View change history</button></div>
      <History ready={ready} kinds={["import"]} limit={3} />
    </>
  );
}

function versionFor(ready: CppState, family: string, filter: string): CppVersion | undefined {
  if (filter === "latest") return preferredVersion(ready.versions, ready.current_designs, family);
  return ready.versions.filter((version) => version.version === Number(filter) && version.payload.families[family]).at(-1);
}

function Detail({ ready, loc, app, version, options, busy, setBusy, setNote, reload, open }: {
  ready: CppState; loc: StoreLocation; app: string; version: CppVersion; options: CppVersion[]; busy: boolean;
  setBusy: (value: boolean) => void; setNote: (value: string | null) => void; reload: () => void; open: (preview: Preview) => void;
}) {
  const body = version.payload.families[loc.family];
  const review = ready.reviews[`${version.id}/${loc.family}`] || { status: "unreviewed", notes: "", revision: 0 };
  const choice = ready.current_designs[loc.family] || { version_id: null, revision: 0 };
  const current = choice.version_id === version.id;
  const feedback = ready.feedback.filter((item) => item.version_id === version.id && item.family === loc.family).at(-1);
  const saveChoice = async (versionId: string | null) => {
    setBusy(true);
    const result = await act("cpp_current", "-", { app, family: loc.family, version_id: versionId, revision: choice.revision });
    setBusy(false);
    setNote(result.ok ? (versionId ? "Current design saved. Review status is unchanged. Nothing was published." : "Designation removed. This version and its notes are preserved.") : result.plain);
    if (result.ok) reload();
  };
  return (
    <>
      <button type="button" className="qbtn ghost" onClick={() => goStore({ view: "cpp", family: "", version: "", tab: "gallery" })}>All design families</button>
      <header className="cpp-head">
        <div><p className="cpp-kicker">Design family</p><h2>{body.name}</h2><p>{body.description}</p></div>
        <span className={`cpp-badge ${review.status}`}>{review.status === "unreviewed" ? "Design ready" : REVIEW_LABEL[review.status]}</span>
      </header>
      <VersionRow ready={ready} loc={loc} options={options} selected={version.id} />
      <div className="cpp-controls">
        <button type="button" className="qbtn primary" disabled={busy || current} onClick={() => void saveChoice(version.id)}>{current ? "Current design" : "Set as current design"}</button>
        {current && <button type="button" className="qbtn" disabled={busy} onClick={() => void saveChoice(null)}>Demote</button>}
        <span>{choice.version_id ? "One current design for this family" : "No current design selected. The gallery uses the latest draft."}</span>
        <Device loc={loc} />
      </div>
      {feedback?.detail.notes && (
        <aside className={`cpp-feedback${feedback.detail.sentiment === "liked" ? " is-liked" : ""}`}>
          <strong>{feedback.detail.sentiment === "liked" ? "Owner liked this opener" : "Owner requested a clearer opener"}</strong>
          <p>{feedback.detail.notes}</p>
          <small>Opener feedback only · {shortWhen(feedback.at)}. It does not approve the whole version.</small>
        </aside>
      )}
      <div className="cpp-tabs" role="tablist" aria-label="Design views">
        {TABS.map(([id, label]) => <button key={id} type="button" role="tab" aria-selected={loc.tab === id} className={loc.tab === id ? "is-on" : ""} onClick={() => goStore({ view: "cpp", family: loc.family, version: version.id, device: loc.device, tab: id })}>{label}</button>)}
      </div>
      <div role="tabpanel">
        {loc.tab === "screens" ? <Sequence body={body} device={loc.device} version={version} open={open} /> : loc.tab === "books" ? <Books body={body} open={open} /> : loc.tab === "features" ? <Features body={body} device={loc.device} open={open} /> : loc.tab === "review" ? <Review key={`${version.id}:${review.revision}`} app={app} family={loc.family} version={version} review={review} busy={busy} setBusy={setBusy} setNote={setNote} reload={reload} /> : loc.tab === "history" ? <History ready={ready} family={loc.family} /> : <FirstThree loc={loc} version={version} body={body} options={options} open={open} />}
      </div>
      <Targets body={body} />
    </>
  );
}

function FirstThree({ loc, version, body, options, open }: { loc: StoreLocation; version: CppVersion; body: CppFamilyBody; options: CppVersion[]; open: (preview: Preview) => void }) {
  const [compare, setCompare] = useState("");
  const earlier = earlierVersions(options, version, loc.family);
  const picked = earlier.find((item) => item.id === compare);
  const groups = picked ? comparison(picked, version, loc.family, loc.device) : [{ label: version.label, versionId: version.id, pages: firstThree(body, loc.device) }];
  return (
    <section>
      <div className="cpp-section"><h3>The first three, together.</h3>{earlier.length > 0 && (
        <label>Compare earlier version
          <select aria-label="Compare with earlier version" value={compare} onChange={(event) => setCompare(event.target.value)}>
            <option value="">{version.label} only</option>
            {earlier.map((item) => <option key={item.id} value={item.id}>{item.label} vs {version.label}</option>)}
          </select>
        </label>
      )}</div>
      <p>{body.change_summary || version.payload.change_summary || "Review the opening promise, book discovery and next step as one flow."}</p>
      <div className={`cpp-compare${picked ? " is-two" : ""}`}>
        {groups.map((group) => (
          <section key={group.versionId}>
            <h4>{group.label}</h4>
            <div className="cpp-open">
              {group.pages.map((page, index) => (
                <article key={`${group.versionId}-${page.id}-${index}`}>
                  <button type="button" onClick={() => open({ items: group.pages, index, title: `${body.name} · ${group.label}` })}><Shot image={page} alt={`${group.label} page ${index + 1}: ${page.label || "screen"}`} /></button>
                  <strong>{String(index + 1).padStart(2, "0")} {page.label}</strong>
                  <a href={page.download}>Download</a>
                </article>
              ))}
            </div>
          </section>
        ))}
      </div>
      <button type="button" className="qbtn" onClick={() => goStore({ ...loc, tab: "screens" })}>{`View full ${(body.sequences[loc.device] || []).length}-page sequence`}</button>
    </section>
  );
}

function Sequence({ body, device, version, open }: { body: CppFamilyBody; device: "iphone" | "ipad"; version: CppVersion; open: (preview: Preview) => void }) {
  const shots = body.sequences[device] || [];
  const deviceName = device === "ipad" ? "iPad" : "iPhone";
  if (shots.length === 0) return <p className="cpp-empty">This version has no {deviceName} screens.</p>;
  return (
    <section>
      <div className="cpp-section"><h3>{shots.length} screens. One story.</h3><span>{deviceName} · {shots[0].dimensions.join(" × ")}</span></div>
      <div className="cpp-seq">
        {shots.map((shot, index) => (
          <article key={`${shot.id}-${index}`}>
            <button type="button" onClick={() => open({ items: shots, index, title: body.name })}><Shot image={shot} alt={`${body.name} ${deviceName} page ${index + 1}, ${shot.label || "screen"}`} /></button>
            <strong><span>{String(index + 1).padStart(2, "0")}</span> {shot.label}</strong>
            {index === 1 && body.book_page && <em>Book discovery</em>}
            <a href={shot.download}>Download</a>
            <small>{shot.dimensions.join(" × ")}{shot.bytes ? ` · ${megabytes(shot.bytes)}` : ""}</small>
          </article>
        ))}
      </div>
      {(body.extras || []).length > 0 && (
        <>
          <h3>Header and search concepts</h3>
          <div className="cpp-seq">
            {(body.extras || []).map((shot, index) => (
              <article key={shot.id}><button type="button" onClick={() => open({ items: body.extras || [], index, title: body.name })}><Shot image={shot} alt={shot.label || "Companion artwork"} /></button><a href={shot.download}>Download</a></article>
            ))}
          </div>
        </>
      )}
      <details className="cpp-meta"><summary>Version and asset details</summary><pre>{`Imported ${shortWhen(version.imported_at)}\nSource saved ${shortWhen(version.source_time)}\nManifest SHA256: ${version.fingerprint}\nNative implementation: pending\nApp Store publication: not eligible`}</pre></details>
    </section>
  );
}

function Books({ body, open }: { body: CppFamilyBody; open: (preview: Preview) => void }) {
  const covers = body.books.map((book) => ({ ...book.cover, label: `${book.title} — ${book.author}` }));
  return (
    <section>
      <div className="cpp-section"><h3>Books in this concept</h3><span>{body.books.length} selected titles</span></div>
      <div className="cpp-books">
        {body.books.length === 0 && <p className="cpp-empty">This version does not list book metadata yet.</p>}
        {body.books.map((book, index) => (
          <article key={`${book.title}-${index}`}>
            <button type="button" onClick={() => open({ items: covers, index, title: body.name })}><Shot image={book.cover} alt={`${book.title} by ${book.author}`} /></button>
            <h3>{book.title}</h3><p>{book.author}</p><small>{book.category}</small>
          </article>
        ))}
      </div>
    </section>
  );
}

function Features({ body, device, open }: { body: CppFamilyBody; device: "iphone" | "ipad"; open: (preview: Preview) => void }) {
  const features = body.planned_features || [];
  const deviceName = device === "ipad" ? "iPad" : "iPhone";
  return (
    <section>
      <div className="cpp-section"><h3>Ideas for what comes next.</h3><span className="cpp-badge">No live AI integration</span></div>
      <p>Optional feature concepts, separate from the core page flow. Motion storyboards are designs only.</p>
      <div className="cpp-features">
        {features.length === 0 && <p className="cpp-empty">No planned feature screens in this version. The core flow stays unchanged.</p>}
        {features.map((feature) => {
          const frames = featureFrames<CppImage>(feature, device);
          return (
            <article key={feature.id}>
              <div className="cpp-feature-art">{frames[0] ? <button type="button" onClick={() => open({ items: frames, index: 0, title: `${body.name} · ${feature.title}`, motion: true })}><Shot image={frames[0]} alt={`${feature.title} concept`} /></button> : <p>Screen design pending</p>}</div>
              <div>
                <h3>{feature.title}</h3>
                <span className="cpp-badge">{feature.status === "concept-ready" ? "Concept ready" : "Planned"}</span>
                <p>{feature.description}</p>
                {frames.length > 0 ? <button type="button" className="qbtn" onClick={() => open({ items: frames, index: 0, title: `${body.name} · ${feature.title}`, motion: true })}>{frames.length > 1 ? "Preview motion concept" : "View design screen"}</button> : <small>No {deviceName} concept frames in this version yet.</small>}
                {frames.length > 1 && <small>{frames.length} authored frames · play, pause or step · {deviceName}</small>}
              </div>
            </article>
          );
        })}
      </div>
    </section>
  );
}

function Review({ app, family, version, review, busy, setBusy, setNote, reload }: {
  app: string; family: string; version: CppVersion; review: { status: string; notes: string; revision: number; updated_at?: string };
  busy: boolean; setBusy: (value: boolean) => void; setNote: (value: string | null) => void; reload: () => void;
}) {
  const [status, setStatus] = useState(review.status);
  const [notes, setNotes] = useState(review.notes);
  const dirty = status !== review.status || notes !== review.notes;
  const save = async () => {
    setBusy(true);
    const result = await act("cpp_review", "-", { app, version_id: version.id, family, status, notes, revision: review.revision });
    setBusy(false);
    setNote(result.ok ? "Review saved on this machine. This is a design note, not App Store approval." : result.plain);
    if (result.ok) reload();
  };
  return (
    <section className="cpp-review">
      <form onSubmit={(event) => { event.preventDefault(); void save(); }}>
        <h3>Your design review</h3>
        <p>Feedback stays on this family and version. Approval here is a design decision, not App Store approval.</p>
        <label htmlFor="cpp-status">Review status</label>
        <select id="cpp-status" value={status} onChange={(event) => setStatus(event.target.value)}>{Object.entries(REVIEW_LABEL).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select>
        <label htmlFor="cpp-notes">Notes</label>
        <textarea id="cpp-notes" maxLength={10000} value={notes} onChange={(event) => setNotes(event.target.value)} placeholder="What works? What should change before implementation?" />
        <button type="submit" className="qbtn primary" disabled={busy}>Save review</button>
        <span role="status">{dirty ? "Unsaved changes" : review.updated_at ? `Saved ${shortWhen(review.updated_at)}` : "No review saved yet"}</span>
      </form>
      <aside>
        <h3>Native implementation pending</h3>
        <p>These are future product concepts. Implementation has to happen before any live store use.</p>
        <p>{version.label} · {family}</p>
      </aside>
    </section>
  );
}

function History({ ready, family, kinds, limit }: { ready: CppState; family?: string; kinds?: string[]; limit?: number }) {
  const items = useMemo(() => ready.history.filter((event) => {
    if (kinds && !kinds.includes(event.kind)) return false;
    if (!family) return true;
    return event.family === family || (event.kind === "import" && (event.detail.families || []).includes(family));
  }).slice(0, limit ?? 500), [ready.history, family, kinds, limit]);
  return (
    <section>
      {!family && !limit && <header className="cpp-head"><div><p className="cpp-kicker">Every addition, kept</p><h2>Change history</h2><p>Imports, reviews and current-design changes stay here. Earlier work is not replaced.</p></div></header>}
      <div className="cpp-history">
        {items.length === 0 && <p className="cpp-empty">No changes recorded yet.</p>}
        {items.map((event) => {
          const version = ready.versions.find((item) => item.id === event.version_id);
          const name = event.family ? ready.families.find((item) => item.key === event.family)?.name : "";
          const title = event.kind === "import" ? `${event.detail.label || "Version"} added` : event.kind === "mascot_library" ? "Mascot library added" : event.kind === "feedback" ? `${name} · ${version?.label || ""} opener feedback` : event.kind === "current_design" ? `${name} · ${version?.label || ""} ${event.detail.action === "set" ? "set as current design" : "demoted"}` : `${name} · ${version?.label || ""} review saved`;
          const description = event.kind === "import" || event.kind === "mascot_library" ? event.detail.summary : event.kind === "feedback" ? (event.detail.sentiment === "liked" ? "Opener liked. Other pages were not approved." : "Opener needs revision. Other notes were preserved.") : event.kind === "current_design" ? (event.detail.action === "set" ? "Family design choice updated. Review approval and store status are unchanged." : "Current designation cleared. The version, notes and history are preserved.") : REVIEW_LABEL[event.detail.status || ""] || "Review saved";
          return <article key={event.id}><h3>{title}</h3><p>{description}</p>{event.detail.notes && <p>{event.detail.notes}</p>}<time dateTime={event.at}>{shortWhen(event.at)}</time></article>;
        })}
      </div>
    </section>
  );
}

function VersionRow({ ready, loc, options, selected }: { ready: CppState; loc: StoreLocation; options: CppVersion[]; selected: string }) {
  const row = useRef<HTMLDivElement>(null);
  const current = ready.current_designs[loc.family]?.version_id;
  const newest = options.at(-1)?.id;
  useEffect(() => {
    const scroller = row.current;
    const item = scroller?.querySelector<HTMLElement>("[aria-pressed=true]");
    if (!scroller || !item) return;
    const rowBox = scroller.getBoundingClientRect();
    const itemBox = item.getBoundingClientRect();
    scroller.scrollLeft = revealScroll(scroller.scrollLeft, scroller.clientWidth, itemBox.left - rowBox.left + scroller.scrollLeft, itemBox.width, scroller.scrollWidth);
  }, [selected, loc.device, loc.family]);
  return (
    <section>
      <div className="cpp-section"><h3>Design versions</h3><span>Choose a version. Every iteration stays.</span></div>
      <div className="cpp-versions" ref={row} aria-label="Design version history">
        {options.map((version) => {
          const image = version.payload.families[loc.family]?.sequences[loc.device]?.[0];
          return (
            <button key={version.id} type="button" className="cpp-version" aria-pressed={version.id === selected} onClick={() => goStore({ view: "cpp", family: loc.family, version: version.id, device: loc.device, tab: loc.tab || "first-three" })}>
              {image && <Shot image={image} alt={`${version.label} opening thumbnail`} />}
              <strong>{version.label}</strong>
              <small>{shortDay(version.source_time)}</small>
              <em className={current === version.id ? "is-current" : ""}>{current === version.id ? "Current design" : version.id === newest ? "Latest draft" : "Previous version"}</em>
            </button>
          );
        })}
      </div>
    </section>
  );
}

function Targets({ body }: { body: CppFamilyBody }) {
  const targets = body.targets || [];
  if (targets.length === 0) return null;
  return (
    <section className="cpp-targets">
      <h3>Mapped destinations</h3>
      <p>These are target mappings from the design snapshot, not a live store sync or a deployment status.</p>
      <ul>{targets.map((target) => <li key={`${target.intent}-${target.page_id || target.name}`}>{target.name} <code>{target.page_id || "Default product page"}</code></li>)}</ul>
    </section>
  );
}

function Device({ loc }: { loc: StoreLocation }) {
  return (
    <div className="cpp-device" role="group" aria-label="Device">
      {(["iphone", "ipad"] as const).map((device) => <button key={device} type="button" aria-pressed={loc.device === device} onClick={() => goStore({ ...loc, device })}>{device === "ipad" ? "iPad" : "iPhone"}</button>)}
    </div>
  );
}

function Shot({ image, alt }: { image: CppImage; alt: string }) {
  const [broken, setBroken] = useState(false);
  if (broken) return <span className="cpp-missing" role="img" aria-label={alt}>Image unavailable</span>;
  return (
    // eslint-disable-next-line @next/next/no-img-element -- original design bytes; an optimizer would change them
    <img src={image.url} alt={alt} width={image.dimensions[0]} height={image.dimensions[1]} loading="lazy" decoding="async" referrerPolicy="no-referrer" onError={() => setBroken(true)} />
  );
}
