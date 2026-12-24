import {test} from "node:test";
import assert from "node:assert/strict";
import {createServer} from "node:http";
import {generateKeyPair, SignJWT} from "jose";
import {Client} from "@modelcontextprotocol/sdk/client/index.js";
import {StreamableHTTPClientTransport} from "@modelcontextprotocol/sdk/client/streamableHttp.js";
import {handlerFor as mcpHandlerFor} from "../api/mcp.mjs";
import {handlerFor as resourceHandlerFor} from "../api/resource.mjs";
import {handlerFor as healthHandlerFor} from "../api/health.mjs";
import {consentScope, grantsHubRead, resource} from "../lib/config.mjs";

function startServer(handler) {
  const http = createServer((req, res) => {
    res.status = (n) => {
      res.statusCode = n;
      return res;
    };
    res.json = (obj) => {
      res.setHeader("Content-Type", "application/json");
      return res.end(JSON.stringify(obj));
    };
    Promise.resolve(handler(req, res)).catch(() => {
      if (!res.headersSent) {
        res.statusCode = 500;
        res.end();
      }
    });
  });
  return new Promise((resolve) => {
    http.listen(0, "127.0.0.1", () => {
      resolve({
        http,
        baseUrl: `http://127.0.0.1:${http.address().port}`,
        close: async () => {
          http.closeAllConnections();
          await new Promise((done) => http.close(done));
        },
      });
    });
  });
}

