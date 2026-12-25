import crypto from "node:crypto";

const SECURE_COOKIE = "__Host-vanillate_hub";
const LOCAL_COOKIE = "vanillate_hub";
const DEFAULT_TTL_SEC = 12 * 3600;
const REMEMBER_TTL_SEC = 7 * 86400;

export function isLocalRequest(req) {
  const host = String(req.headers?.host || "").split(":")[0].toLowerCase();
  return host === "localhost" || host === "127.0.0.1" || host === "::1";
}

export function cookieNameFor(req) {
  const proto = String(req.headers?.["x-forwarded-proto"] || "").split(",")[0].trim();
  const secure = proto === "https" || (!proto && !isLocalRequest(req));
  return secure ? SECURE_COOKIE : LOCAL_COOKIE;
}

export function applyApiHeaders(res) {
  res.setHeader("Cache-Control", "private, no-store");
  res.setHeader("X-Content-Type-Options", "nosniff");
  res.setHeader("Referrer-Policy", "no-referrer");
  res.setHeader("X-Robots-Tag", "noindex, nofollow");
  res.setHeader("Vary", "Sec-Fetch-Dest, Sec-Fetch-Mode, Sec-Fetch-Site, Origin");
}

export function enforceFetchIsolation(req, res) {
  const site = req.headers?.["sec-fetch-site"];
  if (site && site !== "same-origin" && site !== "none") {
    res.status(403).json({ error: "Permintaan lintas situs ditolak." });
    return false;
  }
  if (req.method !== "GET" && req.method !== "HEAD") {
    const origin = req.headers?.origin;
    const host = req.headers?.host;
    if (origin && host) {
      let parsed;
      try {
        parsed = new URL(origin);
      } catch {
        res.status(403).json({ error: "Origin tidak valid." });
        return false;
      }
      if (parsed.host.toLowerCase() !== String(host).toLowerCase()) {
        res.status(403).json({ error: "Origin tidak cocok." });
        return false;
      }
    }
  }
  return true;
}

export function allowedRoles(env = process.env) {
  const raw = env.HUB_ALLOWED_ADMIN_ROLES || "owner,admin";
  return new Set(
    String(raw)
      .split(",")
      .map((r) => r.trim().toLowerCase())
      .filter(Boolean)
  );
}

function getSecret(env = process.env) {
  const secret = env.HUB_SESSION_SECRET;
  if (!secret || typeof secret !== "string" || secret.length < 32) {
    throw new Error("HUB_SESSION_SECRET belum dikonfigurasi (minimal 32 karakter).");
  }
  return secret;
}

function signPayload(encodedPayload, secret) {
  return crypto.createHmac("sha256", secret).update(encodedPayload).digest("base64url");
}

export function issueSessionToken(user, { remember = false, env = process.env, nowSec = Math.floor(Date.now() / 1000) } = {}) {
  const secret = getSecret(env);
  const ttl = remember ? REMEMBER_TTL_SEC : DEFAULT_TTL_SEC;
  const payload = {
    sub: String(user.id),
    email: String(user.email || ""),
    username: String(user.username || ""),
    display_name: user.display_name ? String(user.display_name) : null,
    role: String(user.role),
    iat: nowSec,
    exp: nowSec + ttl
  };
  const encoded = Buffer.from(JSON.stringify(payload), "utf8").toString("base64url");
  const sig = signPayload(encoded, secret);
  return { token: `${encoded}.${sig}`, maxAge: ttl, remember: Boolean(remember), payload };
}

