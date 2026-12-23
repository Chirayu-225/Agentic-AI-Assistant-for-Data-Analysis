/**
 * middleware.ts — runs before every page and API route (except the upload route, see the matcher).
 *
 *   1. 127.0.0.1 goes to localhost: the sign-in cookie and the callback addresses belong to one host name
 *   2. a request that could change something must come from this app's own pages
 *   3. without a sign-in cookie, pages lead to /signin and API routes answer 401
 *   4. /w/<id>/datasets is the page /datasets of that workspace (lib/workspaceAddress.ts)
 *
 * The cookie is only read here. Whether its session is still open is checked by requireUser() and requirePageUser()
 * (lib/auth/session.ts), because middleware must never be the only check.
 */
import { NextResponse, type NextRequest } from "next/server";
import { FOREIGN_REQUEST, isForeign, isOtherName } from "@/lib/auth/address";
import { authSettings } from "@/lib/auth/config";
import { readCookie, sessionCookie } from "@/lib/auth/cookie";
import { NOT_SET_UP, SIGNED_OUT } from "@/lib/auth/messages";
import { splitWorkspace, WORKSPACE_HEADER } from "@/lib/workspaceAddress";

const refuse = (error: string, status: number) => NextResponse.json({ success: false, error }, { status });

export async function middleware(request: NextRequest) {
  const { pathname, search } = request.nextUrl;
  const isApi = pathname.startsWith("/api/");
  const isOpen = pathname === "/signin" || pathname.startsWith("/api/auth/");
  const settings = authSettings();

  if (!settings) {
    if (isApi) return refuse(NOT_SET_UP, 503);
    if (pathname === "/signin") return NextResponse.next();
    const url = request.nextUrl.clone();
    url.pathname = "/signin";
    url.search = "?message=not-set-up";
    return NextResponse.redirect(url);
  }

  const headers = new Headers(request.headers);
  headers.set("x-ast-path", pathname + search); // always overwritten, so a visitor cannot choose it

  if ((request.method === "GET" || request.method === "HEAD") && isOtherName(request.headers.get("host"), settings.appOrigin)) {
    return NextResponse.rewrite(new URL("/own-address", request.url), { request: { headers } });
  }
  // The checks below look at the address as it is written, so one that writes a letter, a digit or a slash in code is refused.
  if (/%(2[def]|3\d|[46][1-9a-f]|[57][0-9a])/i.test(pathname)) return refuse("There is no such page.", 404);
  if (isApi && isForeign(request, settings.appOrigin)) return refuse(FOREIGN_REQUEST, 403);

  if (!isOpen && !(await readCookie(request.cookies.get(sessionCookie(settings).name)?.value, settings))) {
    if (isApi) return refuse(SIGNED_OUT, 401);
    return NextResponse.redirect(`${settings.appOrigin}/signin?${new URLSearchParams({ callbackUrl: pathname + search })}`);
  }

  // A page is told its workspace by the address only. What the browser asks for says it in the header itself (lib/ask.ts).
  const { workspace, path } = splitWorkspace(pathname);
  if (workspace) {
    if (path.startsWith("/api/") || path.startsWith("/w/")) return refuse("There is no such page.", 404);
    headers.set(WORKSPACE_HEADER, workspace);
    return NextResponse.rewrite(new URL(path + search, request.url), { request: { headers } });
  }
  if (!isApi) headers.delete(WORKSPACE_HEADER);
  return NextResponse.next({ request: { headers } });
}

export const config = {
  // Everything except Next.js internals, the tab icon — and /api/upload. Next.js copies a request body for middleware with
  // a 10 MB limit (middlewareClientMaxBodySize) and TRUNCATES anything larger, so an 18 MB .xlsx reached the backend cut
  // in half ("File is not a zip file") and a big CSV would silently lose rows. The upload route makes the same checks
  // itself (app/api/upload/route.ts).
  matcher: ["/((?!api/upload$|_next/static|_next/image|favicon.ico|icon.svg).*)"],
};
