import { notFound } from "next/navigation";
import PageFrame from "@/components/PageFrame";
import SavedItem from "@/components/SavedItem";
import { requirePageUser } from "@/lib/auth/session";

/** One saved answer, report or join result. The item itself is fetched by the page, so a slow one never blocks the frame. */
export default async function SavedItemPage({ params }: { params: Promise<{ type: string; id: string }> }) {
  if ("closed" in (await requirePageUser())) return null; // the layout says why
  const { type, id } = await params;
  if (type !== "answer" && type !== "result") notFound();
  return (
    <PageFrame title="HISTORY">
      <SavedItem type={type} id={id} />
    </PageFrame>
  );
}
