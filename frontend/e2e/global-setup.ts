import { execSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";

function repoEnv(): NodeJS.ProcessEnv {
  const env = { ...process.env };
  const envFile = path.resolve(__dirname, "..", "..", ".env");
  if (fs.existsSync(envFile)) {
    for (const line of fs.readFileSync(envFile, "utf8").split("\n")) {
      const m = line.match(/^\s*([A-Z0-9_]+)\s*=\s*(.*)\s*$/);
      if (m && env[m[1]] === undefined) env[m[1]] = m[2].replace(/^["']|["']$/g, "");
    }
  }
  return env;
}

const PROGRAMME_ROUTES = [
  "overview", "matchday", "agents", "tasks", "approvals", "activity",
  "community", "sponsorship", "participants", "venues", "workforce",
  "tournament", "finance", "procurement", "safety", "operations",
  "disruptions", "rehearsal", "communications", "reports", "evidence",
  "portal", "settings",
];

/**
 * Warm every programme route once so Next dev compiles the bundles before
 * tests run — cold compiles (~5s each on slow filesystems) otherwise blow
 * the per-test timeouts and make the suite flaky.
 */
async function warmRoutes(baseURL: string) {
  const pid = "warmup";
  await Promise.all(
    PROGRAMME_ROUTES.map((r) =>
      fetch(`${baseURL}/programmes/${pid}/${r}`).catch(() => {}),
    ),
  );
  // Let compiles settle, then hit each route serially to finish any
  // still-in-flight compilation.
  await new Promise((r) => setTimeout(r, 2000));
  for (const r of PROGRAMME_ROUTES) {
    await fetch(`${baseURL}/programmes/${pid}/${r}`).catch(() => {});
  }
}

export default async function globalSetup() {
  const root = path.resolve(__dirname, "..", "..");
  const python = path.join(root, ".venv", "bin", "python");
  execSync(`${python} frontend/e2e/seed_e2e.py`, {
    cwd: root,
    env: repoEnv(),
    stdio: "inherit",
  });
  const baseURL = process.env.E2E_BASE_URL ?? "http://localhost:3100";
  await warmRoutes(baseURL);
}
