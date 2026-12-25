import { spawn } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import process from "node:process";

const frontendDir = path.resolve(import.meta.dirname, "..");
const standaloneDir = path.join(frontendDir, ".next", "standalone");
const standaloneServer = path.join(standaloneDir, "server.js");
const sourcePublic = path.join(frontendDir, "public");
const targetPublic = path.join(standaloneDir, "public");
const sourceStatic = path.join(frontendDir, ".next", "static");
const targetStatic = path.join(standaloneDir, ".next", "static");

if (!fs.existsSync(standaloneServer)) {
  console.error(
    `Missing ${standaloneServer}. Run "npm run build" before running Playwright standalone tests.`,
  );
  process.exit(1);
}

if (fs.existsSync(sourcePublic)) {
  fs.cpSync(sourcePublic, targetPublic, { recursive: true, force: true });
}
if (fs.existsSync(sourceStatic)) {
  fs.mkdirSync(path.dirname(targetStatic), { recursive: true });
  fs.cpSync(sourceStatic, targetStatic, { recursive: true, force: true });
}

const port = process.env.PLAYWRIGHT_PORT ?? "3100";
const apiBaseUrl = process.env.NEXT_PUBLIC_API_BASE_URL ?? "";

const child = spawn(process.execPath, [standaloneServer], {
  cwd: standaloneDir,
  stdio: "inherit",
  env: {
    ...process.env,
    NODE_ENV: "production",
    HOSTNAME: "127.0.0.1",
    PORT: port,
    NEXT_PUBLIC_API_BASE_URL: apiBaseUrl,
  },
});

function terminateChild() {
  if (!child.killed && child.exitCode === null) {
    child.kill("SIGTERM");
  }
}

process.on("SIGINT", () => {
  terminateChild();
  process.exit(130);
});
process.on("SIGTERM", () => {
  terminateChild();
  process.exit(143);
});
process.on("exit", terminateChild);

child.on("exit", (code, signal) => {
  if (signal) {
    process.kill(process.pid, signal);
    return;
  }
  process.exit(code ?? 0);
});
