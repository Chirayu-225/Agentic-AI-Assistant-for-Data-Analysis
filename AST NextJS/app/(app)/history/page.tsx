import PageFrame, { ComingSoon } from "@/components/PageFrame";
import { requirePageUser } from "@/lib/auth/session";

export default async function HistoryPage() {
  if ("closed" in (await requirePageUser())) return null; // the layout says why
  return (
    <PageFrame title="HISTORY">
      <ComingSoon text="Your questions and their saved answers will be listed here." />
    </PageFrame>
  );
}
