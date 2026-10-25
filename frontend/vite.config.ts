import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// base "./" : le build (dist/) peut être servi par api_a6.py / api_a2.py ou n'importe quel serveur statique.
export default defineConfig({
  plugins: [react()],
  base: "./",
  server: { port: 5173, host: true },
  build: { chunkSizeWarningLimit: 1200 },
});
