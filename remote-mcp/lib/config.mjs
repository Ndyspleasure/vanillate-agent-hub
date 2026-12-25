export const resource = "https://mcp.vanillate.id/mcp";
export const scope = "hub.read";
export const SERVER_VERSION = "2.0.0";

const CMS_ISSUER = "https://lvfwopnvvqncopvathop.supabase.co/auth/v1";

// CMS advertises OIDC scopes. The API permission is a separate signed token claim.
export function consentScope(issuer) {
  return issuer === CMS_ISSUER ? "openid" : scope;
}

export function grantsHubRead(payload, issuer) {
  if (consentScope(issuer) === "openid") return payload.hub_permission === scope;
  return typeof payload.scope === "string" && payload.scope.split(" ").includes(scope);
}

export const projects = Object.freeze({
  "vanillate-bot": Object.freeze({
    name: "Bot utama · Vanillate.ID",
    credential: "HUB_BOT_READER",
    optional: false,
  }),
  "vanillate-web": Object.freeze({
    name: "Website · vanillate.id",
    credential: "HUB_WEB_READER",
    optional: false,
  }),
  "vanillate-ecosystem": Object.freeze({
    name: "Ekosistem · Vanillate Studio",
    credential: "HUB_ECOSYSTEM_READER",
    optional: true,
  }),
  "vanillate-admin": Object.freeze({
    name: "Main Hub Admin · CMS, Form & Login",
    credential: "HUB_ADMIN_READER",
    optional: true,
  }),
});

export function visibleProjects(env = {}) {
  return Object.entries(projects).filter(
    ([, cfg]) => !cfg.optional || Boolean(env?.[cfg.credential]),
  );
}

export function httpsUrl(value) {
  const url = new URL(value);
  if (url.protocol !== "https:" || url.username || url.password || url.search || url.hash) {
    throw new Error("Expected an HTTPS service URL");
  }
  return url;
}

export function resourceUrl(env = process.env) {
  if (!env?.MCP_RESOURCE_URL) return resource;
  return httpsUrl(env.MCP_RESOURCE_URL).href;
}

export function metadataUrl(res = resource) {
  const parsed = httpsUrl(res);
  const suffix = parsed.pathname === "/" ? "" : parsed.pathname;
  return `${parsed.origin}/.well-known/oauth-protected-resource${suffix}`;
}

function splitList(raw) {
  if (!raw || typeof raw !== "string") return [];
  return raw
    .split(",")
    .map((entry) => entry.trim())
    .filter(Boolean);
}

export function allowedOrigins(env = process.env) {
  const origins = new Set([new URL(resourceUrl(env)).origin]);
  for (const raw of splitList(env?.MCP_ALLOWED_ORIGINS)) {
    const parsed = httpsUrl(raw);
    origins.add(parsed.origin);
  }
  return origins;
}

export function bridgeTimeoutMs(env = process.env) {
  const parsed = Number.parseInt(env?.HUB_BRIDGE_TIMEOUT_MS ?? "", 10);
  if (!Number.isFinite(parsed)) return 8000;
  return Math.max(1000, Math.min(25000, parsed));
}

export function authConfig(env) {
  httpsUrl(env.MCP_OAUTH_ISSUER);
  const keys = httpsUrl(env.MCP_OAUTH_JWKS);
  const subjects = new Set(splitList(env.MCP_ALLOWED_SUBJECT));
  const clients = new Set([
    ...splitList(env.MCP_CLAUDE_CLIENT_ID),
    ...splitList(env.MCP_ALLOWED_CLIENT_IDS),
  ]);
  if (subjects.size === 0 || clients.size === 0) {
    throw new Error("OAuth setup incomplete");
  }
  const [subject] = subjects;
  const [client] = clients;
  return {
    issuer: env.MCP_OAUTH_ISSUER,
    keys,
    subject,
    subjects,
    client,
    clients,
  };
}
