import { notFound, redirect } from "next/navigation";
import MarketScreen from "@/components/MarketScreen";
import PromptScreen from "@/components/PromptScreen";
import ScoutScreen from "@/components/ScoutScreen";
import SearchScreen from "@/components/SearchScreen";
import SettingsScreen from "@/components/SettingsScreen";
import ProductScreen from "@/components/ProductScreen";
import QueueScreen from "@/components/QueueScreen";
import TodayScreen from "@/components/TodayScreen";
import LanesScreen from "@/components/LanesScreen";
import ImproveScreen from "@/components/ImproveScreen";
import WhiteboardScreen from "@/components/whiteboard/WhiteboardScreen";
import { OLD_ADDRESSES, OUTREACH_TABS, TABS } from "@/lib/tabs";

const SECTIONS = [...TABS, ...OUTREACH_TABS.filter((t) => t.slug === "scout")];

export const dynamicParams = false;

export function generateStaticParams() {
  return [...SECTIONS.map((t) => t.slug), ...Object.keys(OLD_ADDRESSES)].map((section) => ({ section }));
}

export default async function Section({ params }: { params: Promise<{ section: string }> }) {
  const { section } = await params;
  if (section in OLD_ADDRESSES) redirect(OLD_ADDRESSES[section]);
  const tab = SECTIONS.find((t) => t.slug === section);
  if (!tab) notFound();
  if (tab.slug === "prompts") return <PromptScreen />;
  if (tab.slug === "scout") return <ScoutScreen />;
  if (tab.slug === "today") return <TodayScreen />;
  if (tab.slug === "queue") return <QueueScreen />;
  if (tab.slug === "lanes") return <LanesScreen />;
  if (tab.slug === "improve") return <ImproveScreen />;
  if (tab.slug === "whiteboard") return <WhiteboardScreen />;
  if (tab.slug === "search") return <SearchScreen />;
  if (tab.slug === "market") return <MarketScreen />;
  if (tab.slug === "settings") return <SettingsScreen />;
  return <ProductScreen />;
}
