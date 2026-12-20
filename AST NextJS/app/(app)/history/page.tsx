import HistoryList from "@/components/HistoryList";
import PageFrame from "@/components/PageFrame";
import { requirePageUser } from "@/lib/auth/session";
import { isTab } from "@/lib/historyTabs";

export default async function HistoryPage({ searchParams }: { searchParams: Promise<Record<string, string | string[] | undefined>> }) {
  if ("closed" in (await requirePageUser())) return null; // the layout says why
  const { kind, search } = await searchParams;
  return (
    <PageFrame title="HISTORY">
      <HistoryList firstTab={isTab(kind) ? kind : "all"} firstSearch={typeof search === "string" ? search.slice(0, 200) : ""} />
    </PageFrame>
  );
}
