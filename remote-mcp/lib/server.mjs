import {McpServer, ResourceTemplate} from "@modelcontextprotocol/sdk/server/mcp.js";
import {z} from "zod";
import {
  SERVER_VERSION,
  bridgeTimeoutMs,
  httpsUrl,
  projects,
  visibleProjects,
} from "./config.mjs";

const INSTRUCTIONS = [
  "Vanillate Agent Hub (Remote MCP) menyediakan akses baca terotentikasi ke indeks proyek Vanillate Studio.",
  "Gunakan list_projects untuk melihat proyek yang tersedia, get_project_map untuk peta arsitektur penuh, get_project_context untuk pencarian multi-kata berperingkat, get_resource untuk detail satu node beserta relasinya, list_recent_jobs untuk perubahan dan proposal Ollama terbaru, serta get_hub_status untuk mengecek apakah PC Hub lokal sedang online.",
  "Hierarki otoritas: USER_DECISION dan APPROVED_SPECIFICATION bersifat otoritatif; TECHNICAL_OBSERVATION dan OLLAMA_OBSERVATION bersifat turunan.",
  "Jika Hub lokal sedang offline, gunakan konektor GitHub resmi untuk membaca peta pada branch main.",
].join(" ");

const ID_REGEX = /^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,79}$/;
const AUTHORITIES = [
  "USER_DECISION",
  "APPROVED_SPECIFICATION",
  "IMPLEMENTATION_PLAN",
  "OLLAMA_OBSERVATION",
  "NON_BINDING_SUGGESTION",
  "VERIFIED_DEFECT",
  "TECHNICAL_OBSERVATION",
  "NEEDS_FOUNDER_REVIEW",
];
const JOB_STATUSES = ["queued", "leased", "proposed", "accepted", "rejected", "failed"];

class HubError extends Error {
  constructor(code, message, httpStatus = null) {
    super(message);
    this.code = code;
    this.httpStatus = httpStatus;
  }
}

function summarizeMap(project, snapshot, {kind, changedOnly}) {
  let nodes = Array.isArray(snapshot.nodes) ? snapshot.nodes : [];
  let links = Array.isArray(snapshot.links) ? snapshot.links : [];
  const events = Array.isArray(snapshot.events) ? snapshot.events : [];
  const totalNodes = nodes.length;

  if (kind) nodes = nodes.filter((node) => node.kind === kind);
  if (changedOnly) nodes = nodes.filter((node) => Boolean(node.changed));
  if (kind || changedOnly) {
    const nodeIds = new Set(nodes.map((node) => node.id));
    links = links.filter((edge) => nodeIds.has(edge.origin) || nodeIds.has(edge.target));
  }

  const byKind = {};
  const byAuthority = {};
  let changedNodes = 0;
  for (const node of nodes) {
    const k = node.kind || "unknown";
    const a = node.authority || "unknown";
    byKind[k] = (byKind[k] || 0) + 1;
    byAuthority[a] = (byAuthority[a] || 0) + 1;
    if (node.changed) changedNodes += 1;
  }

  return {
    project,
    name: snapshot.name || project,
    summary: {
      total_nodes: totalNodes,
      returned_nodes: nodes.length,
      links: links.length,
      changed_nodes: changedNodes,
      by_kind: byKind,
      by_authority: byAuthority,
    },
    nodes,
    links,
    events,
  };
}

