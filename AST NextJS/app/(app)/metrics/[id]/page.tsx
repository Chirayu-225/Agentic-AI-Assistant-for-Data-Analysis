import MetricPage from "@/components/MetricPage";
import PageFrame from "@/components/PageFrame";
import { requirePageUser } from "@/lib/auth/session";

export default async function OneMetricPage({ params }: { params: Promise<{ id: string }> }) {
  if ("closed" in (await requirePageUser())) return null; // the layout says why
  return (
    <PageFrame title="METRIC">
      <MetricPage id={(await params).id} />
    </PageFrame>
  );
}
