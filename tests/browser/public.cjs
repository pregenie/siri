// Run with Playwright and a Sifris Python environment. Only loopback test data and trial units.
const assert = require("node:assert/strict");
const { chromium, firefox, webkit } = require("playwright");
const { spawn } = require("node:child_process");
const { once } = require("node:events");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const http = require("node:http");

async function listen(server) {
  server.listen(0, "127.0.0.1");
  await once(server, "listening");
  return "http://127.0.0.1:" + server.address().port;
}
async function test(engine, origin) {
  const browser = await engine.launch();
  const errors = [],
    calls = [];
  const user = "test_" + engine.name();
  async function open(width) {
    const p = await browser.newPage({ viewport: { width, height: 855 }, reducedMotion: "reduce" });
    p.setDefaultTimeout(9000);
    p.on("pageerror", (e) => errors.push(e.message));
    p.on("request", (req) => {
      if (req.url().startsWith("blob:")) return;
      if (new URL(req.url()).origin !== origin) errors.push("Unexpected destination");
      if ((req.postData() || "").includes("never send this passphrase")) errors.push("Passphrase sent");
      if (req.url().includes("/api/public/")) calls.push(req.url().split("/").pop());
    });
    return p;
  }
  const p = await open(1190);
  const click = (page, selector) => page.locator(selector).first().click();
  async function login(page, join) {
    await page.goto(origin);
    await click(page, '.actions a[href="./public.html"]');
    await page.locator(".publicBrand").waitFor();
    assert.equal(await page.locator(".publicBrand").innerText(), "AI We Own");
    assert.equal(await page.title(), "Sifris Public · AI We Own");
    assert.match(await page.locator(".publicLogin h1").innerText(), /Sifris Public/);
    if (join) await click(page, "#changeLogin");
    await page.fill("#public-login input[name=name]", user);
    await page.fill("#public-login input[name=secret]", "never send this passphrase");
    await click(page, "#public-login button");
    await page.waitForSelector("#public-settings");
    assert(await page.evaluate(() => document.documentElement.scrollWidth === innerWidth));
    assert(await page.locator("#modal").evaluate((el) => el.scrollWidth === el.clientWidth));
  }
  try {
    await login(p, true);
    await p.fill("[name=cap]", "20");
    await click(p, "#public-settings button[type=submit]");
    await p.waitForSelector("#modal[open]", { state: "hidden" });
    await p.fill("#prompt", "Describe the test entry.");
    await click(p, ".send");
    await p.waitForSelector("#public-send");
    assert(!calls.includes("confirm"));
    await click(p, "#public-send button[type=submit]");
    await p.waitForSelector("article.reply");
    assert.match(await p.innerText("article.reply"), /synthetic answer/);
    await click(p, ".model");
    await p.getByText("History and portability").click();
    assert(!calls.includes("archive"));
    p.once("dialog", (d) => d.accept());
    await click(p, "[data-do=public-backup]");
    await p.waitForSelector("#modal[open]", { state: "hidden" });
    assert.equal(calls.filter((x) => x === "archive").length, 1);
    await click(p, "[data-do=files]");
    await click(p, "[data-do=transfer]");
    await p.fill("#transfer-out input", "temporary transfer passphrase");
    const downloading = p.waitForEvent("download");
    await click(p, "#transfer-out button[type=submit]");
    const encrypted = fs.readFileSync(await (await downloading).path());
    assert(!encrypted.includes("synthetic answer"));
    await click(p, ".model");
    await click(p, "[data-do=public-logout]");
    await p.waitForSelector("#public-login");
    const mobile = await open(390);
    await login(mobile, false);
    await mobile.getByText("History and portability").click();
    await click(mobile, "[data-do=public-restore]");
    await mobile.waitForSelector("article.reply");
    assert.match(await mobile.innerText("article.reply"), /synthetic answer/);
    await mobile.goto(origin + "/app.html");
    await mobile.waitForSelector("#prompt");
    assert.equal(await mobile.locator("article.reply").count(), 0);
    await mobile.setViewportSize({ width: 1260, height: 825 });
    await click(mobile, "[data-do=files]");
    await click(mobile, "[data-do=transfer]");
    await mobile.setInputFiles("#transfer-in input[type=file]", {
      name: "copy.json",
      mimeType: "application/json",
      buffer: encrypted,
    });
    await mobile.fill("#transfer-in input[type=password]", "temporary transfer passphrase");
    await click(mobile, "#transfer-in button[type=submit]");
    await mobile.waitForSelector("article.reply");
    assert.match(await mobile.innerText("article.reply"), /synthetic answer/);
    await p.goto(origin);
    await click(p, '#earn a[href="./public.html#earn"]');
    await p.fill("#public-login input[name=name]", user);
    await p.fill("#public-login input[name=secret]", "never send this passphrase");
    await click(p, "#public-login button");
    await p.getByText("Verified earnings").waitFor();
    assert.match(await p.innerText("#modal"), /No real work/);
    await p.getByText("Join the contributor program").click();
    await p.selectOption("#public-interest select","review");
    await click(p,"#public-interest button[type=submit]");
    await p.locator('[data-do="public-interest:withdraw"]').waitFor({state:"attached"});
    await p.getByText("Join the contributor program").click();
    await click(p,'[data-do="public-interest:withdraw"]');
    await p.locator("#public-interest").waitFor({state:"attached"});
    assert.equal(calls.filter(n=>n==="interest").length,2);
    assert(!calls.includes("offer"));
    await click(p, '#modal [data-do="public-propose"]');
    await p.fill("#public-propose input[name=topic]","Test finding");
    await p.fill("#public-propose textarea","Test results and supporting evidence");
    await p.check("#public-propose input[name=consent]");
    await click(p,"#public-propose button[type=submit]");
    await click(p,'[data-do^="public-withdraw:"]');
    await p.locator('[data-do^="public-withdraw:"]').waitFor({state:"detached"});
    assert.deepEqual(errors, []);
    console.log(engine.name(), "signed trial, receipt, encrypted restore, transfer, contributor request and withdrawal passed");
  } catch (e) {
    console.error(engine.name(), errors, calls, (await p.innerText("body")).slice(-230));
    throw e;
  } finally {
    await browser.close();
  }
}

