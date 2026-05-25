import { defineConfig, loadEnv } from "vite";
import react from "@vitejs/plugin-react";
import path from "path";

// https://vitejs.dev/config/
export default defineConfig(({ mode }) => {
  // Load env file based on mode (production, development, etc.)
  const env = loadEnv(mode, process.cwd(), '');

  return {
    plugins: [react()],
    build: {
      outDir: path.resolve(__dirname, "../backend/web"),
      emptyOutDir: true,
    },
    // Define env variables for client-side usage
    define: {
      'import.meta.env.VITE_MSAL_CLIENT_ID': JSON.stringify(env.VITE_MSAL_CLIENT_ID),
      'import.meta.env.VITE_MSAL_AUTHORITY': JSON.stringify(env.VITE_MSAL_AUTHORITY),
      'import.meta.env.VITE_MSAL_REDIRECT_URI': JSON.stringify(env.VITE_MSAL_REDIRECT_URI),
      'import.meta.env.VITE_BACKEND_URL': JSON.stringify(env.VITE_BACKEND_URL),
    }
  };
});