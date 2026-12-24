import MemoryHome from "@/components/MemoryHome";
import PageFrame from "@/components/PageFrame";
import { requirePageUser } from "@/lib/auth/session";

export default async function MemoryPage() {
  if ("closed" in (await requirePageUser())) return null; // the layout says why
  return (
    <PageFrame title="MEMORY">
      <MemoryHome />
    </PageFrame>
  );
}
