import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// npm run dev: /api -> control_api.py (native: Drone-Control/.venv/bin/python Drone-Control/control_api.py)
export default defineConfig({
  plugins: [react()],
  server: { proxy: { "/api": process.env.CONTROL_API_URL || "http://127.0.0.1:8086" } },
});
