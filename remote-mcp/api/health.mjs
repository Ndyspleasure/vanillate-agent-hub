import {
  SERVER_VERSION,
  authConfig,
  httpsUrl,
  visibleProjects,
} from "../lib/config.mjs";

export function handlerFor(env) {
  return function handler(req, res) {
    res.setHeader("Cache-Control", "no-store");
    res.setHeader("X-Content-Type-Options", "nosniff");
    if (req.method !== "GET" && req.method !== "HEAD") {
      res.setHeader("Allow", "GET, HEAD");
      return res.status(405).end();
    }
    let oauthConfigured = false;
    try {
      authConfig(env);
      oauthConfigured = true;
    } catch {
      oauthConfigured = false;
    }
    let bridgeConfigured = false;
    try {
      const origin = httpsUrl(env?.HUB_BRIDGE_ORIGIN);
      bridgeConfigured = origin.pathname === "/";
    } catch {
      bridgeConfigured = false;
    }
    const configuredProjects = visibleProjects(env)
      .filter(([, cfg]) => Boolean(env?.[cfg.credential]))
      .map(([id]) => id);
    if (req.method === "HEAD") return res.status(200).end();
    return res.status(200).json({
      status: "ok",
      service: "vanillate-remote-mcp",
      version: SERVER_VERSION,
      oauth_configured: oauthConfigured,
      bridge_configured: bridgeConfigured,
      configured_projects: configuredProjects,
    });
  };
}

export default handlerFor(process.env);