test("authenticated SDK session exposes upgraded tools, resources, prompts and isolates credentials", async () => {
  const {privateKey, publicKey} = await generateKeyPair("RS256");
  const env = {
    MCP_OAUTH_ISSUER: "https://auth.example.org",
    MCP_OAUTH_JWKS: "https://auth.example.org/keys",
    MCP_ALLOWED_SUBJECT: "owner",
    MCP_CLAUDE_CLIENT_ID: "claude",
    MCP_ALLOWED_CLIENT_IDS: "antigravity",
    MCP_ALLOWED_ORIGINS: "https://claude.ai",
    HUB_BRIDGE_ORIGIN: "https://pc.example.org",
    HUB_WEB_READER: "web-only",
  };
  const sign = (sub, {aud = resource, clientId = "claude", scope = "hub.read"} = {}) =>
    new SignJWT({client_id: clientId, scope})
      .setSubject(sub)
      .setIssuer(env.MCP_OAUTH_ISSUER)
      .setAudience(aud)
      .setIssuedAt()
      .setExpirationTime("5m")
      .setProtectedHeader({alg: "RS256"})
      .sign(privateKey);

  let contextCalls = 0;
  const handler = mcpHandlerFor(
    env,
    () => publicKey,
    async (url, opts) => {
      assert.equal(opts.headers.Authorization, "Bearer web-only");
      if (url.pathname === "/projects/vanillate-web/context") {
        contextCalls += 1;
        return Response.json({
          project: "vanillate-web",
          resources: [{id: "web", name: "Website", locator: "src/pages", summary: "Astro site"}],
        });
      }
      if (url.pathname === "/projects/vanillate-web/map") {
        return Response.json({
          name: "Website",
          nodes: [
            {id: "web", name: "Website", kind: "component", authority: "TECHNICAL_OBSERVATION", changed: 1},
            {id: "spec", name: "Spec", kind: "document", authority: "APPROVED_SPECIFICATION", changed: 0},
          ],
          links: [{origin: "web", target: "spec", kind: "documented_by", evidence: "spec"}],
          events: [],
        });
      }
      if (url.pathname === "/projects/vanillate-web/resources/web") {
        // Simulate bridge that hasn't opened /resources/* yet -> must fallback to /context
        return new Response("Not Found", {status: 404});
      }
      if (url.pathname === "/projects/vanillate-web/jobs") {
        return Response.json([
          {id: 1, resource: "web", status: "queued"},
          {id: 2, resource: "web", status: "accepted"},
        ]);
      }
      if (url.pathname === "/api/computer-status") {
        return Response.json({service: "vanillate-local-hub", status: "online", checked_at: 1700000000});
      }
      return new Response("Not Found", {status: 404});
    },
  );

  const srv = await startServer(handler);
  const url = new URL(srv.baseUrl + "/mcp");
  const client = new Client({name: "test", version: "1"});

  try {
    // Unauthenticated & bad tokens
    const unauth = await fetch(url);
    assert.equal(unauth.status, 401);
    assert.match(unauth.headers.get("www-authenticate") || "", /resource_metadata=/);

    assert.equal(
      (await fetch(url, {headers: {Authorization: "Bearer " + (await sign("other"))}})).status,
      403,
    );
    assert.equal(
      (await fetch(url, {headers: {Authorization: "Bearer " + (await sign("owner", {aud: "other"}))}})).status,
      401,
    );
    const badScope = await fetch(url, {
      headers: {Authorization: "Bearer " + (await sign("owner", {scope: "openid"}))},
    });
    assert.equal(badScope.status, 403);
    assert.match(badScope.headers.get("www-authenticate") || "", /insufficient_scope/);

    // Origin enforcement + CORS preflight
    assert.equal((await fetch(url, {headers: {Origin: "https://evil.example"}})).status, 403);
    const preflight = await fetch(url, {method: "OPTIONS", headers: {Origin: "https://claude.ai"}});
    assert.equal(preflight.status, 204);
    assert.equal(preflight.headers.get("access-control-allow-origin"), "https://claude.ai");

    // Authenticated GET returns 405 with Allow
    const ownerToken = await sign("owner", {clientId: "antigravity"});
    const getRes = await fetch(url, {headers: {Authorization: "Bearer " + ownerToken}});
    assert.equal(getRes.status, 405);
    assert.match(getRes.headers.get("allow") || "", /POST/);

    // Connect MCP SDK client with secondary allowed client ID
    await client.connect(
      new StreamableHTTPClientTransport(url, {
        requestInit: {headers: {Authorization: "Bearer " + ownerToken}},
      }),
    );

    const toolNames = (await client.listTools()).tools.map((t) => t.name).sort();
    assert.deepEqual(toolNames, [
      "get_hub_status",
      "get_project_context",
      "get_project_map",
      "get_resource",
      "list_projects",
      "list_recent_jobs",
    ]);

    // list_projects shows configured state without leaking secrets
    const listed = JSON.parse((await client.callTool({name: "list_projects", arguments: {}})).content[0].text);
    assert.deepEqual(
      listed.map((p) => [p.id, p.configured]),
      [
        ["vanillate-bot", false],
        ["vanillate-web", true],
      ],
    );

    // Context search works for configured project & fails cleanly for unconfigured/unknown
    const webCtx = await client.callTool({
      name: "get_project_context",
      arguments: {project: "vanillate-web", query: "docs"},
    });
    assert.ok(!webCtx.isError);
    assert.ok(
      (await client.callTool({name: "get_project_context", arguments: {project: "private-project", query: "docs"}}))
        .isError,
    );
    const missingCred = await client.callTool({
      name: "get_project_context",
      arguments: {project: "vanillate-bot", query: "docs"},
    });
    assert.ok(missingCred.isError);
    assert.equal(JSON.parse(missingCred.content[0].text).error, "project_credential_missing");

    // Map tool with filter
    const mapRes = await client.callTool({
      name: "get_project_map",
      arguments: {project: "vanillate-web", changed_only: true},
    });
    assert.ok(!mapRes.isError);
    const mapJson = JSON.parse(mapRes.content[0].text);
    assert.equal(mapJson.summary.total_nodes, 2);
    assert.equal(mapJson.summary.returned_nodes, 1);
    assert.equal(mapJson.nodes[0].id, "web");

    // Resource detail automatically falls back to /context on 404
    const resDetail = await client.callTool({
      name: "get_resource",
      arguments: {project: "vanillate-web", resource_id: "web"},
    });
    assert.ok(!resDetail.isError);
    const resDetailJson = JSON.parse(resDetail.content[0].text);
    assert.equal(resDetailJson.resource.id, "web");
    assert.equal(resDetailJson.fallback_via, "context");
    assert.equal(contextCalls, 2);

    // Recent jobs filter
    const jobsRes = await client.callTool({
      name: "list_recent_jobs",
      arguments: {project: "vanillate-web", status: "queued"},
    });
    assert.ok(!jobsRes.isError);
    const jobsJson = JSON.parse(jobsRes.content[0].text);
    assert.equal(jobsJson.total, 2);
    assert.equal(jobsJson.returned, 1);
    assert.equal(jobsJson.by_status.accepted, 1);

    // Live Hub status
    const statusRes = await client.callTool({name: "get_hub_status", arguments: {}});
    assert.ok(!statusRes.isError);
    assert.equal(JSON.parse(statusRes.content[0].text).status, "online");

    // MCP Resources & Prompts
    const resources = await client.listResources();
    assert.ok(resources.resources.some((r) => r.uri === "vanillate://projects"));
    const readMap = await client.readResource({uri: "vanillate://projects/vanillate-web/map"});
    assert.equal(JSON.parse(readMap.contents[0].text).project, "vanillate-web");

    const prompts = await client.listPrompts();
    assert.deepEqual(
      prompts.prompts.map((p) => p.name).sort(),
      ["impact_review", "project_briefing"],
    );
    const prompt = await client.getPrompt({
      name: "impact_review",
      arguments: {project: "vanillate-web", area: "topup"},
    });
    assert.match(prompt.messages[0].content.text, /topup/);
  } finally {
    await client.close();
    await srv.close();
  }
});

