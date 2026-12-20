/**
 * lib/signOut.ts — signs out from the browser's side. On success it leaves for the sign-in page with a full page load, so
 * nothing of this user stays in memory; otherwise it returns the sentence to show.
 */
import { plainError } from "@/lib/plainError";

export async function signOut(everywhere: boolean): Promise<string | null> {
  try {
    const res = await fetch("/api/account/sign-out", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ everywhere }),
    });
    const data = (await res.json()) as { success?: boolean; message?: string; error?: string };
    if (!res.ok || !data.success) return data.error ?? "Signing out did not work. Please try again.";
    window.location.assign(`/signin?message=${encodeURIComponent(data.message ?? "signed-out")}`);
    return null;
  } catch (err) {
    return plainError(err);
  }
}
