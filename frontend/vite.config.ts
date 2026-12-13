import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import { fileURLToPath } from "node:url";

export default defineConfig({
  // Relative asset URLs also work when the app is mounted under a path prefix.
  base: "./",
  plugins: [react()],
  resolve: {
    preserveSymlinks: true,
    alias: {
      "@": fileURLToPath(new URL("./src", import.meta.url)),
    },
  },
  build: {
    outDir: "dist",
    emptyOutDir: true,
    assetsDir: "assets",
    rollupOptions: {
      output: {
        manualChunks(id) {
          if (id.includes("/node_modules/gsap/") || id.includes("/node_modules/@gsap/")) return "animation";
          if (id.includes("/node_modules/react") || id.includes("/node_modules/scheduler/")) return "react-vendor";
        },
      },
    },
  },
});
