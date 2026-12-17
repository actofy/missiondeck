"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import type { ReactNode } from "react";
import { useEngine } from "@/lib/engine";
import { yourTurn } from "@/lib/yourturn";
import { cap } from "@/lib/format";
import { OUTREACH_TABS, TABS } from "@/lib/tabs";
import CommandBar from "./CommandBar";
import StatusStrip from "./StatusStrip";
import AppSwitcher from "./AppSwitcher";

export default function Shell({ children }: { children: ReactNode }) {
  const pathname = usePathname();
  const { app: picked, data, failed, retry } = useEngine();
  const account = data.status?.apps?.find((a) => a.app_id === (picked || data.flow?.app));
  const kind = account?.kind || data.flow?.kind;
  const tabs = kind === "outreach" ? OUTREACH_TABS : TABS;
  const absent = Array.isArray(data.search?.questions) ? data.search.questions.filter((q) => q?.verdict === "absent").length : undefined;
  const counts: Record<string, number | undefined> = {
    queue: yourTurn(data)?.count,
    product: data.product?.signals?.length,
    search: absent,
  };
  const unit: Record<string, string> = { search: "questions with no answer naming us" };

  return (
    <div className="min-h-screen">
      <StatusStrip />
      <header className="border-b border-line bg-header">
        <div className="flex flex-wrap items-center gap-x-7 gap-y-3 px-[var(--page-pad)] py-3">
          <div className="flex items-center gap-3">
            <span className="font-display text-[17px] font-semibold tracking-[0.01em]">Command Center</span>
            <AppSwitcher app={data.flow ? cap(account?.name || data.flow.app) : null} apps={data.status?.apps ?? []} />
          </div>
          <nav aria-label="Sections" className="flex min-w-0 flex-[999_1_420px] flex-wrap gap-x-1.5 gap-y-1 3xl:flex-nowrap">
            {tabs.map((t) => {
              const current = pathname === t.href;
              const count = counts[t.slug];
              return (
                <Link
                  key={t.href}
                  href={t.href}
                  aria-current={current ? "page" : undefined}
                  className={`flex min-h-11 items-center gap-2 rounded-lg px-3 no-underline ${current ? "bg-accent font-semibold !text-bg" : "font-medium !text-nav hover:bg-card"}`}
                >
                  {t.label}
                  {count !== undefined && (
                    <span className="rounded-full bg-track px-2 py-px text-[13px] font-semibold text-ink">
                      {count}
                      <span className="sr-only"> {unit[t.slug] ?? "waiting"}</span>
                    </span>
                  )}
                </Link>
              );
            })}
          </nav>
          <CommandBar tabs={tabs} />
        </div>
      </header>
      <main className="deck px-[var(--page-pad)] pb-14 pt-7">{!data.flow ? <p role="status" className="text-muted">{failed ? <>Could not load this workspace. <button className="btn" onClick={retry}>Retry connection</button></> : "Opening workspace…"}</p> :
        !tabs.some((t) => t.href === pathname) ? <div className="card gap-3 p-6"><h1 className="heading">Choose a section for {account?.name || data.flow.app}</h1><Link href={tabs[0].href}>Open {tabs[0].label}</Link></div> : children}</main>
    </div>
  );
}
