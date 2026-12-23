import PageFrame from "@/components/PageFrame";
import PrivacyPanel from "@/components/PrivacyPanel";
import { requirePageUser } from "@/lib/auth/session";

export default async function PrivacyPage() {
  if ("closed" in (await requirePageUser())) return null; // the layout says why
  return (
    <PageFrame title="PRIVACY">
      <PrivacyPanel />
    </PageFrame>
  );
}
