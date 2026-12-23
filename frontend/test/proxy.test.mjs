import assert from "node:assert/strict";
import test from "node:test";
import proxy from "../api/proxy.mjs";

test("hosted API authenticates reads and keeps the tunnel key server-side", async () => {
  const realFetch = globalThis.fetch;
  process.env.FISHUT_TUNNEL_HOST = "test-tank.trycloudflare.com\n";
  process.env.FISHUT_TUNNEL_TOKEN = "test-key\n";
  const calls = [];
  globalThis.fetch = async (url, options) => {
    calls.push(url);
    assert.equal(options.headers.get("x-fishut-tunnel"), "test-key");
    assert.equal(options.headers.get("x-device-key"), null);
    if (url.endsWith("/auth/me")) return Response.json({ name: "operator" });
    if (url.endsWith("/auth/login")) return Response.json({ name: "operator" }, {
      headers: { "set-cookie": "aquarium_session=test; HttpOnly; SameSite=lax; Path=/" },
    });
    return Response.json([{ id: "tank-1" }]);
  };
  try {
    const base = "https://fishut.example/api/";
    assert.equal((await proxy.fetch(new Request(base + "tanks"))).status, 401);
    assert.equal(calls.length, 0);
    assert.equal((await proxy.fetch(new Request(base + "tanks", {
      headers: { cookie: "aquarium_session=test", "x-device-key": "untrusted" },
    }))).status, 200);
    assert.deepEqual(calls, ["https://test-tank.trycloudflare.com/auth/me", "https://test-tank.trycloudflare.com/tanks"]);
    const login = await proxy.fetch(new Request(base + "auth/login", {
      method: "POST", headers: { origin: "https://fishut.example", "content-type": "application/json" }, body: "{}",
    }));
    assert.equal(login.status, 200);
    assert.match(login.headers.get("set-cookie"), /; Secure/);
    assert.equal((await proxy.fetch(new Request(base + "auth/login", { method: "POST", body: "{}" }))).status, 403);
    assert.equal((await proxy.fetch(new Request(base + "../api/openapi.json"))).status, 404);
  } finally {
    globalThis.fetch = realFetch;
    delete process.env.FISHUT_TUNNEL_HOST;
    delete process.env.FISHUT_TUNNEL_TOKEN;
  }
});
