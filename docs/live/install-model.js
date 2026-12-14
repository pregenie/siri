// Dedicated installer. Its only input is a start signal. No chats, files or identity tokens.
"use strict";
const base = new URL("./assets/", self.location.href).href;
const partSize = 2 * 1024 * 1024;
let received = 0,
  total = 0,
  lastProgress = 0;
function report(stage, force = false) {
  if (force || Date.now() - lastProgress > 140) {
    lastProgress = Date.now();
    self.postMessage({ stage, received, total });
  }
}
function check(ok, message) {
  if (!ok) throw Error(message);
}

let nextRequest = 0;
const pending = new Map();
function authorize(url) {
  return new Promise((resolve) => {
    const request = ++nextRequest;
    pending.set(request, resolve);
    self.postMessage({ provider: new URL(url).origin, request });
  });
}
async function copyPart(file, bytes, start, end, allowFull) {
  for (let attempt = 0; attempt < 3; attempt++) {
    const request = new AbortController();
    const stop = () => request.abort();
    let timer = setTimeout(stop, 45000);
    let copied = 0;
    try {
      await authorize(file.url);
      const response = await fetch(file.url, {
        redirect: "error",
        signal: request.signal,
        credentials: "omit",
        referrerPolicy: "no-referrer",
        headers: end - start === file.size ? {} : { Range: "bytes=" + start + "-" + (end - 1) },
      });
      const whole = response.status === 200 && allowFull;
      check(response.status === 206 || whole, "Model host did not return the requested data.");
      const length = whole ? file.size : end - start;
      const reader = response.body.getReader();
      while (true) {
        clearTimeout(timer);
        timer = setTimeout(stop, 45000);
        const { done, value } = await reader.read();
        if (done) break;
        check(copied + value.length <= length, "Unexpected model size.");
        bytes.set(value, start + copied);
        copied += value.length;
        received += value.length;
        report("Downloading");
      }
      check(length === copied, "The model download was incomplete.");
      return whole;
    } catch {
      received -= copied;
      if (attempt === 2)
        throw Error("Download interrupted. Check your connection or import the model files.");
      await new Promise((resolve) => setTimeout(resolve, 500 * (attempt + 1)));
    } finally {
      clearTimeout(timer);
      request.abort();
    }
  }
}
async function install() {
  const manifest = await (await fetch("./assets.json", { credentials: "omit" })).json();
  const cache = await caches.open("siri-models-" + base);
  const queue = [];
  for (const [name, f] of Object.entries(manifest)) {
    if (!["runtime", "language"].includes(f.group)) continue;
    const url = new URL(f.url);
    check(
      url.protocol === "https:" &&
        ["huggingface.co", "cdn.jsdelivr.net"].includes(url.hostname) &&
        !url.username &&
        !url.password &&
        Number.isSafeInteger(f.size) &&
        f.size > 0 &&
        f.size <= 160000000 &&
        /^[a-f0-9]{64}$/.test(f.sha256) &&
        new URL(name, base).href === base + name,
      "Invalid model manifest.",
    );
    if ((await cache.match(base + name))?.headers.get("X-Checksum") === f.sha256) continue;
    queue.push([name, f]);
    total += f.size;
  }
  report("Downloading", true);
  for (const [name, file] of queue.sort((a, b) => a[1].size - b[1].size)) {
    const bytes = new Uint8Array(file.size);
    const whole = await copyPart(file, bytes, 0, Math.min(partSize, file.size), true);
    if (!whole) {
      let next = partSize;
      async function copy() {
        while (next < file.size) {
          const start = next;
          next += partSize;
          await copyPart(file, bytes, start, Math.min(start + partSize, file.size), false);
        }
      }
      await Promise.all(Array.from({ length: 5 }, copy));
    }
    report("Verifying", true);
    const digest = await crypto.subtle.digest("SHA-256", bytes);
    check(
      Array.from(new Uint8Array(digest), (b) => b.toString(16).padStart(2, "0")).join("") === file.sha256,
      "Model verification failed. The unverified file was discarded.",
    );
    const type = name.endsWith("js")
      ? "text/javascript"
      : name.endsWith(".wasm")
        ? "application/wasm"
        : name.endsWith(".json")
          ? "application/json"
          : "application/octet-stream";
    await cache.put(
      base + name,
      new Response(bytes, { headers: { "Content-Type": type, "X-Checksum": file.sha256 } }),
    );
    report("Downloading", true);
  }
  self.postMessage({ done: true });
}
self.onmessage = ({ data }) => {
  if (data !== "start") return;
  self.onmessage = ({ data }) => {
    pending.get(data.verified)?.();
    pending.delete(data.verified);
  };
  install().catch((e) =>
    self.postMessage({
      error:
        e.name === "QuotaExceededError"
          ? "This browser needs more free storage for the AI model."
          : e.message,
    }),
  );
};
