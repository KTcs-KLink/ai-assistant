import { defineConfig, mergeConfig } from "vite";
import base from "./vite.config.ts";

const integrated = "http://127.0.0.1:8890";

export default mergeConfig(base, defineConfig({
  server: {
    host: "127.0.0.1",
    port: 8891,
    strictPort: true,
    proxy: {
      "/api": { target: integrated, changeOrigin: true, headers: { origin: integrated }, timeout: 570000, proxyTimeout: 570000 },
      "/leave-calculator": { target: integrated, changeOrigin: true },
      "/work-allowance": { target: integrated, changeOrigin: true },
    },
  },
}));
