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
      install(navigator, "permissions", { query: async () => ({ state: "prompt" }) });
      install(
        window,
        "Accelerometer",
        class extends EventTarget {
          start() {
            calls.push("no-device");
            throw new DOMException("Missing", "NotReadableError");
          }
          stop() {
            calls.push("released");
          }
        },
      );
      install(window, "LanguageModel", { availability: async () => "downloadable" });
      install(navigator, "mediaDevices", {
        enumerateDevices: async () => [{ kind: "audioinput", deviceId: "test" }],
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
    await page.getByRole("heading", { level: 1 }).waitFor();
    assert.match(await page.title(), /^AI We Own/);
    assert.equal(await page.locator("header .brand").innerText(), "AI We Own");
    assert.equal(await page.locator("footer .brand").innerText(), "AI We Own");
    assert.match(await page.locator(".hero").innerText(), /Powered by Sifris/i);
    // Fetch decodes gzip before exposing the body, but retains the wire length.
    // Correctly sized synthetic bytes must reach the digest check and fail there.
    const checks = await page.evaluate(async () => {
      const realFetch = window.fetch;
      const assets = await (await realFetch("./live/assets.json")).json();
      const first = Object.values(assets).find(f => ["language", "runtime"].includes(f.group));
      const messages = [];
      try {
        for (const delta of [-1, 1, 0]) {
          window.fetch = (url, options) => String(url).endsWith(".bin")
            ? Promise.resolve(new Response(new Uint8Array(first.size + delta), {
                headers: {"Content-Encoding": "gzip", "Content-Length": "39"},
              }))
            : realFetch(url, options);
          try {
            await SiriCapabilities.importFiles("language", [], {progress() {}});
          } catch (error) {
            messages.push(error.message);
          }
        }
      } finally {
        window.fetch = realFetch;
      }
      return messages;
    });
    assert.match(checks[0], /incomplete/);
    assert.match(checks[1], /exceeds/);
    assert.match(checks[2], /Incorrect file digest/);
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
    await page.locator("#menu").click();
    await page.locator("nav a[href='#learn']").click();
    assert.equal(await page.locator("#menu").getAttribute("aria-expanded"), "false");
    await page.locator(".scope a[href='#my-devices']").click();
    await page.waitForSelector("#my-devices[open]");
    await page.locator(".scope a[href='#earn']").click();
    await page.waitForURL(/#earn$/);
    assert.equal(await page.locator(".actions a[href='./public.html']").count(), 1);
    await page.locator(".actions a[href='#install']").click();
    await page.getByRole("dialog", { name: "Install Sifris" }).waitFor();
    assert.equal(await page.locator("dialog code").count(),0);
    for (const [os, expected] of Object.entries({ios:"Home Screen",mac:"Dock",windows:"Chrome",android:"home screen",linux:"Chrome",chromeos:"Chrome"})) {
      await page.selectOption("#device",os);
      assert.match(await page.innerText("#installSteps"),new RegExp(expected,"i"));
    }
    await page.keyboard.press("Escape");
    await page.locator("dialog").waitFor({ state: "hidden" });
    assert.deepEqual(await page.evaluate(() => calls), []);
    assert.deepEqual(external, []);
    await page.locator(".return a[href='./app.html']").click();
    await page.waitForURL(root + "app.html");
    const button = (action) => page.locator('[data-do="' + action + '"]:visible').first();
    await button("sensors").click();
    await button("checkSensor:mic").waitFor();
    assert.equal(await page.locator('[data-do="preview:acceleration"]').count(), 0);
    assert.equal(await page.locator('[data-do="define:acceleration"]').count(), 0);
    assert.equal(await button("checkSensor:acceleration").isVisible(), false);
    await page.locator("#otherSensors summary").click();
    assert.deepEqual(await page.evaluate(() => calls), []);
    await button("checkSensor:acceleration").click();
    assert.equal(await page.locator('[data-do="checkSensor:acceleration"]').count(), 0);
    assert.deepEqual(await page.evaluate(() => calls.splice(0)), ["no-device", "released"]);
    assert.equal(await page.locator('[data-do="preview:acceleration"]').count(), 0);
    assert.equal(await page.evaluate(() => R.sensors.length), 0);
    await page.keyboard.press("Escape");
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
    await page.locator("#missingGroup summary").click();
    for (const name of ["light", "battery", "location"]) {
      await page.locator('[data-source="' + name + '"] button').click();
    }
    await page.evaluate(() => {
      light.illuminance = 0;
      light.dispatchEvent(new Event("reading"));
      fix({ coords: { latitude: 47, longitude: 0, accuracy: 5 }, timestamp: Date.now() });
    });
    assert.equal(await page.locator(".sensor").count(), 0);
    assert.deepEqual(await page.evaluate(() => calls.splice(0)), ["start", "location", "stop", 42]);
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
    await page
      .locator("#audioStatus")
      .filter({ hasText: /Access denied/ })
      .waitFor();
    assert(await page.locator("#audioToggle").isDisabled());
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
    // Chromium is still offline. Both the public page and its shortcut must reopen.
    if (engine === chromium) {
      await page.goto(root);
      await page.locator(".return a[href='./app.html']").click();
      await page.waitForSelector("#prompt");
    }
    assert.deepEqual(failures, []);
    assert.deepEqual(external, []);
    console.log(engine.name(), "passed");
  } finally {
    await browser.close();
  }
}
// Use Chromium's synthetic media devices to exercise the full stream, not a camera or mic on the host.
async function verifyMedia() {
  const browser = await chromium.launch({
    args: ["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream"],
  });
  try {
    const page = await browser.newPage({ viewport: { width: 375, height: 812 } });
    const errors = [];
    page.on("pageerror", (e) => errors.push(e.message));
    page.setDefaultTimeout(12000);
    await page.addInitScript(() => {
      const media = navigator.mediaDevices;
      const open = media.getUserMedia.bind(media);
      window.tracks = [];
      media.getUserMedia = async (options) => {
        const stream = await open(options);
        tracks.push(...stream.getTracks());
        return stream;
      };
    });
    const click = (action) =>
      page
        .locator('[data-do="' + action + '"]:visible')
        .first()
        .click();
    await page.goto(root + "app.html");
    for (const name of ["mic", "camera"]) {
      await click("sensors");
      await click("checkSensor:" + name);
      await page.waitForSelector('[data-do="preview:' + name + '"]');
      assert(await page.evaluate(() => tracks.length && tracks.every((t) => t.readyState === "ended")));
      assert.equal(await page.evaluate(() => R.sensors.flatMap((s) => s.samples).length), 0);
      await click("preview:" + name);
      await page.waitForFunction((id) => R.sensors.some((s) => s.adapter === id && s.count), name);
      await click("stopall");
      assert(await page.evaluate(() => tracks.every((t) => t.readyState === "ended")));
    }
    await page.goto(root + "live/?room=media-test");
    await page.waitForSelector("#status.online");
    for (const kind of ["audio", "video"]) {
      const button = page.locator("#" + kind + "Toggle");
      await button.click();
      await button.filter({ hasText: /^Start / }).waitFor();
      assert(await page.evaluate(() => tracks.length && tracks.every((t) => t.readyState === "ended")));
      assert.equal(await page.innerText("#" + kind + "Result"), "");
      await button.click();
      await page
        .locator("#" + kind + "Status")
        .filter({ hasText: /sample/ })
        .waitFor();
      await button.click();
      assert(await page.evaluate(() => tracks.every((t) => t.readyState === "ended")));
    }
    assert.deepEqual(errors, []);
    console.log("Camera and microphone checks, sample isolation and release passed");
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
    if (server) await verifyMedia();
  } finally {
    server?.kill();
  }
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
