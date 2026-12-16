// Real model bytes, imported without contacting outside providers.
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
  const errors = [];
  const paths = [...files.values()];
  const downloads = [];
  let origin = url,
    proxy;
  if (process.env.SIRI_TEST_OFFLINE || engine !== chromium) {
    const http = require("node:http");
    proxy = http.createServer((req, res) => {
      if (req.method !== "GET") {
        res.writeHead(403);
        res.end();
        return;
      }
      const dest = new URL(url);
      dest.pathname = new URL(req.url, url).pathname;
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
      downloads.push(url);
      return route.abort();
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
    assert.deepEqual(downloads, []);
    assert.equal(await page.locator("article").count(), 0);
    assert.equal(await page.inputValue("#prompt"), prompt);
    await click("dismiss");
    await page.reload();
    await page.waitForSelector("#prompt");
    assert.equal(await page.inputValue("#prompt"), prompt);
    await page.locator(".send").click();
    await click("installAI");
    await page.waitForSelector("#modelPack");
    await click("dismiss");
    assert.equal(await page.inputValue("#prompt"), prompt);
    await page.locator(".send").click();
    await click("installAI");
    // Same length, bad digest. File paths keep large weights out of Playwright's RPC.
    const temp = fs.mkdtempSync(path.join(require("node:os").tmpdir(), "siri-weights-"));
    const original = paths[0],
      damaged = path.join(temp, path.basename(original));
    const data = fs.readFileSync(original);
    data[0] ^= 1;
    fs.writeFileSync(damaged, data);
    try {
      await page.setInputFiles("#modelPack", [damaged, ...paths.slice(1)]);
      await page.click("#pack [type=submit]");
      await page.getByText(/Incorrect file digest/i).waitFor();
    } finally {
      fs.unlinkSync(damaged);
      fs.rmdirSync(temp);
    }
    assert.equal(await page.inputValue("#prompt"), prompt);
    await page.setInputFiles("#modelPack", paths);
    await page.click("#pack [type=submit]");
    await page.locator("article").first().waitFor({ timeout: 125000 });
    const first = await answer();
    assert.match(first, /Paris/i);
    assert.equal(await page.locator("article").count(), 1);
    assert.deepEqual(downloads, []);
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
    // The verified files live only in this disposable profile. Exercise the
    // real limit, pinned default, busy lease and user-approved cleanup offline.
    await click("view:monitor");
    await page.click(".sensorTools summary");
    await click("packStorage");
    await page.waitForSelector("#packBudget");
    await page.fill("#packLimitMB", "0");
    await page.click("#packBudget [type=submit]");
    await page.locator("#error").filter({ hasText: /limit reached/ }).waitFor();
    assert.equal(await page.evaluate(() => localReady()), true);
    assert.match(await page.evaluate(async () =>
      SiriCapabilities.use("language", async () => {
        try {
          await SiriCapabilities.configure(0, ["language"]);
          return "unexpected eviction";
        } catch (e) { return e.message; }
      })), /busy/);
    await page.check("#cache-language");
    page.once("dialog", (d) => d.accept());
    await page.click("#packBudget [type=submit]");
    await page.waitForFunction(() => !deviceReady && document.querySelector("#packBudget"));
    assert.equal(await page.evaluate(async () => (await SiriCapabilities.inventory()).used), 0);
    assert(await page.evaluate(() => R.logs.some((l) => l.question.includes("Italy"))));
    assert.deepEqual(downloads, []);
    assert.deepEqual(errors, []);
    console.log(
      engine.name(),
      "First question, cancel, damaged import, retry and offline new chat passed.",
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
