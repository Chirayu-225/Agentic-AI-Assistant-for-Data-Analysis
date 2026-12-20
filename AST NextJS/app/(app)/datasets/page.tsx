import PageFrame, { ComingSoon } from "@/components/PageFrame";
import { requirePageUser } from "@/lib/auth/session";

export default async function DatasetsPage() {
  if ("closed" in (await requirePageUser())) return null; // the layout says why
  return (
    <PageFrame title="MY DATASETS">
      <ComingSoon text="Your files and their cleaned versions will be listed here." />
    </PageFrame>
  );
}
