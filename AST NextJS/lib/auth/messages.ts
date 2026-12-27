/**
 * lib/auth/messages.ts — every sentence sign-in can show. Addresses carry only a short key (/signin?message=cancelled), so
 * a made-up link can never put words of its own on the page: an unknown key shows the general sentence.
 */
export const SIGNED_OUT = "You have been signed out. Sign in to continue.";
export const DATABASE_DOWN = "Saved data cannot be reached right now. Check that PostgreSQL is running, then reload.";
export const SERVICE_DOWN = "The analysis service cannot be reached right now. Check that it is running, then reload.";
export const NO_SUCH_WORKSPACE = "This workspace is not available. You may have been removed from it, or it was deleted.";
export const ACCOUNT_PAUSED = "This account was paused by an administrator. Nothing was deleted. Ask them to resume it.";
export const NOT_SET_UP = "Sign-in is not set up on this server yet.";
export const tooManyRequests = (seconds: number) => `Too many requests. Please wait ${seconds}s and try again.`;
const FAILED = "Sign-in did not work. Nothing was changed. Please try again.";

const PLAIN: Record<string, string> = {
  "session-ended": SIGNED_OUT,
  database: DATABASE_DOWN,
  service: SERVICE_DOWN,
  "not-set-up": NOT_SET_UP,
  paused: ACCOUNT_PAUSED,
  cancelled: "Sign-in was cancelled. Nothing was changed.",
  "signed-out": "You have signed out.",
  "signed-out-here":
    "You have signed out in this browser. Saved data could not be reached, so the session itself ends after 7 days without use.",
  "signed-out-everywhere": "You have signed out on every device.",
  "account-deleted": "Your account and everything in it have been deleted.",
  "account-deleted-soon": "Your account has been deleted. A few of its files are still in use and will be removed shortly.",
  "two-accounts": "These email addresses belong to two different accounts here. Sign in the way you did before.",
  "not-allowed": "This app is open to invited people only, and your email address is not on the list. Ask the person who runs it.",
  "no-list": "Nobody can sign in yet. The person who runs this app has to add the email addresses that may sign in to its settings.",
  "being-deleted": "This account is being deleted. Please try again in a moment.",
  "no-verified-email-github":
    "Your GitHub account has no verified email address. Verify one in GitHub's email settings, then sign in again.",
  "no-verified-email-google": "Your Google account has no verified email address. Verify one with Google, then sign in again.",
  "main-email-not-verified-github":
    "The main email address of your GitHub account is not verified. Verify it in GitHub's email settings, then sign in again.",
};

const GOOD_NEWS = new Set(["signed-out", "signed-out-everywhere", "account-deleted", "account-deleted-soon"]);
const has = (key: string) => Object.prototype.hasOwnProperty.call(PLAIN, key);

export interface SignInMessage {
  text: string;
  tone: "info" | "problem";
}

export function signInMessage(key: string | undefined): SignInMessage | null {
  if (!key) return null;
  return { text: has(key) ? PLAIN[key] : FAILED, tone: GOOD_NEWS.has(key) ? "info" : "problem" };
}

/** The key for a refusal code of the backend (auth/accounts.py). */
export function refusalKey(code: string, provider: string): string {
  const key = code.replace(/_/g, "-");
  return [key, `${key}-${provider}`].find(has) ?? "failed";
}
