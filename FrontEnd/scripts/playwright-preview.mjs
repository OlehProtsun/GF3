import { build, preview } from "vite";
import { resolve } from "node:path";
import { readFile } from "node:fs/promises";

const root = process.cwd();
const port = Number(process.argv[2]);
const buildOnly = process.argv[2] === "--build";
const prebuilt = process.env.GF3_E2E_PREBUILT === "1";
if (!buildOnly && (!Number.isInteger(port) || port < 1024 || port > 65535)) {
  throw new Error("A valid loopback test port is required.");
}
const outDir = resolve(root, buildOnly || prebuilt
  ? "../GF3.Tests/TestResults/browser-frontend"
  : `../GF3.Tests/TestResults/playwright-preview/${port}`);
if (prebuilt && !buildOnly) {
  const metadata = JSON.parse(await readFile(resolve(outDir, "version.json"), "utf8"));
  if (!process.env.GF3_BUILD_ID || metadata.buildId !== process.env.GF3_BUILD_ID) {
    throw new Error("Browser frontend artifact differs from the expected build.");
  }
} else await build({
  configFile: resolve(root, "vite.config.ts"),
  build: {
    outDir,
    emptyOutDir: true,
    rollupOptions: {
      input: {
        app: resolve(root, "index.html"),
        promo: resolve(root, "promo.html"),
        viewportFixture: resolve(root, "e2e/fixtures/viewport.html"),
      },
    },
  },
});

if (!buildOnly) await preview({
  configFile: false,
  build: { outDir },
  preview: { host: "127.0.0.1", port, strictPort: true },
});
