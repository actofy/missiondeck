// Read-only proxy to the engine: GET only, no cookies, no credentials. The browser never talks to the engine itself.
import { ALLOWED_HOSTS, DEFAULT_ENGINE_URL } from "@/lib/act";
import { engineUpstream } from "@/lib/engineRead";

export const dynamic = "force-dynamic";

const ENGINE_URL = process.env.ENGINE_URL ?? DEFAULT_ENGINE_URL;

type Ctx = { params: Promise<{ path: string[] }> };

export async function GET(request: Request, { params }: Ctx) {
  // R43: a page under another hostname (DNS rebinding) must not read the screens. Same host list as the action route.
  const host = request.headers.get("host");
  if (!host || !ALLOWED_HOSTS.includes(host)) return Response.json({ error: "bad host" }, { status: 403 });
  const { path } = await params;
  const url = engineUpstream(ENGINE_URL, path, new URL(request.url).search);
  if (!url) return Response.json({ error: "bad path" }, { status: 400 });
  const isStream = path.join("/") === "stream";
  try {
    // request.signal aborts the engine request when the browser goes away, which ends the stream upstream too.
    // The prompt resolver can spend up to 20 seconds checking Langfuse before reading a local copy.
    const budget = path.join("/") === "prompts/preview" ? 25_000 : 10_000;
    const signal = isStream ? request.signal : AbortSignal.any([request.signal, AbortSignal.timeout(budget)]);
    const upstream = await fetch(url, { headers: { Accept: isStream ? "text/event-stream" : "application/json" }, cache: "no-store", credentials: "omit", signal });
    const headers = new Headers({ "Content-Type": upstream.headers.get("Content-Type") ?? "application/json", "Cache-Control": "no-cache, no-transform" });
    if (isStream) headers.set("X-Accel-Buffering", "no");
    return new Response(upstream.body, { status: upstream.status, headers });
  } catch {
    return Response.json({ error: "engine unreachable" }, { status: 502 });
  }
}

function notAllowed() {
  return new Response("Read only: GET is the only method.", { status: 405, headers: { Allow: "GET" } });
}

export const POST = notAllowed;
export const PUT = notAllowed;
export const PATCH = notAllowed;
export const DELETE = notAllowed;
