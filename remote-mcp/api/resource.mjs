import {authConfig, consentScope, resourceUrl} from "../lib/config.mjs";

export function handlerFor(env) {
  return function handler(req, res) {
    res.setHeader("Cache-Control", "no-store");
    res.setHeader("X-Content-Type-Options", "nosniff");
    res.setHeader("Access-Control-Allow-Origin", "*");
    res.setHeader("Access-Control-Allow-Methods", "GET, HEAD, OPTIONS");
    res.setHeader(
      "Access-Control-Allow-Headers",
      "Authorization, Content-Type, MCP-Protocol-Version",
    );

    if (req.method === "OPTIONS") return res.status(204).end();
    if (req.method !== "GET" && req.method !== "HEAD") {
      res.setHeader("Allow", "GET, HEAD, OPTIONS");
      return res.status(405).end();
    }
    try {
      const {issuer} = authConfig(env);
      const resUrl = resourceUrl(env);
      if (req.method === "HEAD") return res.status(200).end();
      return res.status(200).json({
        resource: resUrl,
        resource_name: "Vanillate Agent Hub",
        authorization_servers: [issuer],
        scopes_supported: [consentScope(issuer)],
        bearer_methods_supported: ["header"],
      });
    } catch {
      return res.status(503).json({error: "oauth_not_configured"});
    }
  };
}

export default handlerFor(process.env);
