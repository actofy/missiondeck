"use client";

import Link from "next/link";
import { useMemo, useState } from "react";
import { useEngine } from "@/lib/engine";
import { usd, when } from "@/lib/format";
import { GROUPS, normalizeSchedules } from "@/lib/schedules";
import { label } from "@/lib/words";
import { Section, SectionHead, StatBoxes } from "./engine/parts";
import { Tag } from "./market/bits";
import Editors from "./settings/Editors";
import { Everything, Models } from "./settings/ReadOnly";
import AiSpend from "./settings/AiSpend";
import Connections from "./settings/Connections";
import ScheduleRow from "./settings/ScheduleRow";
import WorkspaceSettings from "./settings/WorkspaceSettings";

export default function SettingsScreen() {
  const { data } = useEngine();
  const sch = useMemo(() => normalizeSchedules(data.schedules), [data.schedules]);
  const app = sch.app || data.flow?.app;
  const zone = sch.timezone || data.settings?.timezone || "UTC";
  const { timer, month, jobs } = sch;
  const groups = useMemo(() => {
    const order: string[] = [];
    for (const j of jobs) if (!order.includes(j.group)) order.push(j.group);
    return order.map((g) => ({ g, rows: jobs.filter((j) => j.group === g) }));
  }, [jobs]);
  const calls = useMemo(() => jobs.flatMap((j) => j.calls), [jobs]);
  const title = (id: string) => jobs.find((j) => j.id === id)?.title ?? id;
  const [area, setArea] = useState<"workspace" | "engine">("workspace");

  return (
    <>
      <header className="view-head span-all"><div><h1>Settings</h1><p>Your workspace&apos;s folders, repos, sites and keys, and the engine&apos;s automations, connections and limits.</p></div><Link href="/prompts">View prompts</Link></header>
      <nav aria-label="Settings areas" role="tablist" className="span-all flex flex-wrap gap-2">
        <button type="button" role="tab" aria-selected={area === "workspace"} className={`btn ${area === "workspace" ? "bg-panel" : "bg-bg text-muted"}`} onClick={() => setArea("workspace")}>Workspace</button>
        <button type="button" role="tab" aria-selected={area === "engine"} className={`btn ${area === "engine" ? "bg-panel" : "bg-bg text-muted"}`} onClick={() => setArea("engine")}>Automation, models &amp; limits</button>
      </nav>
      {area === "workspace" ? (
        <Section id="settings-workspace" className="span-all">
          <SectionHead id="settings-workspace-h" tag="workspace" title="Everything this workspace is set up with, saved in the database. The engine reads it from here." />
          <WorkspaceSettings app={app} />
        </Section>
      ) : (
      <>
      <AiSpend />
      <Section id="settings-schedules" className="span-wide">
        <SectionHead id="settings-schedules-h" tag="automation" title="Schedules" />
        <StatBoxes
          className="grid-cols-2 lg:grid-cols-4"
          items={[
            { k: "timer", v: <span className="text-[clamp(16px,2.4vw,22px)]">{timer ? (timer.installed ? "Installed" : "Not installed") : "Unknown"}</span> },
            { k: "time zone", v: <span className="text-[clamp(14px,2vw,20px)] [overflow-wrap:anywhere]">{sch.timezone ?? zone}</span> },
            { k: "model spend this month", v: month.spent_usd !== null ? `${usd(month.spent_usd)}${month.cap_usd !== null ? ` of ${usd(month.cap_usd)}` : ""}` : "Unknown" },
            { k: "enabled jobs, a month", v: month.scheduled_usd !== null ? usd(month.scheduled_usd) : "Unknown" },
          ]}
        />
        {timer?.installed === false && <p className="rounded-lg border border-amber bg-bg p-3 text-sm">The timer is not installed, so nothing starts by itself yet. Switches and frequencies are saved, and take effect once it is.</p>}
        {timer?.installed && timer.last_tick && <p className="reading text-sm text-muted">The timer checks every {timer.every_minutes ?? "few"} minutes. Last check {when(timer.last_tick, zone)}.</p>}
        <p className="reading text-sm text-muted">Schedules and provider caps are shared across applicable apps. Hours are in {zone}. A job that is off is skipped by the timer; it can still be run by hand. Changing a job here changes when it runs and nothing else: no cap, limit or model.</p>

        {jobs.length === 0 && <p className="rounded-xl border border-card-line bg-panel p-4 text-muted">The engine has not sent its list of jobs yet, so none are shown. Nothing is guessed.</p>}
        {groups.map(({ g, rows }) => (
          <details key={g} className="resource-drawer"><summary>{GROUPS[g] ?? label(g)} <small>{rows.filter((j) => j.enabled).length} of {rows.length} enabled</small></summary>
            <ul className="cards m-0 list-none gap-3 p-0 [--card-min:30rem]">
              {rows.map((j) => (
                <ScheduleRow key={j.id} job={j} app={app} timer={timer} zone={zone} />
              ))}
            </ul>
          </details>
        ))}

        <div className="flex flex-col gap-2 rounded-xl border border-card-line bg-panel p-4">
          <Tag>change log</Tag>
          {sch.changes.length === 0 ? (
            <p className="text-muted">Nothing has been changed from the defaults.</p>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full min-w-[560px] border-collapse text-left text-[13px]">
                <caption className="sr-only">Changes to when jobs run, newest first</caption>
                <thead><tr>{["when", "job", "from", "to"].map((h) => <th key={h} scope="col" className="tag px-3 py-2 font-normal">{h}</th>)}</tr></thead>
                <tbody>
                  {sch.changes.map((c, k) => (
                    <tr key={`${c.at}${c.id}${k}`} className="border-t border-line">
                      <td className="px-3 py-1.5">{Number.isNaN(Date.parse(c.at)) ? c.at : when(c.at, zone)}</td>
                      <td className="px-3 py-1.5 font-medium">{title(c.id)}</td>
                      <td className="px-3 py-1.5 text-muted">{c.from}</td>
                      <td className="px-3 py-1.5">{c.to}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </Section>

      <Section id="settings-templates" className="span-all">
        <SectionHead id="settings-templates-h" tag="templates" title="Templates now live in the Queue." />
        <p className="reading text-base text-muted">Each template, its code flow and its settings are in one place, next to the cards that run on it. <Link href="/queue#templates" className="underline">Open the Templates view</Link>.</p>
      </Section>
      <Connections />

      <div className="deck-stack">
      <Section id="settings-models">
        <SectionHead id="settings-models-h" tag="models" title="Models by role" />
        <Models calls={calls} />
      </Section>

      {data.settings?.editable && (
        <Section id="settings-edit">
          <SectionHead id="settings-edit-h" tag="your changes" title="Limits, lanes, routes, formats and scoring. A change is saved with its date. The file is not rewritten." />
          <Editors s={data.settings} zone={zone} />
        </Section>
      )}

      <Section id="settings-rest">
        <SectionHead id="settings-rest-h" tag="targets" title="Outside targets, shown beside results." />
        <Everything s={data.settings ? { ...data.settings, limits: undefined, lanes: undefined, channels: undefined, formats: undefined, scoring: undefined } : undefined} />
      </Section>
      </div>
      </>
      )}
    </>
  );
}
