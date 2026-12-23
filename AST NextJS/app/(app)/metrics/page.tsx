import PageFrame from "@/components/PageFrame";
import RegularTables from "@/components/RegularTables";
import { requirePageUser } from "@/lib/auth/session";

export default async function MetricsPage() {
  if ("closed" in (await requirePageUser())) return null; // the layout says why
  return (
    <PageFrame title="METRICS">
      <RegularTables />
    </PageFrame>
  );
}
