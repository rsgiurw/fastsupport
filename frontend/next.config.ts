import type { NextConfig } from "next";

const backend = process.env.INTERNAL_API_URL || "http://localhost:8000";

const nextConfig: NextConfig = {
  output: "standalone",
  distDir: process.env.NEXT_DIST_DIR || ".next",
  devIndicators: false,
  // 同源代理：浏览器始终请求 /api/v1（相对路径），由 Next 转发到后端。
  // 本地、局域网与公网隧道访问均可用，且 Cookie/CSRF 保持同域。
  async rewrites() {
    return [{ source: "/api/v1/:path*", destination: `${backend}/api/v1/:path*` }];
  },
};

export default nextConfig;
