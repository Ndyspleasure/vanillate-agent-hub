import {createRemoteJWKSet, jwtVerify} from "jose";
import {StreamableHTTPServerTransport} from "@modelcontextprotocol/sdk/server/streamableHttp.js";
import {
  allowedOrigins,
  authConfig,
  consentScope,
  grantsHubRead,
  metadataUrl,
  resourceUrl,
} from "../lib/config.mjs";
import {makeServer} from "../lib/server.mjs";

const keysets = new Map();
function remoteKeys(url) {
  if (!keysets.has(url.href)) keysets.set(url.href, createRemoteJWKSet(url));
  return keysets.get(url.href);
}

export function handlerFor(env, keys = remoteKeys, upstream = fetch) {
  return async function handler(req, res) {
    res.setHeader("Cache-Control", "private, no-store");
    res.setHeader("X-Content-Type-Options", "nosniff");

    let cfg;
    let resUrl;
    let origins;
    try {
      resUrl = resourceUrl(env);
      origins = allowedOrigins(env);
      cfg = authConfig(env);
    } catch {
      return res.status(503).json({error: "oauth_not_configured"});
    }

    const origin = req.headers.origin;
    if (origin) {
      if (!origins.has(origin)) return res.status(403).end();
      res.setHeader("Access-Control-Allow-Origin", origin);
      res.setHeader("Vary", "Origin");
      res.setHeader("Access-Control-Expose-Headers", "WWW-Authenticate");
    }

    if (req.method === "OPTIONS") {
      res.setHeader("Access-Control-Allow-Methods", "POST, OPTIONS");
      res.setHeader(
        "Access-Control-Allow-Headers",
        "Authorization, Content-Type, Accept, MCP-Protocol-Version",
      );
      return res.status(204).end();
    }

    const meta = metadataUrl(resUrl);
    const reqScope = consentScope(cfg.issuer);
    const challenge = `Bearer resource_metadata="${meta}", scope="${reqScope}"`;
    const token = /^Bearer ([^\s]+)$/i.exec(req.headers.authorization || "")?.[1];
    if (!token) {
      res.setHeader("WWW-Authenticate", challenge);
      return res.status(401).end();
    }

    let payload;
    try {
      ({payload} = await jwtVerify(token, keys(cfg.keys), {
        algorithms: ["RS256", "ES256"],
        issuer: cfg.issuer,
        audience: resUrl,
        requiredClaims: ["exp", "sub", "iat"],
      }));
    } catch {
      res.setHeader("WWW-Authenticate", challenge);
      return res.status(401).end();
    }

    const clientId = payload.client_id ?? payload.azp;
    if (!cfg.subjects.has(payload.sub) || !cfg.clients.has(clientId)) {
      return res.status(403).end();
    }
    if (!grantsHubRead(payload, cfg.issuer)) {
      res.setHeader(
        "WWW-Authenticate",
        `Bearer error="insufficient_scope", resource_metadata="${meta}", scope="${reqScope}"`,
      );
      return res.status(403).end();
    }

    if (req.method !== "POST") {
      res.setHeader("Allow", "POST, OPTIONS");
      return res.status(405).end();
    }

    const server = makeServer(env, upstream);
    const transport = new StreamableHTTPServerTransport({
      sessionIdGenerator: undefined,
      enableJsonResponse: true,
    });
    try {
      await server.connect(transport);
      await transport.handleRequest(req, res, req.body);
    } catch {
      if (!res.headersSent) {
        res.status(500).json({
          jsonrpc: "2.0",
          error: {code: -32603, message: "Internal MCP server error"},
          id: null,
        });
      }
    } finally {
      await Promise.allSettled([transport.close(), server.close()]);
    }
  };
}

export default handlerFor(process.env);
