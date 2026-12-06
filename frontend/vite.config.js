import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  // API_TARGET 으로 백엔드 주소를 바꿀 수 있음 (기본 8000)
  server: { port: 5173, proxy: { "/api": process.env.API_TARGET || "http://localhost:8000" } },
});
