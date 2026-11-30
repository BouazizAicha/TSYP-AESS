/** @type {import('next').NextConfig} */
const nextConfig = {
  // Export statique : le dashboard est servi par le serveur NestJS, hors ligne, sans serveur Next.js
  output: 'export',
  reactStrictMode: true,
  images: { unoptimized: true },
};

export default nextConfig;
