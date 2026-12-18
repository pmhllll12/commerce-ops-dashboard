import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  // API_TARGET 으로 백엔드 주소를 바꿀 수 있음 (기본 8000)
  // ALLOWED_HOSTS 로 외부 공개 주소를 허용할 수 있음 (쉼표 구분, 예: myhost.example.ts.net). 비우면 localhost 만
  server: {
    port: 5173,
    proxy: { "/api": process.env.API_TARGET || "http://localhost:8000" },
    allowedHosts: (process.env.ALLOWED_HOSTS || "").split(",").map((h) => h.trim()).filter(Boolean),
  },
});
