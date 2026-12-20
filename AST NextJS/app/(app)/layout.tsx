import type { ReactNode } from "react";
import { AccountProvider } from "@/components/AccountMenu";
import ClosedNotice from "@/components/ClosedNotice";
import { OpenFileProvider } from "@/components/OpenFile";
import Workspace from "@/components/Workspace";
import { requirePageUser } from "@/lib/auth/session";

// Every page in this folder is for a signed-in user. Without one, requirePageUser() leads to /signin.
export const dynamic = "force-dynamic";

export default async function SignedInLayout({ children }: { children: ReactNode }) {
  const who = await requirePageUser();
  if ("closed" in who) return <ClosedNotice text={who.closed} />;
  return (
    <AccountProvider email={who.user.email}>
      <OpenFileProvider>
        <Workspace />
        {children}
      </OpenFileProvider>
    </AccountProvider>
  );
}
