import fs from "node:fs";
import { applyApiHeaders, enforceFetchIsolation, readAdminSession } from "./_lib/session.mjs";

let cachedBundle = null;

function loadBundle() {
  if (!cachedBundle) {
    const portalsPath = new URL("../hub/catalog/portals.json", import.meta.url);
    const atlasPath = new URL("../hub/catalog/vanillate.json", import.meta.url);
    cachedBundle = {
      portals: JSON.parse(fs.readFileSync(portalsPath, "utf8")),
      atlas: JSON.parse(fs.readFileSync(atlasPath, "utf8"))
    };
  }
  return cachedBundle;
}

export function handlerFor(env = process.env) {
  return async function handler(req, res) {
    applyApiHeaders(res);
    if (!enforceFetchIsolation(req, res)) return;
    if (req.method !== "GET") {
      res.setHeader("Allow", "GET");
      return res.status(405).end();
    }
    const user = readAdminSession(req, env);
    if (!user) {
      return res.status(401).json({ error: "Autentikasi admin diperlukan." });
    }
    const bundle = loadBundle();
    return res.status(200).json(bundle);
  };
}

export default handlerFor();
