"use client";

import { useEffect, useReducer } from "react";
import { blankDraft, historyReducer, keepDraft, readDraft, startHistory, type History } from "@/lib/flowdraft";

const draftKey = (app: string) => `cc-studio-draft-${app}`;
// The draft the owner left in this tab, or an empty one. Storage may be blocked: then every visit starts empty.
function firstDraft(app: string): History {
  try {
    return startHistory(readDraft(sessionStorage.getItem(draftKey(app))) ?? blankDraft());
  } catch {
    return startHistory();
  }
}

// The template in progress, with its undo history, kept in the tab between visits. It belongs to the Templates area, not the editor, so the
// overview can show it, start a new one, or hand the editor a saved one to open.
export function useDraft(app: string) {
  const [h, dispatch] = useReducer(historyReducer, app, firstDraft);
  useEffect(() => {
    try { sessionStorage.setItem(draftKey(app), keepDraft(h.now)); } catch { /* storage may be blocked: the draft just does not outlive the page */ }
  }, [app, h.now]);
  return [h, dispatch] as const;
}
