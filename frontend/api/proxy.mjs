const routes = /^(?:health|auth\/(?:login|logout|me)|tanks(?:\/[\w-]+(?:\/(?:dimensions|sensors|thresholds|forecast|fish|board-lines))?)?|fish\/[\w-]+|readings|alerts(?:\/[\w-]+\/acknowledge)?|sensors\/[\w-]+(?:\/calibrations)?|export\/(?:readings|fish-positions)\.csv|imports\/(?:preview|commit)|disease\/check|simulate\/run|notifications\/(?:config|subscribe|unsubscribe|test))$/;

function error(status, detail) {
  return Response.json({ detail }, { status, headers: { "cache-control": "no-store" } });
}

// Only the server sees the tunnel credential. Validate the existing operator
// session before forwarding aquarium data to a browser outside the sensor PC.
export default {
  async fetch(request) {
    const url = new URL(request.url);
    const path = url.searchParams.get("route") ?? url.pathname.replace(/^\/api\//, "");
    url.searchParams.delete("route");
    const method = request.method;
    if (!routes.test(path) || !["GET", "POST", "PATCH"].includes(method)) return error(404, "Unknown route");
    if (method !== "GET" && request.headers.get("origin") !== url.origin) return error(403, "Invalid origin");
    const host = process.env.FISHUT_TUNNEL_HOST?.trim();
    const token = process.env.FISHUT_TUNNEL_TOKEN?.trim();
    if (!host || !/^[a-z0-9-]+\.trycloudflare\.com$/.test(host) || !token) return error(503, "Fedora connection is not configured");

    const base = `https://${host}`;
    const headers = new Headers({ "x-fishut-tunnel": token });
    for (const name of ["accept", "content-type"]) {
      const value = request.headers.get(name);
      if (value) headers.set(name, value);
    }
    const session = request.headers.get("cookie")?.split(";").map(value => value.trim()).find(value => value.startsWith("aquarium_session="));
    if (session) headers.set("cookie", session);
    const send = (target, init) => fetch(`${base}/${target}`, {
      ...init, headers, redirect: "manual", signal: AbortSignal.timeout(15000),
    });
    try {
      const publicRoute = (path === "health" && method === "GET") || (path === "auth/login" && method === "POST");
      if (!publicRoute && path !== "auth/me") {
        if (!session) return error(401, "Login required");
        const auth = await send("auth/me", { method: "GET" });
        if (auth.status === 401) return error(401, "Login required");
        if (!auth.ok) return error(503, "Fedora authentication unavailable");
      }
      const upstream = await send(`${path}${url.search}`, {
        method, body: method === "GET" ? undefined : await request.arrayBuffer(),
      });
      if (upstream.status >= 300 && upstream.status < 400) return error(502, "Unexpected backend redirect");
      const responseHeaders = new Headers({ "cache-control": "no-store", "x-content-type-options": "nosniff" });
      for (const name of ["content-type", "content-disposition"]) {
        const value = upstream.headers.get(name);
        if (value) responseHeaders.set(name, value);
      }
      if (path === "auth/login" || path === "auth/logout") {
        for (const cookie of upstream.headers.getSetCookie()) {
          responseHeaders.append("set-cookie", /;\s*secure(?:;|$)/i.test(cookie) ? cookie : `${cookie}; Secure`);
        }
      }
      return new Response(upstream.body, { status: upstream.status, headers: responseHeaders });
    } catch {
      return error(503, "Fedora backend is temporarily unavailable");
    }
  },
};
