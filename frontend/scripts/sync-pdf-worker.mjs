import { createHash } from "node:crypto";
import { copyFileSync, existsSync, mkdirSync, readFileSync, statSync } from "node:fs";
import { createRequire } from "node:module";
import path from "node:path";
import { fileURLToPath } from "node:url";

const require = createRequire(import.meta.url);
const scriptDir = path.dirname(fileURLToPath(import.meta.url));
const projectRoot = path.resolve(scriptDir, "..");
const publicDir = path.join(projectRoot, "public");
const destPath = path.join(publicDir, "pdf.worker.min.mjs");
const isCheckOnly = process.argv.includes("--check");

function sha256(filePath) {
  return createHash("sha256").update(readFileSync(filePath)).digest("hex");
}

function main() {
  const reactPdfPkgPath = require.resolve("react-pdf/package.json");
  const reactPdfPkg = JSON.parse(readFileSync(reactPdfPkgPath, "utf8"));
  const expectedPdfjsVersion = reactPdfPkg.dependencies?.["pdfjs-dist"];

  if (typeof expectedPdfjsVersion !== "string" || expectedPdfjsVersion.length === 0) {
    console.error("ERROR: Could not read pinned pdfjs-dist version from react-pdf/package.json.");
    process.exit(1);
  }

  const reactPdfRequire = createRequire(reactPdfPkgPath);
  const pdfjsPkgPath = reactPdfRequire.resolve("pdfjs-dist/package.json");
  const pdfjsPkg = JSON.parse(readFileSync(pdfjsPkgPath, "utf8"));
  const installedPdfjsVersion = pdfjsPkg.version;

  if (installedPdfjsVersion !== expectedPdfjsVersion) {
    console.error(
      `ERROR: pdfjs-dist version mismatch — react-pdf@${reactPdfPkg.version} pins ` +
        `${expectedPdfjsVersion}, but resolved pdfjs-dist is ${installedPdfjsVersion}.`,
    );
    process.exit(1);
  }

  const pdfjsDir = path.dirname(pdfjsPkgPath);
  const candidateWorkers = [
    path.join(pdfjsDir, "build", "pdf.worker.min.mjs"),
    path.join(pdfjsDir, "legacy", "build", "pdf.worker.min.mjs"),
  ];
  const srcPath = candidateWorkers.find((candidate) => existsSync(candidate));

  if (!srcPath) {
    console.error(
      `ERROR: Could not locate pdf.worker.min.mjs inside pdfjs-dist@${installedPdfjsVersion} (${pdfjsDir}).`,
    );
    process.exit(1);
  }

  const srcHash = sha256(srcPath);
  const srcBytes = statSync(srcPath).size;

  if (isCheckOnly) {
    if (!existsSync(destPath)) {
      console.error(`ERROR: Missing ${destPath}. Run "node scripts/sync-pdf-worker.mjs".`);
      process.exit(1);
    }
    const destHash = sha256(destPath);
    if (destHash !== srcHash) {
      console.error(
        `ERROR: ${destPath} SHA-256 mismatch against pdfjs-dist@${installedPdfjsVersion} ` +
          `(expected ${srcHash}, got ${destHash}).`,
      );
      process.exit(1);
    }
    console.log(
      `OK: public/pdf.worker.min.mjs matches react-pdf@${reactPdfPkg.version} / ` +
        `pdfjs-dist@${installedPdfjsVersion} (${srcBytes} bytes, sha256=${srcHash.slice(0, 12)}).`,
    );
    return;
  }

  mkdirSync(publicDir, { recursive: true });
  copyFileSync(srcPath, destPath);
  const destHash = sha256(destPath);

  if (destHash !== srcHash) {
    console.error("ERROR: Copied pdf.worker.min.mjs failed SHA-256 verification.");
    process.exit(1);
  }

  console.log(
    `OK: Synced public/pdf.worker.min.mjs from pdfjs-dist@${installedPdfjsVersion} ` +
      `(pinned by react-pdf@${reactPdfPkg.version}, ${srcBytes} bytes, sha256=${srcHash.slice(0, 12)}).`,
  );
}

main();
