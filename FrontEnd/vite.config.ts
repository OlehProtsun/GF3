import { defineConfig } from "vitest/config";
import react from "@vitejs/plugin-react";
import path from "node:path";
import { realpathSync } from "node:fs";
import svgr from "vite-plugin-svgr";

// Vite and esbuild must resolve paths from the same directory through Windows junctions.
const workingDirectory = process.cwd();
const projectRoot = realpathSync(workingDirectory);
if (process.platform === "win32" && projectRoot !== workingDirectory) { process.chdir(projectRoot); }
const buildId = process.env.GF3_BUILD_ID?.trim() || new Date().toISOString();

export default defineConfig({
  root: projectRoot,
  define: { __GF3_BUILD_ID__: JSON.stringify(buildId) },
  esbuild: { legalComments: "inline" },
  plugins: [react(), svgr(), {
    name: "gf3-release",
    generateBundle() {
      this.emitFile({ type: "asset", fileName: "version.json", source: JSON.stringify({ buildId }) });
    },
  }],
  build: {
    rollupOptions: {
      input: {
        app: path.resolve(projectRoot, "index.html"),
        promo: path.resolve(projectRoot, "promo.html"),
      },
    },
  },
  resolve: {
    dedupe: ["react", "react-dom"],
    alias: {
      "@app": path.resolve(projectRoot, "src/app"),
      "@pages": path.resolve(projectRoot, "src/pages"),
      "@features": path.resolve(projectRoot, "src/features"),
      "@entities": path.resolve(projectRoot, "src/entities"),
      "@shared": path.resolve(projectRoot, "src/shared"),
      "@tanstack/react-query": path.resolve(projectRoot, "src/shared/lib/tanstack/react-query.tsx"),
      "@tanstack/react-query-devtools": path.resolve(projectRoot, "src/shared/lib/tanstack/react-query-devtools.tsx"),
      "react-router-dom": path.resolve(projectRoot, "src/shared/lib/react-router-dom.tsx"),
    },
  },
  server: {
    host: "localhost",
    port: 5173,
    strictPort: true,
    proxy: process.env.GF3_E2E_NO_PROXY === "1" ? undefined : {
      "/api": {
        target: "https://localhost:54294",
        changeOrigin: true,
        secure: false,
        ws: true,
      },
    },
  },
  test: {
    environment: "jsdom",
    setupFiles: path.resolve(projectRoot, "src/test/setup.ts"),
    exclude: ["e2e/**", "node_modules/**", "dist/**"],
  },
});
