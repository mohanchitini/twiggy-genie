import type { NextConfig } from "next";

const BACKEND_ORIGIN = (
  process.env.BACKEND_PROXY_URL ||
  process.env.NEXT_PUBLIC_API_URL ||
  "https://twiggy-genie-api-ai57.onrender.com"
).replace(/\/+$/, "");

const nextConfig: NextConfig = {
  reactStrictMode: true,
  async rewrites() {
    return [
      { source: "/mcp", destination: `${BACKEND_ORIGIN}/mcp` },
      { source: "/api/eval/token", destination: `${BACKEND_ORIGIN}/api/eval/token` },
      { source: "/health", destination: `${BACKEND_ORIGIN}/health` },
    ];
  },
};

export default nextConfig;
