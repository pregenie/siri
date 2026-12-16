// Disposable browser. SIRI_TEST_DESKTOP exercises an installed engine, no model downloads.
const { chromium, firefox, webkit } = require("playwright");
const assert = require("node:assert/strict");
const url = process.env.SIRI_TEST_ORIGIN;
const desktop = !!process.env.SIRI_TEST_DESKTOP;
assert(/^http:\/\/127\.0\.0\.1:\d+\/$/.test(url) && (desktop || process.env.SIRI_TEMPORARY_DB === "yes"));
async function run(engine) {
  const browser = await engine.launch();
  try {
    const p = await browser.newPage({ viewport: { width: 1280, height: 850 } }),
      requests = [],
      errors = [],
      outgoing = [];
    p.setDefaultTimeout(8500);
    p.on("pageerror", (e) => errors.push(e.message));
    await p.route("**/*", (route) => {
      const req = route.request();
      if (!req.url().startsWith(url) && !req.url().startsWith("blob:")) {
        outgoing.push(req.url());
        return route.abort();
      }
      if (req.method() === "POST") {
        if (req.url() !== url + "api/desktop/answer") errors.push(req.url());
        else requests.push(req.postDataJSON());
      }
      return route.continue();
    });
    if (!desktop)
      await p.addInitScript(() => {
        window.prompts = [];
        window.LanguageModel = {
          availability: async () => "available",
          create: async () => ({
            prompt: async (text) => {
              window.prompts.push(text);
              return "Local interpretation of " + text.slice(-45);
            },
            destroy() {},
          }),
        };
        window.Accelerometer = class extends EventTarget {
          start() {
            window.accel = this;
          }
          stop() {
            window.accel = null;
          }
        };
      });
    const click = (action) =>
      p
        .locator('[data-do="' + action + '"]:visible')
        .first()
        .click();
    const submit = () => p.locator("dialog button[type=submit]").click();
    const shot = async (name) => {
      if (process.env.SIRI_SCREENSHOTS)
        await p.screenshot({
          path: process.env.SIRI_SCREENSHOTS + "/" + engine.name() + "-" + name + ".png",
        });
    };
    const finished = async () => {
      await p.waitForFunction(() => !currentTask && R.logs.at(-1)?.localAnswer, undefined, {
        timeout: 120000,
      });
      console.log(engine.name(), (await p.evaluate(() => R.logs.at(-1).parts.at(-1).text)).slice(0, 165));
    };
    const ask = async (question) => {
      const n = await p.evaluate(() => R.logs.length);
      await p.fill("#prompt", question);
      await p.locator(".send").click();
      await p.waitForFunction((n) => R.logs.length === n + 1, n);
      await finished();
    };
    const latest = () => (desktop ? JSON.stringify(requests.at(-1)) : p.evaluate(() => prompts.at(-1)));
    const manual = async (system, sample) => {
      await click("sensors");
      await click("define:manual");
      await p.fill("#system", system);
      await p.fill("#name", "Pressure");
      await p.fill("#unit", "kPa");
      await p.fill("#sample", sample);
      await submit();
    };
    await p.goto(url);
    await p.waitForSelector("#prompt");
    if (desktop) await p.waitForFunction(() => !!computerModel());
    await ask("Please remember that my favorite fruit is mango. Repeat it.");
    if (desktop) assert.deepEqual(Object.keys(requests[0]).sort(), ["model", "question"]);
    await ask("What fruit did I say was my favorite?");
    assert.match(await latest(), /mango/i);
    await click("right");
    await click("memory");
    await click("forget");
    await ask("Write just the word hello.");
    assert.doesNotMatch(await latest(), /mango/i);
    await click("new");
    await p.fill("#prompt", "Keep this draft untouched.");
    await manual("Oak unit", "967.25");
    await manual("Pine unit", "118.45");
    await p.waitForSelector("#readings .sens");
    assert.doesNotMatch(await p.innerText("#readings"), /Oak unit|967.25/);
    await shot("monitor");
    await p.setViewportSize({ width: 350, height: 780 });
    const fits = () =>
      p.evaluate(
        () =>
          document.body.scrollWidth <= innerWidth + 1 &&
          document.querySelector("#feed").scrollWidth <=
            document.querySelector("#feed").clientWidth + 1 &&
          (!modal.open || modal.scrollWidth <= modal.clientWidth + 1),
      );
    assert(await fits(), "mobile monitor");
    await shot("monitor-phone");
    const selectedId = await p.inputValue("#systemChoice");
    await p.selectOption("#systemChoice", { label: "Oak unit" });
    assert.match(await p.innerText("#readings"), /967.25/);
    assert.doesNotMatch(await p.innerText("#readings"), /Pine unit|118.45/);
    await p.selectOption("#systemChoice", selectedId);
    await p.locator('[data-do^="analyze:"]').click();
    await p.waitForSelector("#evidenceReview");
    assert.match(await p.innerText("dialog"), /118.45/);
    assert.doesNotMatch(await p.innerText("dialog"), /Oak unit|967.25/);
    assert(await fits(), "mobile evidence review");
    await shot("review-phone");
    await p.fill("#analysisQuestion", "What is the pressure? Give the reading and unit.");
    await submit();
    await finished();
    assert.match(await latest(), /118.45/);
    assert.doesNotMatch(await latest(), /Oak unit|967.25|mango/i);
    assert.equal(await p.inputValue("#prompt"), "Keep this draft untouched.");
    await p.setViewportSize({ width: 1280, height: 850 });
    await click("view:chat");
    await ask("Compare pressure in Oak unit and Pine unit");
    assert.match(await latest(), /967.25/);
    assert.match(await latest(), /118.45/);
    await ask("What is the capital of Spain?");
    assert.doesNotMatch(await latest(), /967.25|118.45|mango/);
    await click("new");
    await p.setInputFiles("#upload", {
      name: "costs.txt",
      mimeType: "text/plain",
      buffer: Buffer.from(
        "introductory material\n".repeat(1500) + "Freight: $12.10\nFreight: $7.20\nTax: $1.99",
      ),
    });
    await p.waitForSelector(".chip");
    await ask("What is the total freight in this document?");
    assert.match(await latest(), /19.3/);
    const answer = await p.innerText("article");
    assert.match(answer, /lines 1501, 1502/);
    await shot("document");
    await ask("What is the capital of Canada?");
    assert.doesNotMatch(await latest(), /Freight|19.3|costs.txt/);
    for (const [name, bytes] of [
      ["unsupported.pdf", [1]],
      ["bad.txt", [255]],
      ["empty.csv", []],
    ]) {
      await p.setInputFiles("#upload", { name, mimeType: "text/plain", buffer: Buffer.from(bytes) });
      if (name === "unsupported.pdf" && process.env.SIRI_TEST_OFFLINE) {
        await p.getByRole("heading",{name:"Use the local workspace"}).waitFor();
        await click("dismiss");
      } else await p.waitForFunction((name) => document.querySelector("#notice").innerText.includes(name), name);
      assert.equal(await p.evaluate(() => R.pending.length), 0);
    }
    await click("new");
    await click("sensors");
    await click("preview:display");
    await p.waitForSelector("#readings .sens");
    await click("analyze:free");
    await p.waitForSelector("#evidenceReview");
    await submit();
    await p.waitForFunction(
      () => !!document.querySelector("#previewAnswer") && !volatileTask,
      undefined,
      { timeout: 120000 },
    );
    assert.equal(await p.evaluate(() => R.logs.length), 0);
    await click("dismiss");
    await click("stopall");
    assert.equal(await p.evaluate(() => R.sensors[0].samples.length), 0);
    if (!desktop) {
      await click("new");
      await click("sensors");
      await click("define:manual");
      await p.fill("#system", "Truck");
      await p.selectOption("#kind", "Vehicle");
      await p.fill("#name", "Speed");
      await p.fill("#unit", "km/h");
      await p.fill("#sample", "0");
      await submit();
      await p.getByText("Temporary stop", { exact: true }).waitFor();
      await p.locator('[data-do^="mark:"]').click();
      await p.selectOption("#label", "Parked");
      await submit();
      await p.getByText("Parked · reported", { exact: true }).waitFor();
      await click("sensor:0");
      await click("read:0");
      await p.fill("#sample", "35");
      await submit();
      await p.getByText("Moving", { exact: true }).waitFor();
      await click("stopall");
      await p.getByText("Vehicle state unknown", { exact: true }).waitFor();
      await click("new");
      await click("sensors");
      await p.locator("#otherSensors summary").click();
      await click("checkSensor:acceleration");
      const emit = () =>
        p.evaluate(() => {
          Object.assign(accel, { x: 127.25754, y: 27, z: 38 });
          accel.dispatchEvent(new Event("reading"));
        });
      await p.waitForFunction(() => window.accel);
      await emit();
      assert.equal(await p.evaluate(() => R.sensors.length), 0);
      await click("preview:acceleration");
      await p.waitForFunction(() => window.accel);
      await emit();
      await p.waitForFunction(() => R.sensors.length === 3);
      const assign = async (j, name) => {
        await click("sensor:" + j);
        await click("assign:" + j);
        await p.fill("#system", name);
        await submit();
        await emit();
        const state = await p.evaluate(() =>
          R.sensors.filter((s) => !s.closed).map((s) => [s.system, s.name, s.samples.length]),
        );
        assert.equal(state.length, 3);
        assert.equal(new Set(state.map((s) => s[1])).size, 3);
        assert(state.every((s) => s[0] === name && s[2] === 1));
      };
      await assign(0, "Truck");
      await assign(3, "");
      await click("analyze:free");
      await p.waitForSelector("#evidenceReview");
      await submit();
      await p.waitForSelector("#previewAnswer");
      await p.evaluate(() => {
        Object.defineProperty(document, "hidden", { value: true, configurable: true });
        document.dispatchEvent(new Event("visibilitychange"));
      });
      assert.equal(await p.locator("#previewAnswer").count(), 0);
      assert.equal(
        await p.evaluate(async () => {
          await saving;
          return JSON.stringify(await read("guest")).includes("127.25754");
        }),
        false,
      );
    }
    if (!desktop) {
      const shared = [];
      p.on("request", (req) => {
        if (req.url().includes("/api/live/")) shared.push(req.url());
      });
      p.on("websocket", (ws) => shared.push(ws.url()));
      await p.goto(url + "live/");
      await p.getByText("On device", { exact: true }).first().waitFor();
      assert.deepEqual(shared, []);
    }
    assert.deepEqual(errors, []);
    assert.deepEqual(outgoing, []);
    console.log(engine.name(), "local workflows passed");
  } finally {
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
