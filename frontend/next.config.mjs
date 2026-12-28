/** API calls go to /api/* and are proxied to the FastAPI backend, so the
 * browser never needs CORS or the backend URL, and the Supabase session token
 * travels as a normal Authorization header. On Vercel set BACKEND_URL to the
 * backend project's URL (e.g. https://ledger-api.vercel.app). */
const backend = (process.env.BACKEND_URL || "http://127.0.0.1:8000").replace(/\/$/, "");

export default {
  // A second build (CI, or next to a running `next dev`) can use its own output folder: NEXT_DIST_DIR=.next-ci.
  // Keep it RELATIVE. tsconfig.json already includes .next-ci/types, so the build leaves it alone; Next does
  // regenerate next-env.d.ts (gitignored) to point at the folder used.
  distDir: process.env.NEXT_DIST_DIR || ".next",
  poweredByHeader: false,
  // the content security policy itself is set per request, in middleware.ts
  async headers() {
    return [{ source: "/:path*", headers: [
      { key: "X-Frame-Options", value: "DENY" },
      { key: "X-Content-Type-Options", value: "nosniff" },
      { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
      { key: "Permissions-Policy", value: "camera=(), microphone=(), geolocation=(), payment=(), usb=()" },
      { key: "Cross-Origin-Opener-Policy", value: "same-origin" },
    ] }];
  },
  async rewrites() {
    return [{ source: "/api/:path*", destination: `${backend}/api/:path*` }];
  },
};
