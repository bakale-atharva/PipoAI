import "server-only";
import { get, put } from "@vercel/blob";
import { mkdir, readFile, writeFile } from "node:fs/promises";
import path from "node:path";

// Where the memory graph lives: a PRIVATE Vercel Blob store in production (BLOB_READ_WRITE_TOKEN,
// set when a Blob store is connected to the Vercel project). In local development without a token
// it falls back to brain/.data/, which git ignores. Never public: reads go through owner-checked
// server code only.
const useBlob = Boolean(process.env.BLOB_READ_WRITE_TOKEN);
const LOCAL_DIR = path.join(process.cwd(), ".data");

export function storeKind(): "blob" | "local" {
  return useBlob ? "blob" : "local";
}

export async function putJson(name: string, value: unknown): Promise<void> {
  const body = JSON.stringify(value);
  if (useBlob) {
    await put(`brain/${name}`, body, {
      access: "private",
      allowOverwrite: true,
      addRandomSuffix: false,
      contentType: "application/json",
      cacheControlMaxAge: 60,
    });
    return;
  }
  if (process.env.NODE_ENV === "production") throw new Error("BLOB_READ_WRITE_TOKEN is not set");
  await mkdir(LOCAL_DIR, { recursive: true });
  await writeFile(path.join(LOCAL_DIR, name), body, "utf8");
}

export async function getJson<T>(name: string): Promise<T | null> {
  try {
    if (useBlob) {
      const res = await get(`brain/${name}`, { access: "private", useCache: false });
      if (!res) return null;
      return JSON.parse(await new Response(res.stream).text()) as T;
    }
    return JSON.parse(await readFile(path.join(LOCAL_DIR, name), "utf8")) as T;
  } catch {
    return null; // not uploaded yet
  }
}
