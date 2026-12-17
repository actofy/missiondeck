import { tplHash } from "./tplview.ts";

export const OUTREACH_TABS = [
  { slug: "scout", href: "/scout", label: "Scout" },
  { slug: "queue", href: "/queue", label: "Queue" },
  { slug: "prompts", href: "/prompts", label: "Prompts" },
  { slug: "settings", href: "/settings", label: "Settings" },
] as const;

export const TABS = [
  { slug: "today", href: "/today", label: "Today" },
  { slug: "queue", href: "/queue", label: "Queue" },
  { slug: "whiteboard", href: "/whiteboard", label: "Whiteboard" },
  { slug: "lanes", href: "/lanes", label: "Lanes" },
  { slug: "improve", href: "/improve", label: "Improve" },
  { slug: "market", href: "/market", label: "Market" },
  { slug: "search", href: "/search", label: "Search" },
  { slug: "product", href: "/product", label: "Product" },
  { slug: "prompts", href: "/prompts", label: "Prompts" },
  { slug: "settings", href: "/settings", label: "Settings" },
] as const;

// Old addresses still work: each goes to the part of a current tab that took it over.
export const OLD_ADDRESSES: Record<string, string> = {
  patterns: "/market#patterns",
  reels: "/queue#reels",
  editing: "/queue#running",
  ideas: "/queue#ideas",
  ads: "/queue#ads",
};

// Addresses inside the Queue. One place builds them, so every id is encoded the same way.
export const cardHash = (id: string) => `#${encodeURIComponent(id)}`;
export const historyHash = (id: string) => `#history/${encodeURIComponent(id)}`;
export const cardLink = (id: string) => `/queue${cardHash(id)}`;
export const historyLink = (id: string) => `/queue${historyHash(id)}`;
export const templateLink = (key: string) => `/queue${tplHash(key)}`;
// The event that tells the open Queue to follow a card (sent when a card makes a new one).
export const TRACK_EVENT = "cc-track";
