/**
 * The dashboard is a static site: next build writes plain HTML, CSS and JS to
 * dashboard/out. GitHub Pages serves it, so the page reads the committed digest
 * JSON at build time and needs no server.
 *
 * Set NEXT_PUBLIC_BASE_PATH=/ai-engineering-project for a project Pages site.
 * @type {import('next').NextConfig}
 */
const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? "";

const nextConfig = {
  reactStrictMode: true,
  output: "export",
  basePath,
  images: { unoptimized: true },
};

export default nextConfig;
