// Proses PM2 terpisah dari Agent Hub. Gunakan virtualenv sendiri: .venv-cs
const path = require("node:path");

module.exports = {
  apps: [{
    name: "vanillate-customer-service",
    cwd: __dirname,
    script: path.join(__dirname, ".venv-cs", process.platform === "win32" ? "Scripts/python.exe" : "bin/python"),
    interpreter: "none",
    args: ["-m", "customer_service"],
    instances: 1,
    exec_mode: "fork",
    restart_delay: 3000,
    max_restarts: 20,
    kill_timeout: 20000
  }]
};
