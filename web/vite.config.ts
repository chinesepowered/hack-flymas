import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

export default defineConfig({
  plugins: [react()],
  build: { assetsInlineLimit: 0 }, // the page only loads fonts and pictures from its own address
  server: { proxy: { "/api": "http://localhost:8080", "/auth": "http://localhost:8080" } },
});
