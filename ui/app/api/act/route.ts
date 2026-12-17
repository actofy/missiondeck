import { readFile } from "node:fs/promises";
import { DEFAULT_ENGINE_URL, handleAct } from "@/lib/act";

export const dynamic = "force-dynamic";

const ENGINE_URL = process.env.ENGINE_URL ?? DEFAULT_ENGINE_URL;
// The engine's token file: set ENGINE_TOKEN_FILE, or it is found beside this folder (run from ui/) or in ./data.
const TOKEN_FILES = process.env.ENGINE_TOKEN_FILE ? [process.env.ENGINE_TOKEN_FILE] : ["../data/web.token", "data/web.token"];

async function readToken(): Promise<string> {
  for (const file of TOKEN_FILES) {
    try {
      return (await readFile(file, "utf8")).trim();
    } catch {
      // try the next place
    }
  }
  throw new Error("no token file");
}

export const POST = (request: Request) => handleAct(request, { engineUrl: ENGINE_URL, fetchEngine: fetch, readToken });
