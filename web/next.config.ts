import type { NextConfig } from "next";

const apiOrigin = process.env.FIDELPDF_API_ORIGIN || "http://127.0.0.1:8000";

const nextConfig: NextConfig = {
  ...(process.env.NEXT_STANDALONE === "1" ? { output: "standalone" as const } : {}),
  images: {
    unoptimized: true,
  },
  experimental: {
    middlewareClientMaxBodySize: "200mb",
  },
  async redirects() {
    return [
      {
        source: "/translate-bank-statement-pdf",
        destination: "/translate-bank-statement",
        statusCode: 301,
      },
      {
        source: "/en/translate-bank-statement-pdf",
        destination: "/translate-bank-statement",
        statusCode: 301,
      },
      {
        source: "/:locale(zh|ja|de)/translate-bank-statement-pdf",
        destination: "/:locale/translate-bank-statement",
        statusCode: 301,
      },
    ];
  },
  async rewrites() {
    return {
      beforeFiles: [],
      afterFiles: [],
      fallback: [
        {
          source: "/api/v1/:path*",
          destination: `${apiOrigin}/api/v1/:path*`,
        },
      ],
    };
  },
};

export default nextConfig;
