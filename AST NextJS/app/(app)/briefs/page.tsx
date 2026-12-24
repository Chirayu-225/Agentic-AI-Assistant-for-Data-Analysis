import BriefsHome from "@/components/BriefsHome";
import PageFrame from "@/components/PageFrame";
import { requirePageUser } from "@/lib/auth/session";

export default async function BriefsPage() {
  if ("closed" in (await requirePageUser())) return null; // the layout says why
  return (
    <PageFrame title="WEEKLY BRIEF">
      <BriefsHome />
    </PageFrame>
  );
}
