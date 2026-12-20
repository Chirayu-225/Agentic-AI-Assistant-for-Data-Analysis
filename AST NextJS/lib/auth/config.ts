/**
 * lib/auth/config.ts — the settings sign-in needs, read in one place. null means "not set up": the app then stays closed
 * and says so. The server log names what is missing, never a value.
 *
 * TESTS play Google and GitHub with a local stand-in (AUTH_TEST_PROVIDERS=1 and AUTH_TEST_PROVIDER_URL). That is refused
 * unless the stand-in AND this app are on this machine and no real client id or secret is set, so a real sign-in can never
 * be pointed at another server, and a stand-in can never be used for a real one.
 *
 * Runs in middleware too, so it uses no Node-only code.
 */

export interface ProviderKeys {
  clientId: string;
  clientSecret: string;
}

export interface AuthSettings {
  appOrigin: string; // e.g. "http://localhost:3000": the one address this app answers to
  cookieSecret: string;
  assertionSecret: string;
  google: ProviderKeys;
  github: ProviderKeys;
  testProviderUrl: string | null;
}

type Env = Record<string, string | undefined>;

const MIN_SECRET = 32;
const REAL_KEYS = ["GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET", "GITHUB_CLIENT_ID", "GITHUB_CLIENT_SECRET"] as const;

export function isLoopback(hostname: string): boolean {
  return hostname === "localhost" || hostname === "127.0.0.1" || hostname === "[::1]";
}

function webAddress(value: string | undefined): URL | null {
  try {
    const url = new URL(value ?? "");
    return url.protocol === "http:" || url.protocol === "https:" ? url : null;
  } catch {
    return null;
  }
}

let lastProblem = "";
function refuse(problem: string): null {
  if (problem !== lastProblem) console.error(`[auth] sign-in is not set up: ${problem}`);
  lastProblem = problem;
  return null;
}

export function authSettings(env: Env = process.env): AuthSettings | null {
  const app = webAddress(env.NEXTAUTH_URL);
  if (!app) return refuse("NEXTAUTH_URL is missing or not a web address");
  for (const name of ["NEXTAUTH_SECRET", "AUTH_ASSERTION_SECRET"]) {
    if ((env[name] ?? "").length < MIN_SECRET) return refuse(`${name} is missing or shorter than ${MIN_SECRET} characters`);
  }
  const common = { appOrigin: app.origin, cookieSecret: env.NEXTAUTH_SECRET!, assertionSecret: env.AUTH_ASSERTION_SECRET! };

  if (env.AUTH_TEST_PROVIDERS || env.AUTH_TEST_PROVIDER_URL) {
    const stand = webAddress(env.AUTH_TEST_PROVIDER_URL);
    if (env.AUTH_TEST_PROVIDERS !== "1" || !stand) return refuse("AUTH_TEST_PROVIDERS and AUTH_TEST_PROVIDER_URL must be set together");
    if (!isLoopback(stand.hostname) || !isLoopback(app.hostname)) return refuse("test providers work on this machine only");
    if (REAL_KEYS.some((k) => env[k])) return refuse("test providers cannot be used together with real client ids or secrets");
    const keys = { clientId: "test-client", clientSecret: "test-client-password" };
    return { ...common, google: keys, github: keys, testProviderUrl: stand.origin };
  }

  const missing = REAL_KEYS.filter((k) => !env[k]);
  if (missing.length) return refuse(`${missing.join(", ")} missing`);
  return {
    ...common,
    google: { clientId: env.GOOGLE_CLIENT_ID!, clientSecret: env.GOOGLE_CLIENT_SECRET! },
    github: { clientId: env.GITHUB_CLIENT_ID!, clientSecret: env.GITHUB_CLIENT_SECRET! },
    testProviderUrl: null,
  };
}
