// Real model bytes, served by test interceptors instead of contacting outside providers.
const { chromium, firefox, webkit } = require("playwright"),
  fs = require("node:fs"),
  path = require("node:path"),
  assert = require("node:assert/strict");
const url = process.env.SIRI_TEST_ORIGIN,
  pack = process.env.SIRI_TEST_PACK;
assert(/^http:\/\/127\.0\.0\.1:\d+\/$/.test(url) && process.env.SIRI_TEMPORARY_DB === "yes" && pack);
const manifest = require("../../docs/live/assets.json");
const files = new Map(
  Object.entries(manifest)
    .filter(([, f]) => ["language", "runtime"].includes(f.group))
    .map(([name, f]) => [f.url, path.join(pack, path.basename(name))]),
);
async function run(engine) {
  let state = "blocked",
    downloads = 0;
  const errors = [];
  function part(url, headers) {
    const file = files.get(url),
      size = fs.statSync(file).size;
    const range = /^bytes=(\d+)-(\d+)$/.exec(headers.range || "");
    const start = range ? Number(range[1]) : 0,
      end = range ? Number(range[2]) : size - 1;
    const body = Buffer.alloc(end - start + 1),
      fd = fs.openSync(file, "r");
    try {
      assert.equal(fs.readSync(fd, body, 0, body.length, start), body.length);
    } finally {
      fs.closeSync(fd);
    }
    if (state === "corrupt") body[0] ^= 1;

    return { body, range, start, end, size };
  }
  let origin = url,
    proxy;
  if (process.env.SIRI_TEST_OFFLINE || engine === webkit) {
    const http = require("node:http");
    proxy = http.createServer((req, res) => {
      if (req.method !== "GET") {
        res.writeHead(403);
        res.end();
        return;
      }
      const dest = new URL(url);
      dest.pathname = new URL(req.url, url).pathname;
      // WebKit's network interception omits dedicated-worker requests. Redirect only
      // the worker transport to this isolated fixture while keeping the pinned manifest.
      if (engine === webkit && dest.pathname === "/live/install-model.js") {
        res.setHeader("Content-Type", "text/javascript");
        res.end(
          'const transport=self.fetch.bind(self); self.fetch=(url,opts)=>transport(url.startsWith("https://")?"/fixture/"+encodeURIComponent(url):url,opts);\n' +
            fs.readFileSync(path.resolve(__dirname, "../../docs/live/install-model.js"), "utf8"),
        );
        return;
      }
      if (engine === webkit && dest.pathname.startsWith("/fixture/")) {
        const asset = decodeURIComponent(dest.pathname.slice(9));
        if (!files.has(asset) || state === "blocked" || req.headers.referer) {
          errors.push("Unexpected request");
          res.writeHead(403);
          res.end();
          return;
        }
        downloads++;
        if (state === "pause") {
          setTimeout(() => res.destroy(), 450);
          return;
        }
        const { body, range, start, end, size } = part(asset, req.headers);
        res.writeHead(range ? 206 : 200, {
          "Content-Type": "application/octet-stream",
          "Content-Length": body.length,
          ...(range ? { "Content-Range": "bytes " + start + "-" + end + "/" + size } : {}),
        });
        res.end(body);
        return;
      }
      http
        .get(dest, (response) => {
          res.writeHead(response.statusCode, response.headers);
          response.pipe(res);
        })
        .on("error", () => {
          res.writeHead(502);
          res.end();
        });
    });
    await new Promise((ok) => proxy.listen(0, "127.0.0.1", ok));
    origin = "http://127.0.0.1:" + proxy.address().port + "/";
  }

  const browser = await engine.launch(engine === chromium ? { channel: "chrome" } : {});
  try {
    const context = await browser.newContext({ viewport: { width: 390, height: 844 } });
    const page = await context.newPage();
    page.setDefaultTimeout(12000);
    page.on("pageerror", (e) => errors.push(e.message));
    await context.route("**/*", async (route) => {
      const req = route.request(),
        url = req.url();
      if (req.method() !== "GET" || req.postData()) {
        errors.push("Unexpected request " + req.method());
        return route.abort();
      }
      if (url.startsWith(origin)) return route.continue();
      if (!files.has(url) || state === "blocked" || req.headers().referer) {
        errors.push("Unapproved model request");
        return route.abort();
      }
      downloads++;
      if (state === "pause") {
        await new Promise((r) => setTimeout(r, 450));
        return route.abort().catch(() => {});
      }
      const { body, range, start, end, size } = part(url, req.headers());
      await route.fulfill({
        status: range ? 206 : 200,
        headers: {
          "Access-Control-Allow-Origin": "*",
          "Content-Type": "application/octet-stream",
          ...(range ? { "Content-Range": "bytes " + start + "-" + end + "/" + size } : {}),
        },
        body,
      });
    });
    const click = (name) =>
      page
        .locator('[data-do="' + name + '"]:visible')
        .first()
        .click();
    const prompt = "What is the capital of France?";
    const send = async (question) => {
      await page.fill("#prompt", question);
      await page.locator(".send").click();
    };
    const answer = async () => {
      await page.locator("article").last().waitFor();
      await page.locator('[data-do="cancel"]').waitFor({ state: "detached", timeout: 125000 });
      const reply = await page.locator("article").last().innerText();
      console.log(engine.name(), reply.slice(0, 210));
      assert.match(reply, /Interpretation/);
      assert.doesNotMatch(reply, /unavailable|no readings|attach a|no evidence/i);
      return reply;
    };
    await page.goto(origin);
    await page.waitForFunction(() => !!navigator.serviceWorker.controller);
    await send(prompt);
    await page.locator("#modal [data-do=installAI]").waitFor();
    assert.equal(downloads, 0);
    assert.equal(await page.locator("article").count(), 0);
    assert.equal(await page.inputValue("#prompt"), prompt);
    await click("dismiss");
    await page.reload();
    await page.waitForSelector("#prompt");
    assert.equal(await page.inputValue("#prompt"), prompt);
    await page.locator(".send").click();
    state = "pause";
    await click("installAI");
    await page.waitForSelector("#installProgress");
    await click("stopInstall");
    await page.waitForSelector("[data-do=installAI]");
    assert.equal(await page.inputValue("#prompt"), prompt);
    state = "corrupt";
    await click("installAI");
    await page
      .getByText(/verification failed/i)
      .waitFor()
      .catch(async (e) => {
        console.log(await page.locator("dialog").innerText(), downloads, errors);
        throw e;
      });
    assert.equal(await page.inputValue("#prompt"), prompt);
    state = "install";
    await click("installAI");
    await page.locator("article").first().waitFor({ timeout: 125000 });
    const first = await answer();
    assert.match(first, /Paris/i);
    assert.equal(await page.locator("article").count(), 1);
    const count = downloads;
    state = "blocked";
    assert.ok(count >= 8);
    if (proxy) {
      proxy.closeAllConnections();
      await new Promise((ok) => proxy.close(ok));
    } else await context.setOffline(true);
    await page.reload();
    await page.waitForSelector("#prompt");
    await page.setViewportSize({ width: 1260, height: 870 });
    await click("new");
    await send("What is the capital of Italy?");
    const second = await answer();
    assert.match(second, /Rome/i);
    assert.equal(downloads, count);
    assert.deepEqual(errors, []);
    console.log(
      engine.name(),
      "First question, cancel, damaged download, retry and offline new chat passed.",
    );
  } finally {
    proxy?.close();
    await browser.close();
  }
}
(async () => {
  for (const engine of [chromium, firefox, webkit])
    if (!process.env.BROWSER || engine.name() === process.env.BROWSER) await run(engine);
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
