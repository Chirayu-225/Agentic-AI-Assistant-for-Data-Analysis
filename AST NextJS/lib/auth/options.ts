/**
 * lib/auth/options.ts — how Auth.js is used here: for the exchange with Google and GitHub, and nothing else.
 *
 * Authorization-code flow with state and PKCE for both, and a nonce for Google, all requested by name. What the provider
 * says about the person goes to the backend, which decides the account. The provider's tokens are used inside this one
 * request and then dropped: they are not in the cookie, not stored, and not logged.
 */
import type { NextAuthOptions, Profile, User } from "next-auth";
import type { OAuthConfig } from "next-auth/providers/oauth";
import type { AuthSettings } from "@/lib/auth/config";
import { safeUrl } from "@/lib/auth/address";
import { endSession, reportSignIn, type ProviderReport, type SessionClaim } from "@/lib/auth/backend";
import { COOKIE_SECONDS, sessionCookie } from "@/lib/auth/cookie";
import { refusalKey } from "@/lib/auth/messages";

interface GoogleClaims {
  sub: string;
  name?: string;
  email?: string;
  email_verified?: boolean;
}

interface GitHubPerson {
  id: number;
  name: string | null;
  login: string;
  emails: { email: string; verified: boolean; primary: boolean }[];
}

const HTTP = { timeout: 10_000 };
const NOREPLY = /@users\.noreply\.github\.com$/i;

export function googleProvider(settings: AuthSettings): OAuthConfig<GoogleClaims> {
  const base = settings.testProviderUrl ? `${settings.testProviderUrl}/google` : "https://accounts.google.com";
  return {
    id: "google",
    name: "Google",
    type: "oauth",
    wellKnown: `${base}/.well-known/openid-configuration`,
    authorization: { params: { scope: "openid email profile", prompt: "select_account" } },
    idToken: true,
    checks: ["pkce", "state", "nonce"],
    httpOptions: HTTP,
    ...settings.google,
    profile: (claims) => ({ id: claims.sub, name: claims.name ?? "" }),
  };
}

async function githubJson(url: string, accessToken: string | undefined): Promise<unknown> {
  const res = await fetch(url, {
    headers: {
      Authorization: `Bearer ${accessToken ?? ""}`,
      Accept: "application/vnd.github+json",
      "User-Agent": "analyst-assistant",
    },
    cache: "no-store",
    signal: AbortSignal.timeout(HTTP.timeout),
  });
  if (!res.ok) throw new Error("GitHub did not answer"); // never the address or the token
  return res.json();
}

export function githubProvider(settings: AuthSettings): OAuthConfig<GitHubPerson> {
  const stand = settings.testProviderUrl && `${settings.testProviderUrl}/github`;
  const site = stand || "https://github.com";
  const api = stand || "https://api.github.com";
  return {
    id: "github",
    name: "GitHub",
    type: "oauth",
    issuer: `${site}/login/oauth`,
    authorization: { url: `${site}/login/oauth/authorize`, params: { scope: "read:user user:email" } },
    token: `${site}/login/oauth/access_token`,
    userinfo: {
      url: `${api}/user`,
      // The email on the public profile is never used: it says nothing about being verified. /user/emails does.
      async request({ tokens }) {
        const [person, emails] = await Promise.all([
          githubJson(`${api}/user`, tokens.access_token),
          githubJson(`${api}/user/emails?per_page=100`, tokens.access_token),
        ]);
        const { id, name, login } = person as GitHubPerson;
        const list = Array.isArray(emails) ? (emails as GitHubPerson["emails"]) : [];
        const usable = list.filter((e) => e.verified === true && !NOREPLY.test(e.email));
        return { id, name, login, emails: usable } as unknown as Profile;
      },
    },
    checks: ["pkce", "state"],
    httpOptions: HTTP,
    ...settings.github,
    profile: (person) => ({ id: String(person.id), name: person.name ?? person.login }),
  };
}

function reportOf(provider: string, accountId: string, user: User, profile: Profile | undefined): ProviderReport {
  const displayName = (user.name ?? "").slice(0, 200);
  if (provider === "google") {
    const { email, email_verified } = profile as unknown as GoogleClaims;
    const emails = email ? [{ email, verified: email_verified === true, primary: true }] : [];
    return { provider, providerAccountId: accountId, displayName, emails };
  }
  const { emails } = profile as unknown as GitHubPerson;
  return {
    provider: "github",
    providerAccountId: accountId,
    displayName,
    emails: emails.map((e) => ({ email: e.email, verified: e.verified === true, primary: e.primary === true })),
  };
}

type Signed = User & { claim?: SessionClaim };

export function authOptions(settings: AuthSettings): NextAuthOptions {
  return {
    secret: settings.cookieSecret,
    providers: [googleProvider(settings), githubProvider(settings)],
    session: { strategy: "jwt", maxAge: COOKIE_SECONDS },
    useSecureCookies: settings.appOrigin.startsWith("https://"),
    cookies: { sessionToken: sessionCookie(settings) },
    pages: { signIn: "/signin", signOut: "/", error: "/signin" },
    callbacks: {
      async signIn({ user, account, profile }) {
        if (!account) return false;
        const { provider, providerAccountId } = account;
        const done = await reportSignIn(settings, reportOf(provider, providerAccountId, user, profile), (code) =>
          refusalKey(code, provider),
        );
        if (!done.ok) return `${settings.appOrigin}/signin?message=${done.message}`;
        (user as Signed).claim = { userId: done.userId, sessionId: done.sessionId };
        return true;
      },
      // A new object on purpose: Auth.js offers name, email and picture here, and none of them belongs in the cookie.
      jwt({ token, user }) {
        const claim = (user as Signed | undefined)?.claim;
        return claim ? { uid: claim.userId, sid: claim.sessionId } : { uid: token.uid, sid: token.sid };
      },
      // What /api/auth/session shows to scripts on the page: that there is a session, and nothing about it.
      session: ({ session }) => ({ expires: session.expires }),
      redirect: ({ url }) => safeUrl(url, settings.appOrigin),
    },
    events: {
      async signOut({ token }) {
        const { uid, sid } = (token ?? {}) as { uid?: string; sid?: string };
        if (uid && sid) await endSession(settings, { userId: uid, sessionId: sid });
      },
    },
    // Auth.js would print whole profiles and error details, which can hold emails and tokens. Only its own code name is kept.
    logger: {
      error: (code) => console.error(`[auth] ${code}`),
      warn: (code) => console.warn(`[auth] ${code}`),
      debug: () => {},
    },
  };
}
