import type { NextConfig } from "next";

const config: NextConfig = {
  // Dev only: the container sandbox (ops/container) starts `next dev` on 0.0.0.0, and the browser opens it as 127.0.0.1.
  allowedDevOrigins: ["127.0.0.1"],
};

export default config;
