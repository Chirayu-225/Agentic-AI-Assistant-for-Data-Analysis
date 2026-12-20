import type { Metadata } from "next";
import { redirect } from "next/navigation";
import SignInPanel from "@/components/SignInPanel";
import { safePath } from "@/lib/auth/address";
import { signInMessage } from "@/lib/auth/messages";
import { whoIsThis } from "@/lib/auth/session";

export const metadata: Metadata = { title: "Sign in · Analyst Assistant" };
export const dynamic = "force-dynamic";

type Query = Record<string, string | string[] | undefined>;
const one = (v: string | string[] | undefined) => (Array.isArray(v) ? v[0] : v);

export default async function SignInPage({ searchParams }: { searchParams: Promise<Query> }) {
  const query = await searchParams;
  const next = safePath(one(query.callbackUrl));
  // "error" is how Auth.js reports a failure. Its own code names are not for people: any of them shows one sentence.
  const key = one(query.message) ?? (query.error ? "failed" : undefined);
  if (!key && (await whoIsThis()).state === "active") redirect(next);
  return (
    <main className="min-h-screen flex items-center justify-center px-4">
      <SignInPanel next={next} message={signInMessage(key)} />
    </main>
  );
}