export function makeServer(env, request = fetch) {
  const server = new McpServer(
    {name: "Vanillate Agent Hub", version: SERVER_VERSION},
    {instructions: INSTRUCTIONS},
  );
  const annotations = {
    readOnlyHint: true,
    destructiveHint: false,
    idempotentHint: true,
    openWorldHint: false,
  };
  const activeProjects = visibleProjects(env);
  const projectIds = activeProjects.map(([id]) => id);
  const projectEnum = z.enum(projectIds);
  const idSchema = z.string().regex(ID_REGEX, "ID tidak valid");

  const ok = (data) => ({content: [{type: "text", text: JSON.stringify(data)}]});
  const fail = (err) => {
    const payload =
      err instanceof HubError
        ? {
            error: err.code,
            message: err.message,
            ...(err.httpStatus ? {http_status: err.httpStatus} : {}),
          }
        : {
            error: "hub_unreachable",
            message:
              "Konteks live tidak tersedia. Periksa koneksi Hub atau gunakan konektor GitHub Anda untuk membaca peta pada main.",
          };
    return {isError: true, content: [{type: "text", text: JSON.stringify(payload)}]};
  };

  function resolveOrigin() {
    if (!env?.HUB_BRIDGE_ORIGIN) {
      throw new HubError(
        "bridge_not_configured",
        "HUB_BRIDGE_ORIGIN belum dikonfigurasi pada deployment Remote MCP.",
      );
    }
    let origin;
    try {
      origin = httpsUrl(env.HUB_BRIDGE_ORIGIN);
    } catch {
      throw new HubError(
        "bridge_not_configured",
        "HUB_BRIDGE_ORIGIN harus berupa origin HTTPS yang valid tanpa path/query.",
      );
    }
    if (origin.pathname !== "/") {
      throw new HubError(
        "bridge_not_configured",
        "HUB_BRIDGE_ORIGIN tidak boleh menyertakan path tambahan.",
      );
    }
    return origin;
  }

  function resolveProjectToken(project) {
    const cfg = projects[project];
    if (!cfg) {
      throw new HubError("unknown_project", `Proyek '${project}' tidak disetujui pada konektor ini.`);
    }
    const token = env?.[cfg.credential];
    if (!token) {
      throw new HubError(
        "project_credential_missing",
        `Kredensial reader untuk proyek '${project}' belum dikonfigurasi di server.`,
      );
    }
    return token;
  }

  function resolveStatusToken() {
    if (env?.HUB_STATUS_TOKEN) return env.HUB_STATUS_TOKEN;
    for (const [, cfg] of activeProjects) {
      if (env?.[cfg.credential]) return env[cfg.credential];
    }
    return null;
  }

  async function hubGet(path, token, params = {}) {
    const origin = resolveOrigin();
    const url = new URL(path, origin);
    for (const [key, value] of Object.entries(params)) {
      if (value !== undefined && value !== null) {
        url.searchParams.set(key, String(value));
      }
    }
    let response;
    try {
      response = await request(url, {
        headers: {Authorization: "Bearer " + token},
        cache: "no-store",
        redirect: "error",
        signal: AbortSignal.timeout(bridgeTimeoutMs(env)),
      });
    } catch {
      throw new HubError(
        "hub_unreachable",
        "Konteks live tidak tersedia (PC Hub offline atau timeout). Gunakan konektor GitHub untuk membaca peta pada branch main.",
      );
    }
    if (response.status === 401 || response.status === 403) {
      throw new HubError(
        "hub_auth_error",
        "Permintaan ditolak oleh Hub atau gateway bridge (401/403). Periksa token Reader dan izin rute bridge.",
        response.status,
      );
    }
    if (response.status === 404) {
      throw new HubError(
        "hub_route_unavailable",
        `Resource atau rute '${path}' tidak ditemukan di Hub/bridge (404).`,
        404,
      );
    }
    if (response.status === 502 || response.status === 503 || response.status === 504) {
      throw new HubError(
        "hub_unreachable",
        `Hub lokal sedang tidak terjangkau melalui bridge (HTTP ${response.status}). Gunakan konektor GitHub untuk membaca peta pada branch main.`,
        response.status,
      );
    }
    if (!response.ok) {
      throw new HubError(
        "hub_http_error",
        `Hub mengembalikan status HTTP ${response.status}.`,
        response.status,
      );
    }
    try {
      return await response.json();
    } catch {
      throw new HubError(
        "invalid_hub_response",
        "Respons JSON dari Hub tidak valid.",
        response.status,
      );
    }
  }

  async function fetchProjectsList() {
    return activeProjects.map(([id, cfg]) => ({
      id,
      name: cfg.name,
      configured: Boolean(env?.[cfg.credential]),
    }));
  }

  async function fetchStatus() {
    const configuredProjects = activeProjects
      .filter(([, cfg]) => Boolean(env?.[cfg.credential]))
      .map(([id]) => id);
    const token = resolveStatusToken();
    if (!env?.HUB_BRIDGE_ORIGIN || !token) {
      return {
        status: "unconfigured",
        bridge_configured: Boolean(env?.HUB_BRIDGE_ORIGIN),
        configured_projects: configuredProjects,
      };
    }
    const started = performance.now();
    try {
      const data = await hubGet("/api/computer-status", token);
      const latencyMs = Math.round((performance.now() - started) * 10) / 10;
      return {
        status: data?.status === "online" ? "online" : "unknown",
        service: data?.service || "vanillate-local-hub",
        checked_at: data?.checked_at ?? null,
        latency_ms: latencyMs,
        configured_projects: configuredProjects,
      };
    } catch (err) {
      const latencyMs = Math.round((performance.now() - started) * 10) / 10;
      if (err instanceof HubError) {
        return {
          status:
            err.code === "hub_unreachable"
              ? "offline"
              : err.code === "hub_auth_error"
                ? "auth_error"
                : err.code === "hub_route_unavailable"
                  ? "route_unavailable"
                  : "unknown",
          reason: err.code,
          message: err.message,
          ...(err.httpStatus ? {http_status: err.httpStatus} : {}),
          latency_ms: latencyMs,
          configured_projects: configuredProjects,
        };
      }
      return {
        status: "offline",
        latency_ms: latencyMs,
        configured_projects: configuredProjects,
      };
    }
  }

  async function fetchMap(project, {kind, changedOnly = false} = {}) {
    const token = resolveProjectToken(project);
    const data = await hubGet(`/projects/${project}/map`, token);
    if (!data || !Array.isArray(data.nodes) || !Array.isArray(data.links)) {
      throw new HubError("invalid_hub_response", "Format peta proyek dari Hub tidak valid.");
    }
    return summarizeMap(project, data, {kind, changedOnly});
  }

  server.registerTool(
    "list_projects",
    {
      description: "Daftar proyek yang disetujui untuk konektor Remote MCP ini beserta status konfigurasinya.",
      annotations,
    },
    async () => ok(await fetchProjectsList()),
  );

  server.registerTool(
    "get_project_context",
    {
      description:
        "Cari konteks terkini dari Hub lokal dengan pencarian multi-kata berperingkat, filter opsional, relasi, perubahan terbaru, dan inferensi Ollama yang disetujui.",
      annotations,
      inputSchema: {
        project: projectEnum,
        query: z.string().trim().min(1).max(100),
        limit: z.number().int().min(1).max(25).optional(),
        kind: idSchema.optional(),
        authority: z.enum(AUTHORITIES).optional(),
      },
    },
    async ({project, query, limit, kind, authority}) => {
      try {
        const token = resolveProjectToken(project);
        const params = {q: query};
        if (limit !== undefined && limit !== 5) params.limit = limit;
        if (kind) params.kind = kind;
        if (authority) params.authority = authority;
        const data = await hubGet(`/projects/${project}/context`, token, params);
        if (data?.project !== project || !Array.isArray(data.resources)) {
          throw new HubError("invalid_hub_response", "Format respons konteks dari Hub tidak valid.");
        }
        return ok(data);
      } catch (err) {
        return fail(err);
      }
    },
  );

  server.registerTool(
    "get_project_map",
    {
      description:
        "Ambil peta arsitektur proyek penuh (node, relasi, event terbaru, dan ringkasan statistik) dari Hub lokal. Memerlukan rute GET /projects/{project}/map aktif pada bridge.",
      annotations,
      inputSchema: {
        project: projectEnum,
        kind: idSchema.optional(),
        changed_only: z.boolean().optional(),
      },
    },
    async ({project, kind, changed_only: changedOnly}) => {
      try {
        return ok(await fetchMap(project, {kind, changedOnly: Boolean(changedOnly)}));
      } catch (err) {
        return fail(err);
      }
    },
  );

  server.registerTool(
    "get_resource",
    {
      description:
        "Baca detail lengkap satu resource (seluruh link masuk/keluar, perubahan terbaru, dan inferensi disetujui). Otomatis fallback ke /context bila rute /resources belum dibuka di bridge.",
      annotations,
      inputSchema: {
        project: projectEnum,
        resource_id: idSchema,
      },
    },
    async ({project, resource_id: resourceId}) => {
      try {
        const token = resolveProjectToken(project);
        try {
          const data = await hubGet(`/projects/${project}/resources/${resourceId}`, token);
          if (data?.project === project && data?.resource?.id === resourceId) {
            return ok(data);
          }
          throw new HubError("invalid_hub_response", "Format detail resource dari Hub tidak valid.");
        } catch (err) {
          if (
            err instanceof HubError &&
            (err.code === "hub_route_unavailable" || err.httpStatus === 403)
          ) {
            const fallback = await hubGet(`/projects/${project}/context`, token, {q: resourceId});
            const match = Array.isArray(fallback?.resources)
              ? fallback.resources.find((item) => item.id === resourceId)
              : null;
            if (match) {
              return ok({project, resource: match, fallback_via: "context"});
            }
          }
          throw err;
        }
      } catch (err) {
        return fail(err);
      }
    },
  );

  server.registerTool(
    "list_recent_jobs",
    {
      description:
        "Daftar event perubahan terbaru, status antrean indexing, dan proposal Ollama untuk suatu proyek. Memerlukan rute GET /projects/{project}/jobs aktif pada bridge.",
      annotations,
      inputSchema: {
        project: projectEnum,
        status: z.enum(JOB_STATUSES).optional(),
        limit: z.number().int().min(1).max(100).optional(),
      },
    },
    async ({project, status, limit = 20}) => {
      try {
        const token = resolveProjectToken(project);
        const jobs = await hubGet(`/projects/${project}/jobs`, token);
        if (!Array.isArray(jobs)) {
          throw new HubError("invalid_hub_response", "Format daftar job dari Hub tidak valid.");
        }
        const byStatus = {};
        for (const job of jobs) {
          const s = job?.status || "unknown";
          byStatus[s] = (byStatus[s] || 0) + 1;
        }
        const filtered = status ? jobs.filter((job) => job.status === status) : jobs;
        return ok({
          project,
          total: jobs.length,
          returned: Math.min(filtered.length, limit),
          by_status: byStatus,
          jobs: filtered.slice(0, limit),
        });
      } catch (err) {
        return fail(err);
      }
    },
  );

  server.registerTool(
    "get_hub_status",
    {
      description:
        "Periksa ketersediaan live komputer Hub lokal melalui /api/computer-status beserta latensi dan daftar proyek yang terkonfigurasi.",
      annotations,
    },
    async () => ok(await fetchStatus()),
  );

  server.registerResource(
    "projects_list",
    "vanillate://projects",
    {
      description: "Daftar proyek Vanillate yang disetujui pada Remote MCP.",
      mimeType: "application/json",
    },
    async (uri) => ({
      contents: [
        {
          uri: uri.href,
          mimeType: "application/json",
          text: JSON.stringify(await fetchProjectsList(), null, 2),
        },
      ],
    }),
  );

  server.registerResource(
    "hub_status",
    "vanillate://status",
    {
      description: "Status ketersediaan live Hub lokal Vanillate.",
      mimeType: "application/json",
    },
    async (uri) => ({
      contents: [
        {
          uri: uri.href,
          mimeType: "application/json",
          text: JSON.stringify(await fetchStatus(), null, 2),
        },
      ],
    }),
  );

  server.registerResource(
    "project_map",
    new ResourceTemplate("vanillate://projects/{project}/map", {
      list: async () => ({
        resources: projectIds.map((id) => ({
          uri: `vanillate://projects/${id}/map`,
          name: `${id} map`,
          mimeType: "application/json",
        })),
      }),
    }),
    {
      description: "Peta arsitektur (node, relasi, event terbaru) untuk proyek tertentu.",
      mimeType: "application/json",
    },
    async (uri, {project}) => {
      const target = String(project);
      if (!projectIds.includes(target)) {
        throw new Error(`Proyek '${target}' tidak disetujui.`);
      }
      const data = await fetchMap(target);
      return {
        contents: [
          {
            uri: uri.href,
            mimeType: "application/json",
            text: JSON.stringify(data, null, 2),
          },
        ],
      };
    },
  );

  server.registerPrompt(
    "project_briefing",
    {
      description: "Susun ringkasan arsitektur otoritatif untuk proyek Vanillate sebelum mulai bekerja.",
      argsSchema: {
        project: projectEnum,
        focus: z.string().trim().max(100).optional(),
      },
    },
    async ({project, focus}) => {
      const focusNote = focus ? ` dengan fokus khusus pada '${focus}'` : "";
      return {
        messages: [
          {
            role: "user",
            content: {
              type: "text",
              text: [
                `Susun briefing teknis ringkas untuk proyek '${project}'${focusNote}.`,
                `1. Panggil get_hub_status() untuk memastikan kondisi Hub lokal.`,
                `2. Panggil get_project_map(project='${project}') atau get_project_context(project='${project}', query='${focus || project}') untuk memetakan modul dan spesifikasi.`,
                `3. Pisahkan sumber otoritatif (USER_DECISION, APPROVED_SPECIFICATION) dari observasi turunan (TECHNICAL_OBSERVATION, OLLAMA_OBSERVATION) serta tandai node yang perlu verifikasi ulang di Git.`,
              ].join("\n"),
            },
          },
        ],
      };
    },
  );

  server.registerPrompt(
    "impact_review",
    {
      description: "Telusuri komponen terkait, bukti relasi, dan perubahan terbaru sebelum mengubah suatu area.",
      argsSchema: {
        project: projectEnum,
        area: z.string().trim().min(1).max(100),
      },
    },
    async ({project, area}) => ({
      messages: [
        {
          role: "user",
          content: {
            type: "text",
            text: [
              `Lakukan impact review untuk area '${area}' pada proyek '${project}'.`,
              `1. Panggil get_project_context(project='${project}', query='${area}', limit=10).`,
              `2. Untuk setiap resource ID utama yang cocok, panggil get_resource(project='${project}', resource_id=...) untuk memeriksa link masuk/keluar, bukti, dan perubahan terbaru.`,
              `3. Ringkas modul terdampak, spesifikasi terkait, dan berkas yang harus diverifikasi langsung di Git.`,
            ].join("\n"),
          },
        },
      ],
    }),
  );

  return server;
}
