"use client";

import { useMemo, useSyncExternalStore } from "react";
import { parseStoreLocation, readBrowserLocation, subscribeBrowserLocation, type StoreLocation } from "./cpp";

export function useStoreLocation(): StoreLocation {
  const raw = useSyncExternalStore(subscribeBrowserLocation, readBrowserLocation, () => "");
  return useMemo(() => parseStoreLocation(raw), [raw]);
}
