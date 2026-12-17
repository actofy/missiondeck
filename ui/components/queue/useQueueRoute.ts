"use client";

import { useEffect, useState } from "react";
import { openFragment } from "@/lib/hash";
import { boardStageForHash, type BoardStage } from "@/lib/queue";
import { TRACK_EVENT } from "@/lib/tabs";
import { parseHash, type Route } from "@/lib/tplview";

// The parts of the Queue that sit behind "Content operations": an address that names one opens them.
const RESOURCES = ["reels", "loop", "rules", "posting", "ads"];
export const stageLink = (key: BoardStage) => (key === "all" ? "#all" : `#stage/${key}`);

// Where the Queue is, read from its address: /queue#templates, /queue#t-<key>, /queue#m_ab12 (a card's panel), /queue#stage/ready, or the cards.
export function useQueueRoute() {
  const [stage, setStage] = useState<BoardStage>("all");
  const [route, setRoute] = useState<Route>({ view: "cards", tpl: null, card: null });
  const [sel, setSel] = useState<string | null>(null);
  const [resources, setResources] = useState(false);
  useEffect(() => {
    const go = () => {
      const r = parseHash(window.location.hash);
      const h = window.location.hash.slice(1);
      setStage(boardStageForHash(h));
      if (RESOURCES.includes(h)) setResources(true);
      setRoute(r);
      setSel(r.card);
    };
    const follow = (event: Event) => {
      const next = (event as CustomEvent<{ id: string }>).detail?.id;
      if (!next) return;
      setStage("all"); setRoute({ view: "cards", card: next, tpl: null }); setSel(next);
    };
    const first = setTimeout(go, 0);
    window.addEventListener("hashchange", go);
    window.addEventListener(TRACK_EVENT, follow);
    return () => {
      clearTimeout(first);
      window.removeEventListener("hashchange", go);
      window.removeEventListener(TRACK_EVENT, follow);
    };
  }, []);
  const show = (view: Route["view"]) => {
    if (view !== "cards") openFragment(`#${view}`);
    else {
      history.pushState(null, "", window.location.pathname + window.location.search);
      window.dispatchEvent(new HashChangeEvent("hashchange"));
    }
  };
  const select = (id: string) => {
    history.replaceState(null, "", `#${id}`);
    setSel(id);
  };
  const closeTask = () => {
    setSel(null);
    history.replaceState(null, "", window.location.pathname + window.location.search + (stage === "all" ? "" : stageLink(stage)));
  };
  return { stage, route, sel, resources, setResources, show, select, closeTask };
}
