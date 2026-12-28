import { NextResponse, type NextRequest } from "next/server";

/**
 * The Content-Security-Policy. It needs a new nonce for every page, because Next.js puts scripts of
 * its own into the HTML. So it is made here and not in next.config.ts.
 */
export function proxy(request: NextRequest) {
  const nonce = btoa(String.fromCharCode(...crypto.getRandomValues(new Uint8Array(16))));
  const api = new URL(process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000").origin;
  // Only the development server needs eval, for its error messages.
  const dev = process.env.NODE_ENV === "development" ? " 'unsafe-eval'" : "";
  const policy = [
    "default-src 'self'",
    `script-src 'self' 'nonce-${nonce}' 'strict-dynamic'${dev}`,
    "style-src 'self'",
    "img-src 'self' data:",
    `connect-src 'self' ${api}`,
    "object-src 'none'",
    "base-uri 'self'",
    "form-action 'self'",
    "frame-ancestors 'none'",
  ].join("; ");
  const headers = new Headers(request.headers);
  headers.set("x-nonce", nonce);
  // Next.js reads the nonce for its scripts from this.
  headers.set("Content-Security-Policy", policy);
  const response = NextResponse.next({ request: { headers } });
  response.headers.set("Content-Security-Policy", policy);
  return response;
}

/** Pages only. Files under _next/static are never shown as a document. */
export const config = { matcher: ["/((?!_next/static|_next/image|icon.svg).*)"] };