test("OAuth protected resource metadata and health endpoints follow RFC 9728 and leak no secrets", async () => {
  const env = {
    MCP_OAUTH_ISSUER: "https://lvfwopnvvqncopvathop.supabase.co/auth/v1",
    MCP_OAUTH_JWKS: "https://lvfwopnvvqncopvathop.supabase.co/auth/v1/.well-known/jwks.json",
    MCP_ALLOWED_SUBJECT: "founder-uid",
    MCP_CLAUDE_CLIENT_ID: "claude-client",
    HUB_BRIDGE_ORIGIN: "https://bridge.example.org",
    HUB_BOT_READER: "super-secret-bot-token",
    HUB_ECOSYSTEM_READER: "super-secret-eco-token",
  };
  const metaSrv = await startServer(resourceHandlerFor(env));
  const healthSrv = await startServer(healthHandlerFor(env));
  try {
    const opt = await fetch(metaSrv.baseUrl + "/.well-known/oauth-protected-resource", {method: "OPTIONS"});
    assert.equal(opt.status, 204);
    assert.equal(opt.headers.get("access-control-allow-origin"), "*");

    const meta = await fetch(metaSrv.baseUrl + "/.well-known/oauth-protected-resource/mcp");
    assert.equal(meta.status, 200);
    const metaBody = await meta.json();
    assert.equal(metaBody.resource, resource);
    assert.deepEqual(metaBody.scopes_supported, ["openid"]);

    const health = await fetch(healthSrv.baseUrl + "/health");
    assert.equal(health.status, 200);
    const healthText = await health.text();
    assert.ok(!healthText.includes("super-secret"));
    const healthJson = JSON.parse(healthText);
    assert.equal(healthJson.status, "ok");
    assert.equal(healthJson.oauth_configured, true);
    assert.equal(healthJson.bridge_configured, true);
    assert.deepEqual(healthJson.configured_projects, ["vanillate-bot", "vanillate-ecosystem"]);
  } finally {
    await metaSrv.close();
    await healthSrv.close();
  }
});

test("CMS login scope alone cannot grant access to Hub", async () => {
  const cms = "https://lvfwopnvvqncopvathop.supabase.co/auth/v1";
  assert.equal(consentScope(cms), "openid");
  assert.equal(grantsHubRead({scope: "openid hub.read"}, cms), false);
  assert.equal(grantsHubRead({hub_permission: "hub.read"}, cms), true);
});