export function verifySessionToken(token, { env = process.env, nowSec = Math.floor(Date.now() / 1000) } = {}) {
  if (!token || typeof token !== "string") return null;
  let secret;
  try {
    secret = getSecret(env);
  } catch {
    return null;
  }
  const parts = token.split(".");
  if (parts.length !== 2 || !parts[0] || !parts[1]) return null;
  const [encoded, suppliedSig] = parts;
  const expectedSig = signPayload(encoded, secret);
  const a = Buffer.from(suppliedSig, "utf8");
  const b = Buffer.from(expectedSig, "utf8");
  if (a.length !== b.length || !crypto.timingSafeEqual(a, b)) return null;

  let payload;
  try {
    payload = JSON.parse(Buffer.from(encoded, "base64url").toString("utf8"));
  } catch {
    return null;
  }
  if (
    !payload ||
    typeof payload !== "object" ||
    typeof payload.sub !== "string" ||
    !payload.sub ||
    typeof payload.exp !== "number" ||
    typeof payload.iat !== "number" ||
    payload.exp <= nowSec ||
    payload.iat > nowSec + 60 ||
    !allowedRoles(env).has(String(payload.role || "").toLowerCase())
  ) {
    return null;
  }
  return {
    id: payload.sub,
    email: payload.email || "",
    username: payload.username || "",
    display_name: payload.display_name || null,
    role: payload.role
  };
}

export function parseCookies(headerValue) {
  const out = {};
  if (!headerValue || typeof headerValue !== "string") return out;
  for (const chunk of headerValue.split(";")) {
    const idx = chunk.indexOf("=");
    if (idx <= 0) continue;
    const key = chunk.slice(0, idx).trim();
    const val = chunk.slice(idx + 1).trim();
    if (key) out[key] = val;
  }
  return out;
}

export function readAdminSession(req, env = process.env) {
  const cookies = parseCookies(req.headers?.cookie || "");
  const name = cookieNameFor(req);
  const raw = cookies[name] || cookies[SECURE_COOKIE] || cookies[LOCAL_COOKIE];
  return verifySessionToken(raw, { env });
}

export function setSessionCookie(req, res, { token, maxAge, remember }) {
  const name = cookieNameFor(req);
  const secure = name === SECURE_COOKIE;
  const attrs = [
    `${name}=${token}`,
    "Path=/",
    "HttpOnly",
    "SameSite=Lax"
  ];
  if (secure) attrs.push("Secure");
  if (remember) attrs.push(`Max-Age=${maxAge}`);
  res.setHeader("Set-Cookie", attrs.join("; "));
}

export function clearSessionCookie(req, res) {
  const clearSecure = `${SECURE_COOKIE}=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax; Secure`;
  const clearLocal = `${LOCAL_COOKIE}=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax`;
  res.setHeader("Set-Cookie", isLocalRequest(req) ? [clearLocal] : [clearSecure, clearLocal]);
  res.setHeader("Clear-Site-Data", '"cookies", "storage", "cache"');
}

export function cmsConfig(env = process.env) {
  const rawUrl = env.SUPABASE_CMS_URL;
  const anonKey = env.SUPABASE_CMS_ANON_KEY;
  if (!rawUrl || !anonKey) {
    throw new Error("SUPABASE_CMS_URL atau SUPABASE_CMS_ANON_KEY belum dikonfigurasi.");
  }
  const parsed = new URL(rawUrl);
  if (parsed.protocol !== "https:" || parsed.username || parsed.password || parsed.search || parsed.hash) {
    throw new Error("SUPABASE_CMS_URL harus berupa origin HTTPS yang valid.");
  }
  getSecret(env);
  return { origin: parsed.origin, anonKey };
}

export async function readJsonBody(req, maxBytes = 4096) {
  if (req.body && typeof req.body === "object" && !Buffer.isBuffer(req.body)) {
    const serialized = JSON.stringify(req.body);
    if (Buffer.byteLength(serialized, "utf8") > maxBytes) {
      throw Object.assign(new Error("Ukuran permintaan terlalu besar."), { status: 413 });
    }
    return req.body;
  }
  if (typeof req.body === "string") {
    if (Buffer.byteLength(req.body, "utf8") > maxBytes) {
      throw Object.assign(new Error("Ukuran permintaan terlalu besar."), { status: 413 });
    }
    return JSON.parse(req.body);
  }
  const chunks = [];
  let total = 0;
  for await (const chunk of req) {
    const buf = Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk);
    total += buf.length;
    if (total > maxBytes) {
      throw Object.assign(new Error("Ukuran permintaan terlalu besar."), { status: 413 });
    }
    chunks.push(buf);
  }
  const raw = Buffer.concat(chunks).toString("utf8");
  return raw ? JSON.parse(raw) : {};
}