(async () => {
  const provider = http.createServer((req, res) => {
    let body = "";
    req.on("data", (chunk) => (body += chunk));
    req.on("end", () => {
      assert.equal(req.url, "/v1/chat/completions");
      assert.equal(JSON.parse(body).model, "sample");
      res.writeHead(200, { "Content-Type": "application/json" });
      res.end(JSON.stringify({ model: "sample", choices: [{ message: { content: "synthetic answer" } }] }));
    });
  });
  const endpoint = await listen(provider);
  const probe = http.createServer();
  const origin = await listen(probe);
  probe.close();
  const directory = fs.mkdtempSync(path.join(os.tmpdir(), "siri-test-"));
  const config = path.join(directory, "config.json");
  fs.writeFileSync(
    config,
    JSON.stringify({
      origin,
      directory,
      trial: true,
      models: [
        {
          kind: "hosted",
          name: "fixture",
          engine: "compatible",
          label: "Fixture",
          model: "sample",
          revision: "unit",
          license: "test",
          origin: endpoint,
          price: 7,
        },
      ],
    }),
  );
  const child = spawn(process.env.PYTHON || "python3", ["-m", "siri.hosted", config, "serve"], {
    stdio: "inherit",
  });
  try {
    for (let i = 0; i < 100; i++) {
      if (child.exitCode != null) throw Error("Public test host stopped");
      try {
        if ((await fetch(origin)).ok) break;
      } catch {}
      await new Promise((r) => setTimeout(r, 100));
    }
    for (const engine of [chromium, firefox, webkit]) await test(engine, origin);
  } finally {
    if (child.exitCode == null) {
      child.kill();
      await once(child, "exit");
    }
    provider.close();
    fs.rmSync(directory, { recursive: true, force: true });
  }
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
