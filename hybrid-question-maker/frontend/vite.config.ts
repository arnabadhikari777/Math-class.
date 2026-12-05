import { defineConfig } from "vitest/config";

export default defineConfig({
  build: { outDir: "dist", sourcemap: false, target: "es2022" },
  server: { port: 5173 },
  test: { environment: "node", include: ["tests/**/*.test.ts"], testTimeout: 180000 },
});
