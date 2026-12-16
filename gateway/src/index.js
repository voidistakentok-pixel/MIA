// MIA gateway: a Cloudflare Worker in front of the API origin.
// Every request (HTTP and WebSocket upgrades) is forwarded to ORIGIN_URL with its path, query,
// method and headers. The cron trigger pings /health so a sleeping free origin wakes up.

export default {
  async fetch(request, env) {
    if (!env.ORIGIN_URL) {
      return new Response("gateway misconfigured: ORIGIN_URL is not set", { status: 503 });
    }
    const incoming = new URL(request.url);
    const target = new URL(incoming.pathname + incoming.search, env.ORIGIN_URL);
    const headers = new Headers(request.headers);
    headers.set("X-Forwarded-Host", incoming.host);
    headers.set("X-Forwarded-Proto", incoming.protocol.replace(":", ""));
    // Pass redirects back to the client so Location headers stay on the gateway domain.
    return fetch(
      new Request(target, {
        method: request.method,
        headers,
        body: request.method === "GET" || request.method === "HEAD" ? undefined : request.body,
        redirect: "manual",
      }),
    );
  },

  async scheduled(_event, env, ctx) {
    if (!env.ORIGIN_URL) return;
    ctx.waitUntil(
      fetch(new URL("/health", env.ORIGIN_URL), { headers: { "User-Agent": "mia-gateway-keepalive" } })
        .then((res) => res.body?.cancel()),
    );
  },
};
