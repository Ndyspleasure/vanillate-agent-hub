import { applyApiHeaders, enforceFetchIsolation, readAdminSession } from "./_lib/session.mjs";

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
      return res.status(401).json({ authenticated: false });
    }
    return res.status(200).json({ authenticated: true, user });
  };
}

export default handlerFor();
