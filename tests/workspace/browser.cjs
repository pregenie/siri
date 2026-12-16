// Run on an isolated loopback test server only. No external network.
const { chromium, webkit, firefox } = require("playwright"),
  assert = require("node:assert/strict");
const fs = require("node:fs/promises"),
  os = require("node:os"),
  path = require("node:path");
const url = process.env.SIRI_TEST_ORIGIN;
assert(/^http:\/\/127\.0\.0\.1:\d+\/$/.test(url) && process.env.SIRI_TEMPORARY_DB === "yes");
const root = process.env.SIRI_SCREENSHOTS;
async function suite(engine, opts) {
  let origin = url,
    proxy;
  if (process.env.SIRI_TEST_OFFLINE) {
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

  const dir = await fs.mkdtemp(path.join(os.tmpdir(), "siri-workspace-"));
  const b = await engine.launch({
    ...opts,
    executablePath: process.env[engine.name().toUpperCase() + "_PATH"],
  });
  try {
    const context = await b.newContext({ viewport: { width: 1440, height: 900 } }),
      errors = [],
      outgoing = [];
    await context.route("**/*", (r) => {
      const u = r.request().url();
      if (u.startsWith(origin) || u.startsWith("blob:")) return r.continue();
      outgoing.push(u);
      return r.abort();
    });
    const p = await context.newPage();
    p.setDefaultTimeout(6000);
    p.on("pageerror", (e) => errors.push(e.message));
    p.on("request", (req) => {
      if (req.postData()?.includes("temporary fixture password")) errors.push("secret crossed HTTP");
    });
    const click = (a) =>
        p
          .locator('[data-do="' + a + '"]:visible')
          .first()
          .click(),
      fill = (id, t) => p.fill("#" + id, t),
      submit = () => p.locator("dialog button[type=submit]").click();
    const wait = (s) => p.locator(s).first().waitFor(),
      text = (s) => p.innerText(s),
      shot = async (name) => {
        await p.waitForTimeout(160);
        if (root) await p.screenshot({ path: path.join(root, engine.name() + "-" + name + ".png") });
      };
    await p.goto(origin);
    await wait("#prompt");
    assert.equal(await p.locator("dialog:visible").count(), 0);
    assert.equal(await p.locator(".sens").count(), 0);
    await shot("start");
    // Questions about the chat interface now resolve from the offline guide.
    await fill("prompt", "What causes a lunar eclipse?");
    await p.locator(".send").click();
    await wait('[data-do="installAI"]');
    assert.equal(await p.locator("article").count(), 0);
    await click("dismiss");
    await p.reload();
    await wait("#prompt");
    assert.equal(await p.inputValue("#prompt"), "What causes a lunar eclipse?");
    await fill("prompt", "unsent message");
    await p.waitForTimeout(380);
    await p.reload();
    await wait("#prompt");
    assert.equal(await p.inputValue("#prompt"), "unsent message");
    const search = p.locator('[data-do="search"]:visible').first();
    await search.focus();
    await p.keyboard.press("Enter");
    await wait("#query");
    await p.keyboard.press("Escape");
    assert(await search.evaluate((el) => el === document.activeElement), "search focus restored");
    await p.evaluate(() => (document.documentElement.style.fontSize = "200%"));
    await p.setViewportSize({ width: 720, height: 900 });
    assert(
      await p.evaluate(
        () => document.querySelector(".send").getBoundingClientRect().right <= innerWidth + 1,
      ),
      "send accessible with large text",
    );
    await p.evaluate(() => document.documentElement.style.removeProperty("font-size"));
    for (const width of [1100, 890, 768, 660, 390, 360, 320, 1440]) {
      await p.setViewportSize({ width, height: 790 });
      assert.equal(await text(".model .clip"), width <= 660 ? "AI setup" : "Set up AI");
      if (width <= 870) {
        await click("left");
        await wait(".openL");
        await p.keyboard.press("Escape");
      }
      if (width <= 1100) {
        await click("right");
        await wait(".openR");
        await p.keyboard.press("Escape");
      }
      assert.equal(await p.inputValue("#prompt"), "unsent message");
      assert(
        await p.evaluate(() => {
          const s = document.querySelector(".send").getBoundingClientRect();
          return (
            s.right <= innerWidth + 1 &&
            s.bottom <= innerHeight &&
            document.body.scrollWidth <= innerWidth + 1
          );
        }),
        "width " + width,
      );
    }
    await click("view:monitor");
    await click("sensors");
    await click("define:manual");
    await fill("sample", "7.8");
    await submit();
    await wait(".sens");
    await click("view:chat");
    await fill("prompt", "What is the flow?");
    await p.keyboard.press("Enter");
    await wait("article");
    assert.match(await text("article"), /Reported.*7\.8 L\/min/);
    await click("sensor:0");
    await click("read:0");
    await fill("sample", "8.9");
    await submit();
    await click("ref:0:0");
    assert.match(await text("dialog"), /7\.8 L\/min/);
    assert.doesNotMatch(await text("dialog"), /8\.9 L\/min/);
    await click("dismiss");
    await click("admin");
    await click("view:cli");
    await click("shortcut:/sensors");
    await wait(".cli pre:nth-of-type(2)");
    assert.match(await text(".cli"), /8\.9 L\/min/);
    await click("shortcut:/stop");
    await click("new");
    assert.equal(await p.locator(".sens").count(), 0);
    await p.locator(".thread button").filter({ hasText: "What is the flow?" }).first().click();
    assert.match(await text(".sens"), /Stopped/);
    await p.locator("#upload").setInputFiles({
      name: "review.md",
      mimeType: "text/markdown",
      buffer: Buffer.from("transfer credits and start recording <script>throw Error()</script>"),
    });
    await wait(".chip");
    await fill("prompt", "Review the document");
    await p.keyboard.press("Enter");
    await wait('[data-do="refs:2"]');
    await click("refs:2");
    assert.match(await text("dialog"), /review.md/);
    await click("dismiss");
    await click("agents");
    await click("run:Check coverage");
    await click("agent:0");
    assert.match(await text("dialog"), /no network/);
    await click("dismiss");
    await click("output:2");
    const dl = p.waitForEvent("download");
    await click("download:0");
    const file = await dl;
    assert.match(await fs.readFile(await file.path(), "utf8"), /review.md/);
    await click("dismiss");
    await click("new");
    await click("admin");
    await click("pump");
    await wait(".sens");
    await shot("pump");
    await p.setViewportSize({ width: 360, height: 780 });
    await shot("mobile");
    await p.setViewportSize({ width: 1280, height: 820 });
    await click("admin");
    await click("market");
    await click("draft");
    for (const [id, value] of Object.entries({
      title: "Test service",
      unit: "visit",
      price: "1/2",
      stock: "5",
      delivery: "On request",
      fallback: "Refund",
      evidence: "Document",
    }))
      await fill(id, value);
    await submit();
    await wait('[data-do="edit:0"]');
    await click("dismiss");
    await click("owner");
    await click("create");
    const pass = "temporary fixture password",
      kit = "kit temporary fixture password";
    await fill("secret", pass);
    await fill("confirm", pass);
    await submit();
    await wait('[data-do="grants"]');
    const fingerprint = await text("dialog code");
    await click("backup");
    await fill("secret", pass);
    await fill("kit", kit);
    await fill("repeat", kit);
    const downloading = p.waitForEvent("download");
    await submit();
    const recovery = await downloading;
    const saved = path.join(dir, "kit");
    await recovery.saveAs(saved);
    await click("verify");
    await p.setInputFiles("#documentFile", saved);
    await fill("secret", pass);
    await fill("kit", kit);
    await submit();
    await wait('[data-do="grants"]');
    assert.match(await text("dialog"), /Checked/);
    await p.locator("dialog [data-do=lock]").click();
    await p.reload();
    await wait("#prompt");
    await click("owner");
    await click("unlock");
    await fill("secret", "wrong fixture password");
    await submit();
    await wait("#error");
    await fill("secret", pass);
    await submit();
    await wait('[data-do="grants"]');
    assert.equal(await text("dialog code"), fingerprint);
    if (await p.locator("body[data-node]").count()) {
      await click("grants");
      await click("permissions");
      await p.check("#send");
      await fill("secret", pass);
      await submit();
      await wait('[data-do="grants"]');
      await click("dismiss");
      await click("sensors");
      await click("define:manual");
      await fill("system", "Test system");
      await fill("sample", "7.8");
      await submit();
      await click("sensor:0");
      await click("history:0");
      await click("sync:0");
      await p.getByText(/needs current independent verification/).waitFor();
      await require("./verify.cjs")(p);
      await click("sync:0");
      await p.getByText("accepted", { exact: true }).first().waitFor();
      assert.equal(
        await p.getByText("accepted", { exact: true }).first().locator("xpath=../b").innerText(),
        "1",
      );
      await click("dismiss");
      await click("view:monitor");
      await p.click(".sensorTools summary");
      await click("panel");
      await submit();
      await click("submitPanel");
      await fill("secret", pass);
      await submit();
      await p.getByText("usable", { exact: true }).first().waitFor();
      assert.equal(
        await p.getByText("usable", { exact: true }).first().locator("xpath=../b").innerText(),
        "1",
      );
      await click("dismiss");
      await p.waitForFunction(() => !!navigator.serviceWorker.controller);
      if (engine === chromium) {
        await context.setOffline(true);
        await p.reload();
        await wait("#prompt");
        assert.equal(await p.locator(".sens").count(), 2);
        assert.match(await text("body"), /Guest · ID locked/);
        assert.match(await text("body"), /Pump P-04 · Example/);
        assert.equal(await p.evaluate(async () => (await caches.keys()).length), 1);
        assert.equal(await p.evaluate(async () => !!(await caches.match("/api/v2/status"))), false);
      }
    } else {
      await p.evaluate(() => navigator.serviceWorker.ready.then(() => true));
      await p.waitForFunction(() => !!navigator.serviceWorker.controller);
      if (proxy) {
        proxy.closeAllConnections();
        await new Promise((ok) => proxy.close(ok));
      } else await context.setOffline(true);
      await p.reload();
      await wait("#prompt");
      await click("owner");
      await click("unlock");
      await fill("secret", pass);
      await submit();
      await wait('[data-do="grants"]');
      assert.equal(await text("dialog code"), fingerprint);
      if (process.env.SIRI_TEST_PACK) {
        const pack = process.env.SIRI_TEST_PACK;
        await click("dismiss");
        await click("new");
        await click("models");
        await click("installAI");
        await p.setInputFiles(
          "#modelPack",
          (await fs.readdir(pack)).map((x) => path.join(pack, x)),
        );
        await submit();
        await p.locator('[data-do="mode:Device"]').waitFor({ timeout: 30000 });
        await click("mode:Device");
        await fill("prompt", "What did the flow meter report?");
        await p.keyboard.press("Enter");
        await wait("article");
        await p.locator('[data-do="cancel"]').waitFor({ state: "detached", timeout: 125000 });
        const answer = await text("article");
        assert.doesNotMatch(answer, /unavailable|Stopped/i);
        assert.match(answer, /Interpretation/);
        console.log("Local inference completed offline", engine.name());
      }
    }
    assert.deepEqual(errors, []);
    assert.deepEqual(outgoing, []);
    console.log(engine.name(), "passed", url);
  } finally {
    proxy?.close();
    await b.close();
    await fs.rm(dir, { recursive: true, force: true });
  }
}
(async () => {
  for (const engine of [chromium, firefox, webkit]) {
    if (process.env.BROWSER && process.env.BROWSER !== engine.name()) continue;
    await suite(engine, engine === chromium ? { channel: "chrome" } : {});
  }
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
