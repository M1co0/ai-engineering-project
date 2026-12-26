import fs from "node:fs";
import path from "node:path";

// The dashboard reads the committed digest JSON that the Python digest step writes.
// The path is relative to the dashboard folder, so the page renders at build time.
export function loadDigest() {
  const file = path.join(process.cwd(), "..", "data", "digest", "digest.json");
  return JSON.parse(fs.readFileSync(file, "utf8"));
}

export function freshnessHours(digest) {
  const published = new Date(`${digest.week_end}T00:00:00Z`).getTime();
  const updated = new Date(digest.generated_at).getTime();
  return Math.round(((updated - published) / 3600000) * 100) / 100;
}
