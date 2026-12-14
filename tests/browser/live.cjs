// Run with Playwright installed. All inputs are synthetic. No system device permissions.
const { chromium, firefox, webkit } = require("playwright");
const assert = require("node:assert/strict");
const { spawn } = require("node:child_process");
const { once } = require("node:events");
const root = process.env.SIRI_PWA || "http://127.0.0.1:18431/";
async function run(engine) {
  const browser = await engine.launch({ headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 390, height: 844 } });
    page.setDefaultTimeout(process.env.SIRI_PWA ? 60000 : 12000);
    const failures = [],
      external = [];
    page.on("pageerror", (err) => failures.push(err.message));
    page.on("request", (req) => {
      if (
        req.method() !== "GET" ||
        req.url().includes("/api/") ||
        (!req.url().startsWith(root) && !req.url().startsWith("blob:"))
      )
        external.push(req.url());
    });
    await page.addInitScript(() => {
      const install = (object, key, value) =>
        Object.defineProperty(object, key, { value, configurable: true });
      window.calls = [];
      install(window, "LanguageModel", { availability: async () => "downloadable" });
      install(navigator, "mediaDevices", {
        getUserMedia: async () => {
          calls.push("denied");
          throw new DOMException("No", "NotAllowedError");
        },
      });
      install(navigator, "geolocation", {
        watchPosition(fn) {
          calls.push("location");
          window.fix = fn;
          return 42;
        },
        clearWatch(id) {
          calls.push(id);
        },
      });
      install(navigator, "getBattery", async () =>
        Object.assign(new EventTarget(), { charging: false, level: 0.64 }),
      );
      install(
        window,
        "AmbientLightSensor",
        class extends EventTarget {
          start() {
            calls.push("start");
            window.light = this;
          }
          stop() {
            calls.push("stop");
          }
        },
      );
    });
    await page.goto(root);
    const question = "What is a solar eclipse?";
    await page.fill("#prompt", question);
    await page.locator(".send").click();
    await page.locator('[data-do="installAI"]').waitFor();
    assert.equal(await page.locator("article").count(), 0);
    await page.keyboard.press("Escape");
    assert.equal(await page.inputValue("#prompt"), question);
    assert.deepEqual(await page.evaluate(() => calls), []);
    assert.deepEqual(external, []);
    const link = page.locator('a[href="http://127.0.0.1:8421/"]');
    await page.locator(".model").click();
    await link.waitFor();
    assert.equal(await link.getAttribute("referrerpolicy"), "no-referrer");
    await page.keyboard.press("Escape");
    await page.evaluate(() => {
      Object.defineProperty(navigator, "storage", {
        configurable: true,
        value: { estimate: async () => ({ quota: 1024, usage: 0 }) },
      });
    });
    await page.locator(".send").click();
    await page.getByText(/free browser storage/).waitFor();
    assert.equal(await page.locator("[data-do=installAI]").count(), 0);
    await page.keyboard.press("Escape");
    await page.evaluate(() => {
      Object.assign(window.LanguageModel, {
        availability: async () => "available",
        create: async () => ({
          prompt: async (question) => "Built-in answer to " + question,
          destroy: () => window.calls.push("closed"),
        }),
      });
    });
    await page.locator(".send").click();
    await page.getByText("Built-in answer to " + question, { exact: false }).waitFor();
    assert.deepEqual(await page.evaluate(() => calls.splice(0)), ["closed"]);
    assert.deepEqual(external, []);
    await page.goto(root + "live/?room=sensor-test");
    await page.waitForSelector("#status.online");
    await page.waitForFunction(() => document.querySelector("#get-speech").disabled === false);
    assert.deepEqual(await page.evaluate(() => calls), []);
    if (engine === chromium) await page.context().setOffline(true);
    await page.locator("#sources summary").first().click();
    for (const source of ["Ambient light", "Battery level and charging", "Precise location and speed"]) {
      await page.getByRole("button", { name: "Start " + source, exact: true }).click();
    }
    await page.evaluate(() => {
      light.illuminance = 120;
      light.dispatchEvent(new Event("reading"));
      fix({
        coords: { latitude: 37.8, longitude: -122.4, altitude: null, accuracy: 6 },
        timestamp: Date.now(),
      });
    });
    await page.waitForFunction(() => document.querySelectorAll(".sensor").length === 6);
    assert.match(await page.innerText("#sensors"), /64 %/);
    assert.match(await page.innerText("#sensors"), /120 lux/);
    assert.doesNotMatch(await page.innerText("#sensors"), /altitude/);
    await page.waitForTimeout(1050);
    await page.evaluate(() => {
      light.illuminance = 35;
      light.dispatchEvent(new Event("reading"));
    });
    await page
      .getByText("light changed from 120 to 35 lux. What changed?", { exact: false })
      .first()
      .waitFor();
    await page.locator("#message").fill("What is the current light reading?");
    await page.locator("#send").click();
    await page
      .getByText(/light 35 lux/)
      .first()
      .waitFor();
    await page.locator("#message").fill("What did I just ask?");
    await page.locator("#send").click();
    await page.waitForFunction(() => document.querySelectorAll(".bubble .caption").length === 2);
    assert.match(await page.locator("#chat .bubble").last().innerText(), /current light reading/);
    await page.locator("#audioToggle").click();
    await page.getByText(/Access denied/).waitFor();
    await page.evaluate(() => {
      Object.defineProperty(document, "hidden", { value: true, configurable: true });
      document.dispatchEvent(new Event("visibilitychange"));
      light.illuminance = 700;
      light.dispatchEvent(new Event("reading"));
      fix({ coords: { latitude: 1 }, timestamp: Date.now() });
    });
    assert.deepEqual(await page.evaluate(() => calls), ["start", "location", "denied", "stop", 42]);
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
    await page.reload();
    await page.waitForSelector("#status.online");
    assert.match(await page.innerText("#sensors"), /35 lux/);
    assert.doesNotMatch(await page.innerText("#sensors"), /700 lux/);
    assert.deepEqual(await page.evaluate(() => calls), []);
    await page.locator("#room").fill("separate");
    await page.locator("#roomForm button").click();
    await page.waitForURL(/room=separate/);
    await page.waitForSelector("#status.online");
    assert.equal(await page.locator(".sensor").count(), 0);
    await page.locator("#example").click();
    await page.waitForURL(/room=example-/);
    await page
      .getByText(/pressure changed from 42 to 31/)
      .first()
      .waitFor();
    page.once("dialog", (d) => d.accept());
    await page.locator("#clearRoom").click();
    await page.waitForSelector("#example");
    assert.deepEqual(failures, []);
    assert.deepEqual(external, []);
    console.log(engine.name(), "passed");
  } finally {
    await browser.close();
  }
}
(async () => {
  const server = process.env.SIRI_PWA
    ? null
    : spawn(process.env.PYTHON || "python3", [
        "-u",
        "-m",
        "http.server",
        "18431",
        "--bind",
        "127.0.0.1",
        "--directory",
        "docs",
      ]);
  try {
    if (server) await once(server.stdout, "data");
    for (const engine of [chromium, firefox, webkit]) await run(engine);
  } finally {
    server?.kill();
  }
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
