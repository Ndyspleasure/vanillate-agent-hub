// Proses PM2 terpisah dari Agent Hub. Gunakan virtualenv sendiri: .venv-cs
// Dua proses: layanan Customer Service dan tunnel Cloudflare yang meneruskan webhook ke layanan itu.
// Lokasi cloudflared dapat diganti dengan variabel lingkungan CLOUDFLARED_BIN; nama tunnel dengan CS_TUNNEL_NAME.
const path = require("node:path");

const win = process.platform === "win32";
const cloudflared = process.env.CLOUDFLARED_BIN
  || (win ? "C:\\Program Files (x86)\\cloudflared\\cloudflared.exe" : "cloudflared");

module.exports = {
  apps: [
    {
      name: "vanillate-customer-service",
      cwd: __dirname,
      script: path.join(__dirname, ".venv-cs", win ? "Scripts/python.exe" : "bin/python"),
      interpreter: "none",
      args: ["-m", "customer_service"],
      instances: 1,
      exec_mode: "fork",
      restart_delay: 3000,
      max_restarts: 20,
      kill_timeout: 20000
    },
    {
      name: "vanillate-cs-tunnel",
      cwd: __dirname,
      script: cloudflared,
      interpreter: "none",
      args: ["tunnel", "run", process.env.CS_TUNNEL_NAME || "cs-webhook"],
      instances: 1,
      exec_mode: "fork",
      restart_delay: 5000,
      max_restarts: 50
    }
  ]
};
