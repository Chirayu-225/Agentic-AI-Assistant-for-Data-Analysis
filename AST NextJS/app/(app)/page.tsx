import { requirePageUser } from "@/lib/auth/session";

// The start page is the workspace, which the layout keeps mounted (components/Workspace.tsx).
export default async function StartPage() {
  await requirePageUser();
  return null;
}
