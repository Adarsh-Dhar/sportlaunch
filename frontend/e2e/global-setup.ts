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

export default function globalSetup() {
  const root = path.resolve(__dirname, "..", "..");
  const python = path.join(root, ".venv", "bin", "python");
  execSync(`${python} frontend/e2e/seed_e2e.py`, {
    cwd: root,
    env: repoEnv(),
    stdio: "inherit",
  });
}
