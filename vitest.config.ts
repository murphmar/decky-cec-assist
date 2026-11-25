import { defineConfig } from "vitest/config";

export default defineConfig({
  test: {
    include: ["tests/frontend/**/*.test.ts"],
    coverage: {
      // The decisions live in the Python backend (tests/backend). Here: the
      // Steam adapter and the panel's text; the panel itself (index.tsx) and
      // wiring (host.ts) are checked on hardware.
      include: ["src/view.ts", "src/steam.ts"],
      thresholds: { lines: 95, branches: 95, functions: 100, statements: 95 },
    },
  },
});
