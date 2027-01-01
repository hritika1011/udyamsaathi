// scripts/phone_demo.py has one public address for the page and the bot, so it sets
// BOT_PROXY_URL to pass the bot's public paths on (never /dev or /cron).
const bot = process.env.BOT_PROXY_URL;

/** @type {import('next').NextConfig} */
const nextConfig = {
  reactStrictMode: true,
  poweredByHeader: false,
  rewrites: async () =>
    bot
      ? ["/webhook", "/health", "/api/:path*"].map((source) => ({
          source,
          destination: bot + source,
        }))
      : [],
};

export default nextConfig;
