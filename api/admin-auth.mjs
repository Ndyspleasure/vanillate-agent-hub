import {
  allowedRoles,
  applyApiHeaders,
  clearSessionCookie,
  cmsConfig,
  enforceFetchIsolation,
  issueSessionToken,
  readJsonBody,
  setSessionCookie
} from "./_lib/session.mjs";

const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
const USERNAME_RE = /^[a-zA-Z0-9_.-]{2,64}$/;
const OTP_RE = /^[0-9]{6,10}$/;

const attemptsByIp = new Map();

function rateLimited(req) {
  const ip = String(req.headers?.["x-forwarded-for"] || req.socket?.remoteAddress || "local")
    .split(",")[0]
    .trim();
  const now = Date.now();
  const bucket = (attemptsByIp.get(ip) || []).filter((t) => now - t < 60_000);
  if (bucket.length >= 15) {
    attemptsByIp.set(ip, bucket);
    return true;
  }
  bucket.push(now);
  if (attemptsByIp.size > 1000) attemptsByIp.clear();
  attemptsByIp.set(ip, bucket);
  return false;
}

async function resolveIdentifierToEmail(origin, anonKey, identifier, request) {
  const clean = String(identifier || "").trim();
  if (!clean) return null;
  if (clean.includes("@")) {
    return EMAIL_RE.test(clean) ? clean.toLowerCase() : null;
  }
  if (!USERNAME_RE.test(clean)) return null;
  const res = await request(`${origin}/rest/v1/rpc/resolve_admin_login`, {
    method: "POST",
    headers: {
      apikey: anonKey,
      Authorization: `Bearer ${anonKey}`,
      "Content-Type": "application/json"
    },
    body: JSON.stringify({ p_username: clean }),
    signal: AbortSignal.timeout(6000)
  });
  if (!res.ok) return null;
  const resolved = await res.json();
  return typeof resolved === "string" && EMAIL_RE.test(resolved) ? resolved.toLowerCase() : null;
}

async function verifyAdminProfile(origin, anonKey, accessToken, user, roles, request) {
  const profileUrl = new URL("/rest/v1/admin_users", origin);
  profileUrl.searchParams.set("select", "id,username,display_name,role");
  profileUrl.searchParams.set("id", `eq.${user.id}`);

  const profileRes = await request(profileUrl, {
    headers: {
      apikey: anonKey,
      Authorization: `Bearer ${accessToken}`,
      Accept: "application/json"
    },
    signal: AbortSignal.timeout(6000)
  });

  // Always revoke temporary Supabase session token once checked
  request(`${origin}/auth/v1/logout`, {
    method: "POST",
    headers: { apikey: anonKey, Authorization: `Bearer ${accessToken}` },
    signal: AbortSignal.timeout(3000)
  }).catch(() => {});

  if (!profileRes.ok) {
    throw Object.assign(new Error("Gagal memverifikasi profil admin di CMS."), { status: 502 });
  }
  const rows = await profileRes.json();
  const profile = Array.isArray(rows) ? rows[0] : null;
  if (!profile || !roles.has(String(profile.role || "").toLowerCase())) {
    throw Object.assign(
      new Error("Akun ini tidak memiliki izin Owner atau Admin di CMS Vanillate."),
      { status: 403 }
    );
  }
  return {
    id: profile.id,
    email: user.email || "",
    username: profile.username,
    display_name: profile.display_name || null,
    role: profile.role
  };
}

