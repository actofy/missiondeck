import { ALLOWED_HOSTS, DEFAULT_ENGINE_URL } from "@/lib/act";
import { cppUpstream } from "@/lib/cpp";

export const dynamic = "force-dynamic";

const ENGINE_URL = process.env.ENGINE_URL ?? DEFAULT_ENGINE_URL;

type Ctx = { params: Promise<{ path: string[] }> };

const KEEP = ["content-type", "content-disposition", "cache-control", "x-content-type-options", "content-length"];

export async function GET(request: Request, { params }: Ctx) {
  const host = request.headers.get("host");
  if (!host || !ALLOWED_HOSTS.includes(host)) return Response.json({ error: "bad host" }, { status: 403 });
  const { path } = await params;
  const target = cppUpstream(path, new URL(request.url).searchParams);
  if (!target) return Response.json({ error: "Not found" }, { status: 404 });
  try {
    const upstream = await fetch(`${ENGINE_URL}${target}`, {
      headers: { Accept: "*/*" }, cache: "no-store", credentials: "omit",
      signal: AbortSignal.any([request.signal, AbortSignal.timeout(60_000)]),
    });
    const headers = new Headers();
    for (const name of KEEP) {
      const value = upstream.headers.get(name);
      if (value) headers.set(name, value);
    }
    if (!headers.has("content-type")) headers.set("content-type", "application/octet-stream");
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
