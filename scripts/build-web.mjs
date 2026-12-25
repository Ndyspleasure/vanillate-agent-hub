// Packages ONLY the public shell assets (index.html, style.css, app.js) into dist/
// for Vercel frontend deployment. Catalog JSONs and Python backend code are excluded
// from public static hosting and served exclusively via authenticated /api/hub-data.
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const srcDir = path.join(root, "hub", "web");
const outDir = path.join(root, "dist");

fs.rmSync(outDir, { recursive: true, force: true });
fs.mkdirSync(outDir, { recursive: true });

for (const file of ["index.html", "style.css", "app.js"]) {
  fs.copyFileSync(path.join(srcDir, file), path.join(outDir, file));
}

fs.writeFileSync(
  path.join(outDir, "robots.txt"),
  "User-agent: *\nDisallow: /\n",
  "utf8"
);

console.log("Built Main Hub Admin shell into dist/ (catalog JSONs kept server-only).");