export function handlerFor(env = process.env, request = fetch) {
  return async function handler(req, res) {
    applyApiHeaders(res);
    if (!enforceFetchIsolation(req, res)) return;

    if (req.method === "DELETE") {
      clearSessionCookie(req, res);
      return res.status(200).json({ authenticated: false });
    }

    if (req.method !== "POST") {
      res.setHeader("Allow", "POST, DELETE");
      return res.status(405).json({ error: "Metode tidak diizinkan." });
    }

    if (rateLimited(req)) {
      res.setHeader("Retry-After", "60");
      return res.status(429).json({ error: "Terlalu banyak percobaan login. Tunggu 1 menit lalu coba lagi." });
    }

    let cfg;
    try {
      cfg = cmsConfig(env);
    } catch {
      return res.status(503).json({ error: "Konfigurasi autentikasi server Main Hub belum lengkap." });
    }

    let body;
    try {
      body = await readJsonBody(req, 4096);
    } catch (err) {
      return res.status(err.status || 400).json({ error: "Format permintaan tidak valid." });
    }

    const action = String(body?.action || "");
    const roles = allowedRoles(env);

    try {
      if (action === "password") {
        const password = typeof body.password === "string" ? body.password : "";
        const email = await resolveIdentifierToEmail(cfg.origin, cfg.anonKey, body.identifier, request);
        if (!email || !password || password.length > 256) {
          return res.status(401).json({ error: "Email, username, atau kata sandi salah." });
        }

        const authRes = await request(`${cfg.origin}/auth/v1/token?grant_type=password`, {
          method: "POST",
          headers: {
            apikey: cfg.anonKey,
            "Content-Type": "application/json"
          },
          body: JSON.stringify({ email, password }),
          signal: AbortSignal.timeout(8000)
        });
        if (!authRes.ok) {
          return res.status(401).json({ error: "Email, username, atau kata sandi salah." });
        }
        const authData = await authRes.json();
        if (!authData?.access_token || !authData?.user?.id) {
          return res.status(401).json({ error: "Email, username, atau kata sandi salah." });
        }

        const adminUser = await verifyAdminProfile(
          cfg.origin,
          cfg.anonKey,
          authData.access_token,
          authData.user,
          roles,
          request
        );
        const session = issueSessionToken(adminUser, { remember: Boolean(body.remember), env });
        setSessionCookie(req, res, session);
        return res.status(200).json({ authenticated: true, user: adminUser });
      }

      if (action === "send-otp") {
        const rawEmail = String(body.email || "").trim().toLowerCase();
        if (!EMAIL_RE.test(rawEmail)) {
          return res.status(400).json({ error: "Masukkan alamat email akun admin yang valid." });
        }
        const otpRes = await request(`${cfg.origin}/auth/v1/otp`, {
          method: "POST",
          headers: {
            apikey: cfg.anonKey,
            "Content-Type": "application/json"
          },
          body: JSON.stringify({ email: rawEmail, create_user: false }),
          signal: AbortSignal.timeout(8000)
        });
        if (otpRes.status === 429) {
          return res.status(429).json({ error: "Pengiriman kode terlalu sering. Tunggu sebentar sebelum meminta kode baru." });
        }
        // Return uniform 200 response to avoid account enumeration
        return res.status(200).json({ sent: true });
      }

      if (action === "verify-otp") {
        const rawEmail = String(body.email || "").trim().toLowerCase();
        const rawCode = String(body.code || "").replace(/\s+/g, "");
        if (!EMAIL_RE.test(rawEmail) || !OTP_RE.test(rawCode)) {
          return res.status(400).json({ error: "Kode verifikasi harus berupa 6 sampai 10 digit angka dari email." });
        }
        const verifyRes = await request(`${cfg.origin}/auth/v1/verify`, {
          method: "POST",
          headers: {
            apikey: cfg.anonKey,
            "Content-Type": "application/json"
          },
          body: JSON.stringify({ email: rawEmail, token: rawCode, type: "email" }),
          signal: AbortSignal.timeout(8000)
        });
        if (!verifyRes.ok) {
          return res.status(401).json({ error: "Kode verifikasi salah atau sudah kedaluwarsa." });
        }
        const verifyData = await verifyRes.json();
        if (!verifyData?.access_token || !verifyData?.user?.id) {
          return res.status(401).json({ error: "Kode verifikasi salah atau sudah kedaluwarsa." });
        }

        const adminUser = await verifyAdminProfile(
          cfg.origin,
          cfg.anonKey,
          verifyData.access_token,
          verifyData.user,
          roles,
          request
        );
        const session = issueSessionToken(adminUser, { remember: Boolean(body.remember), env });
        setSessionCookie(req, res, session);
        return res.status(200).json({ authenticated: true, user: adminUser });
      }

      return res.status(400).json({ error: "Aksi autentikasi tidak dikenal." });
    } catch (err) {
      if (err.status === 403 || err.status === 502) {
        return res.status(err.status).json({ error: err.message });
      }
      return res.status(502).json({ error: "Layanan autentikasi CMS sedang tidak dapat dihubungi." });
    }
  };
}

export default handlerFor();
