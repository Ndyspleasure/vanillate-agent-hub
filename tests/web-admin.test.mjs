import test from "node:test";
import assert from "node:assert/strict";
import { createServer } from "node:http";

import { handlerFor as authHandlerFor } from "../api/admin-auth.mjs";
import { handlerFor as sessionHandlerFor } from "../api/admin-session.mjs";
import { handlerFor as hubDataHandlerFor } from "../api/hub-data.mjs";
import { handlerFor as statusHandlerFor } from "../api/computer-status.mjs";

const TEST_ENV = {
  SUPABASE_CMS_URL: "https://cms.example.org",
  SUPABASE_CMS_ANON_KEY: "anon-public-key",
  HUB_SESSION_SECRET: "0123456789abcdef0123456789abcdef0123456789abcdef",
  HUB_STATUS_ORIGIN: "https://bridge.example.org",
  HUB_STATUS_TOKEN: "reader-secret"
};

function startTestApp(env, mockFetch) {
  const routes = {
    "/api/admin-auth": authHandlerFor(env, mockFetch),
    "/api/admin-session": sessionHandlerFor(env),
    "/api/hub-data": hubDataHandlerFor(env),
    "/api/computer-status": statusHandlerFor(env, mockFetch)
  };
  const server = createServer((req, res) => {
    res.status = (code) => {
      res.statusCode = code;
      return res;
    };
    res.json = (obj) => {
      res.setHeader("Content-Type", "application/json");
      return res.end(JSON.stringify(obj));
    };
    const path = new URL(req.url, "http://127.0.0.1").pathname;
    const handler = routes[path];
    if (!handler) {
      res.statusCode = 404;
      res.end();
      return;
    }
    Promise.resolve(handler(req, res)).catch(() => {
      if (!res.headersSent) {
        res.statusCode = 500;
        res.end();
      }
    });
  });

  return new Promise((resolve) => {
    server.listen(0, "127.0.0.1", () => {
      resolve({
        baseUrl: `http://127.0.0.1:${server.address().port}`,
        close: async () => {
          server.closeAllConnections();
          await new Promise((done) => server.close(done));
        }
      });
    });
  });
}

