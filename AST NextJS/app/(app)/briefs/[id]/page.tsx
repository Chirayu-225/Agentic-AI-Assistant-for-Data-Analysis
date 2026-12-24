import BriefPage from "@/components/BriefPage";
import PageFrame from "@/components/PageFrame";
import { requirePageUser } from "@/lib/auth/session";

export default async function OneBriefPage({ params }: { params: Promise<{ id: string }> }) {
  if ("closed" in (await requirePageUser())) return null; // the layout says why
  return (
    <PageFrame title="WEEKLY BRIEF">
      <BriefPage id={(await params).id} />
    </PageFrame>
  );
}
