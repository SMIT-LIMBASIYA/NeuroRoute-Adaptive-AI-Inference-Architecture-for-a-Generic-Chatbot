// Vercel build for the static frontend (no dependencies, plain Node).
// Copies the page into dist/ and writes dist/config.js from the NEUROROUTE_API_URL setting, so the
// page sends its requests to the API on EC2, e.g. NEUROROUTE_API_URL=https://api.yourdomain.com
import { cpSync, mkdirSync, rmSync, writeFileSync } from "node:fs";

const api = String(process.env.NEUROROUTE_API_URL || "").trim().replace(/\/+$/, "");
// https only; http is accepted for localhost so the split setup can be tried on a laptop.
if (!/^(https:\/\/[^/\s]+|http:\/\/(localhost|127\.0\.0\.1)(:\d+)?)$/.test(api)) {
  console.error("Set NEUROROUTE_API_URL in Vercel (Settings > Environment Variables) to the API's address, "
    + `like https://api.yourdomain.com (https, no path). Got: "${api}"`);
  process.exit(1);
}

rmSync("dist", { recursive: true, force: true });
mkdirSync("dist");
for (const entry of ["index.html", "css", "js"]) cpSync(entry, `dist/${entry}`, { recursive: true });
writeFileSync("dist/config.js",
  `// Written by vercel-build.mjs from NEUROROUTE_API_URL.\nwindow.NEUROROUTE_API = ${JSON.stringify(api)};\n`);
console.log(`Frontend built for API ${api}`);