test("Main Hub Admin gates catalog, enforces owner/admin roles, prevents CSRF, and clears session on logout", async () => {
  let loggedOutTokens = 0;
  const mockFetch = async (input, init = {}) => {
    const url = typeof input === "string" ? new URL(input) : new URL(input.toString());
    const body = init.body ? JSON.parse(init.body) : {};

    if (url.pathname === "/rest/v1/rpc/resolve_admin_login") {
      if (body.p_username === "founder") return Response.json("founder@vanillate.id");
      if (body.p_username === "vieweruser") return Response.json("viewer@vanillate.id");
      return Response.json(null);
    }

    if (url.pathname === "/auth/v1/token") {
      if (body.email === "founder@vanillate.id" && body.password === "correct-horse") {
        return Response.json({
          access_token: "sb-jwt-founder",
          user: { id: "uid-owner", email: "founder@vanillate.id" }
        });
      }
      if (body.email === "viewer@vanillate.id" && body.password === "viewer-pass") {
        return Response.json({
          access_token: "sb-jwt-viewer",
          user: { id: "uid-viewer", email: "viewer@vanillate.id" }
        });
      }
      return new Response("Invalid login", { status: 400 });
    }

    if (url.pathname === "/auth/v1/otp") {
      assert.equal(body.create_user, false);
      return Response.json({});
    }

    if (url.pathname === "/auth/v1/verify") {
      if (body.email === "admin2@vanillate.id" && body.token === "654321") {
        return Response.json({
          access_token: "sb-jwt-admin2",
          user: { id: "uid-admin2", email: "admin2@vanillate.id" }
        });
      }
      return new Response("Bad OTP", { status: 400 });
    }

    if (url.pathname === "/rest/v1/admin_users") {
      const idParam = url.searchParams.get("id");
      if (idParam === "eq.uid-owner" && init.headers.Authorization === "Bearer sb-jwt-founder") {
        return Response.json([{ id: "uid-owner", username: "founder", display_name: "Andi", role: "owner" }]);
      }
      if (idParam === "eq.uid-admin2" && init.headers.Authorization === "Bearer sb-jwt-admin2") {
        return Response.json([{ id: "uid-admin2", username: "admin2", display_name: "Tim Admin", role: "admin" }]);
      }
      if (idParam === "eq.uid-viewer") {
        return Response.json([{ id: "uid-viewer", username: "vieweruser", display_name: "Viewer", role: "viewer" }]);
      }
      return Response.json([]);
    }

    if (url.pathname === "/auth/v1/logout") {
      loggedOutTokens += 1;
      return new Response(null, { status: 204 });
    }

    if (url.hostname === "bridge.example.org" && url.pathname === "/api/computer-status") {
      assert.equal(init.headers.Authorization, "Bearer reader-secret");
      return Response.json({ service: "vanillate-local-hub", status: "online" });
    }

    return new Response("Not Found", { status: 404 });
  };

  const srv = await startTestApp(TEST_ENV, mockFetch);
  try {
    // 1. Unauthenticated requests are blocked from all protected endpoints
    assert.equal((await fetch(`${srv.baseUrl}/api/admin-session`)).status, 401);
    assert.equal((await fetch(`${srv.baseUrl}/api/hub-data`)).status, 401);
    assert.equal((await fetch(`${srv.baseUrl}/api/computer-status`)).status, 401);

    // 2. Cross-site Fetch Metadata and mismatched Origin are rejected with 403
    const csrfRes = await fetch(`${srv.baseUrl}/api/admin-auth`, {
      method: "POST",
      headers: { "Sec-Fetch-Site": "cross-site", "Content-Type": "application/json" },
      body: JSON.stringify({ action: "password", identifier: "founder", password: "correct-horse" })
    });
    assert.equal(csrfRes.status, 403);

    const badOrigin = await fetch(`${srv.baseUrl}/api/admin-auth`, {
      method: "POST",
      headers: { Origin: "https://evil.example", "Content-Type": "application/json" },
      body: JSON.stringify({ action: "password", identifier: "founder", password: "correct-horse" })
    });
    assert.equal(badOrigin.status, 403);

    // 3. Viewer role is rejected with 403 (only owner & admin allowed by default)
    const viewerLogin = await fetch(`${srv.baseUrl}/api/admin-auth`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ action: "password", identifier: "vieweruser", password: "viewer-pass" })
    });
    assert.equal(viewerLogin.status, 403);
    assert.equal(viewerLogin.headers.get("set-cookie"), null);

    // 4. Owner login via username succeeds and issues HttpOnly cookie
    const ownerLogin = await fetch(`${srv.baseUrl}/api/admin-auth`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        action: "password",
        identifier: "founder",
        password: "correct-horse",
        remember: true
      })
    });
    assert.equal(ownerLogin.status, 200);
    const setCookie = ownerLogin.headers.get("set-cookie") || "";
    assert.match(setCookie, /vanillate_hub=/);
    assert.match(setCookie, /HttpOnly/);
    assert.match(setCookie, /Max-Age=604800/);
    const cookiePair = setCookie.split(";")[0];

    // 5. Session, Hub Data, and Computer Status work with valid cookie
    const sess = await (
      await fetch(`${srv.baseUrl}/api/admin-session`, { headers: { Cookie: cookiePair } })
    ).json();
    assert.equal(sess.authenticated, true);
    assert.equal(sess.user.role, "owner");

    const hubDataRes = await fetch(`${srv.baseUrl}/api/hub-data`, { headers: { Cookie: cookiePair } });
    assert.equal(hubDataRes.status, 200);
    const hubData = await hubDataRes.json();
    assert.equal(hubData.portals.categories.length, 5);
    assert.equal(hubData.atlas.length, 4);
    assert.equal(hubData.atlas[0].id, "vanillate-admin");

    const compStatus = await (
      await fetch(`${srv.baseUrl}/api/computer-status`, { headers: { Cookie: cookiePair } })
    ).json();
    assert.equal(compStatus.status, "online");

    // 6. Tampered cookie is rejected
    const tampered = cookiePair.slice(0, -2) + "xx";
    assert.equal(
      (await fetch(`${srv.baseUrl}/api/hub-data`, { headers: { Cookie: tampered } })).status,
      401
    );

    // 7. OTP flow works for admin role
    const otpSend = await fetch(`${srv.baseUrl}/api/admin-auth`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ action: "send-otp", email: "admin2@vanillate.id" })
    });
    assert.equal(otpSend.status, 200);

    const otpVerify = await fetch(`${srv.baseUrl}/api/admin-auth`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ action: "verify-otp", email: "admin2@vanillate.id", code: "654321" })
    });
    assert.equal(otpVerify.status, 200);
    const otpBody = await otpVerify.json();
    assert.equal(otpBody.user.role, "admin");

    // 8. Logout clears cookie and sends Clear-Site-Data
    const logoutRes = await fetch(`${srv.baseUrl}/api/admin-auth`, {
      method: "DELETE",
      headers: { Cookie: cookiePair }
    });
    assert.equal(logoutRes.status, 200);
    assert.match(logoutRes.headers.get("clear-site-data") || "", /"cookies"/);
    assert.ok(loggedOutTokens >= 2);
  } finally {
    await srv.close();
  }
});
