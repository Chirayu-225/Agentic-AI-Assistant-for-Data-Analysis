import DatasetList from "@/components/DatasetList";
import PageFrame from "@/components/PageFrame";
import { requirePageUser } from "@/lib/auth/session";

export default async function DatasetsPage() {
  if ("closed" in (await requirePageUser())) return null; // the layout says why
  return (
    <PageFrame title="MY DATASETS">
      <DatasetList />
    </PageFrame>
  );
}
