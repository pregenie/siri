// The live console works without a node. Model bytes enter a separate cache only
// after the user requests them and their pinned SHA-256 has been checked.
const root = self.registration.scope;
const prefix = "siri-shell-" + new URL(root).pathname + "-";
const shell = prefix + "workspace-v25-sifris";
const files = [
  "./",
  "live/investigation.js", "live/research-ui.js",
  "live/analysis.js",
  "live/efficiency.js", "live/engine-policy.json",
  "live/guide.js", "live/guide-rules.json", "live/platform.json",
  "live/attachments.js", "live/reasoning.js", "live/followup.js", "live/personal.js", "live/workspace.js", "live/workspace-auth.js", "live/workspace.css",
  "live/dictation.js", "live/messages.js", "live/messages.css", "live/siri_olm.js", "live/siri_olm_bg.wasm",
  "manifest.json",
  "favicon.png",
  "logo.jpeg",
  "live/",
  "live/index.html",
  "live/device.js",
  "live/capture.js",
  "live/sensors.js",
  "live/discovery.js",
  "live/capabilities.js",
  "live/capability-panel.js",
  "live/audio-worklet.js",
  "live/models.js",
  "live/install-model.js",
  "live/assets.json",
];
const assets = root + "live/assets/";
const urls = files.map((file) => new URL(file, root).href);
const publicUrls = ["app.html", "site/home.css", "site/home.js", "site/inter.woff2", "site/mark.svg", "site/siri-192.png", "site/siri-512.png"]
  .map((file) => new URL(file, root).href);
self.addEventListener("install", (event) => {
  event.waitUntil(
    (async () => {
      const cache = await caches.open(shell);
      await cache.addAll(urls.map((url) => new Request(url, { cache: "reload" })));
      // Only the public site has an introduction. Desktop and standalone exports start at ./.
      const manifest = await cache.match(new URL("manifest.json", root));
      if ((await manifest.json()).start_url === "./app.html") {
        await cache.addAll(publicUrls.map((url) => new Request(url, { cache: "reload" })));
      }
      await self.skipWaiting();
    })(),
  );
});
self.addEventListener("activate", (event) => {
  event.waitUntil(
    (async () => {
      for (const name of await caches.keys()) {
        if (name.startsWith(prefix) && name !== shell) await caches.delete(name);
      }
      await self.clients.claim();
    })(),
  );
});
self.addEventListener("fetch", (event) => {
  const request = event.request;
  if (request.method !== "GET") return;
  if (request.url.startsWith(assets)) {
    event.respondWith(
      (async () => {
        const cache = await caches.open("siri-models-" + assets);
        return (await cache.match(request)) || new Response("", { status: 404 });
      })(),
    );
    return;
  }
  const url = new URL(request.url);
  url.search = "";
  url.hash = "";
  if (urls.includes(url.href) || publicUrls.includes(url.href))
    event.respondWith(
      (async () => {
        const cache = await caches.open(shell);
        return (await cache.match(url.href)) || fetch(request);
      })(),
    );
});
