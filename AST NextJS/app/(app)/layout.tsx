import { redirect } from "next/navigation";
import type { ReactNode } from "react";
import { AccountProvider } from "@/components/AccountMenu";
import ClosedNotice from "@/components/ClosedNotice";
import InvitationNotice from "@/components/InvitationNotice";
import { OpenFileProvider } from "@/components/OpenFile";
import { OpenWorkspaceProvider } from "@/components/OpenWorkspace";
import Workspace from "@/components/Workspace";
import { DATABASE_DOWN, NO_SUCH_WORKSPACE } from "@/lib/auth/messages";
import { requirePageUser } from "@/lib/auth/session";
import { myWorkspaces } from "@/lib/pythonClient";

// Every page in this folder is for a signed-in user. Without one, requirePageUser() leads to /signin.
export const dynamic = "force-dynamic";

export default async function SignedInLayout({ children }: { children: ReactNode }) {
  const who = await requirePageUser();
  if ("closed" in who) return <ClosedNotice text={who.closed} />;
  const mine = await myWorkspaces(who).catch((err) => {
    console.error("[layout] the workspaces could not be loaded:", err);
    return null;
  });
  if (!mine) return <ClosedNotice text={DATABASE_DOWN} />;
  const open = mine.workspaces.find((w) => (who.workspace ? w.id === who.workspace : w.kind === "personal"));
  if (!open) return <ClosedNotice text={NO_SUCH_WORKSPACE} link={{ href: "/", label: "Open my personal workspace" }} />;
  if (who.workspace && open.kind === "personal") redirect("/"); // it has no id in its address
  const team = open.kind === "team";
  return (
    <AccountProvider email={who.user.email}>
      <OpenWorkspaceProvider
        value={{ id: team ? open.id : "", team, name: open.name, mayChange: open.role !== "viewer", all: mine.workspaces, invitations: mine.invitations }}
      >
        <OpenFileProvider>
          <InvitationNotice />
          <Workspace />
          {children}
        </OpenFileProvider>
      </OpenWorkspaceProvider>
    </AccountProvider>
  );
}
