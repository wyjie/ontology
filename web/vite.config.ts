import path from "path";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

export default defineConfig({
  plugins: [react()],
  resolve: {
    alias: {
      "@": path.resolve(__dirname, "./src"),
    },
  },
  server: {
    port: 5174,
    host: "0.0.0.0",
    proxy: {
      // agent-runtime (:8081) —— SSE 流式对话、画布执行、审批恢复
      "/agent-api": {
        target: process.env.VITE_AGENT_API_TARGET || "http://127.0.0.1:8081",
        changeOrigin: true,
        rewrite: (p) => p.replace(/^\/agent-api/, "/api"),
      },
      // ontology-service (:8080) —— 认证、本体建模、实例图谱、Action、Workflow 配置
      "/api": {
        target: process.env.VITE_SERVICE_API_TARGET || "http://127.0.0.1:8080",
        changeOrigin: true,
      },
    },
  },
  build: {
    rollupOptions: {
      output: {
        manualChunks: {
          "react-vendor": ["react", "react-dom", "react-router-dom", "zustand"],
          "lucide-vendor": ["lucide-react"],
          "xyflow-vendor": ["@xyflow/react"],
          "markdown-vendor": ["react-markdown", "remark-gfm"],
        },
      },
    },
  },
});
