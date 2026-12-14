// Controlled API failures and a browser-exposed screen angle. This is not a meter calibration.
const { chromium } = require("playwright"),
  assert = require("node:assert/strict");
const url = process.env.SIRI_TEST_ORIGIN;
assert(/^http:\/\/127\.0\.0\.1:\d+\/$/.test(url) && process.env.SIRI_TEMPORARY_DB === "yes");
async function run() {
  const b = await chromium.launch({ channel: "chrome" });
  try {
    const p = await b.newPage(),
      calls = [],
      errors = [];
    p.setDefaultTimeout(5000);
    p.on("pageerror", (e) => errors.push(e.message));
    p.on("request", (r) => {
      if (r.method() === "POST") calls.push(r.url());
    });
    await p.addInitScript(() => {
      window.testIO = { started: 0, stopped: 0, requests: 0, tracks: 0 };
      window.Accelerometer = class extends EventTarget {
        start() {
          testIO.started++;
          window.sensor = this;
        }
        stop() {
          testIO.stopped++;
        }
      };
      navigator.mediaDevices.getUserMedia = () => {
        testIO.requests++;
        return new Promise((resolve, reject) => {
          window.deny = () => reject(new DOMException("Denied", "NotAllowedError"));
          window.allow = () => resolve({ getTracks: () => [{ stop: () => testIO.tracks++ }] });
        });
      };
    });
    await p.goto(url);
    await p.waitForSelector("#prompt");
    const click = (a) =>
      p
        .locator('[data-do="' + a + '"]:visible')
        .first()
        .click();
    const start = async (name, transient = false) => {
      await click("sensors");
      await click("define:" + name);
      if (transient) await p.selectOption("#retain", "Erase on stop");
      await p.click("dialog button[type=submit]");
      await p.waitForSelector('[data-do="stop:' + name + '"]');
    };
    await click("view:monitor");
    await click("sensors");
    assert.deepEqual(await p.evaluate(() => testIO), {
      started: 0,
      stopped: 0,
      requests: 0,
      tracks: 0,
    });
    await click("dismiss");
    await start("display");
    await p.waitForSelector("#readings .sens");
    console.log("Screen orientation", await p.locator("#readings .sens").first().innerText());
    await start("mic");
    await p.evaluate(() => deny());
    await p
      .getByText(/Permission denied/)
      .first()
      .waitFor();
    await click("stopall");
    await click("new");
    await start("acceleration");
    assert.match(await p.innerText("#readings"), /Waiting/);
    assert.equal(await p.locator(".sens").count(), 0);
    await p
      .getByText(/no readings in 15 seconds/)
      .first()
      .waitFor({ timeout: 20000 });
    assert.equal(await p.locator(".sens").count(), 0);
    assert.equal(await p.evaluate(() => testIO.stopped), 1);
    await start("acceleration", true);
    await p.evaluate(() => {
      sensor.x = 12.34567;
      sensor.dispatchEvent(new Event("reading"));
    });
    await p.waitForSelector("#readings .sens");
    await start("camera");
    await p.evaluate(() => {
      Object.defineProperty(document, "hidden", { configurable: true, value: true });
      document.dispatchEvent(new Event("visibilitychange"));
      allow();
    });
    await p.waitForFunction(() => testIO.tracks === 1 && testIO.stopped === 2);
    assert.doesNotMatch(await p.innerText("#app"), /12\.34567/);
    await p.reload();
    await p.waitForSelector("#prompt");
    await click("view:monitor");
    assert.doesNotMatch(await p.innerText("#app"), /12\.34567/);
    assert.equal(await p.locator('[data-do^="stop:"]').count(), 0);
    await start("acceleration");
    await click("new");
    assert.equal(await p.evaluate(() => testIO.stopped), 1);
    assert.deepEqual(calls, []);
    assert.deepEqual(errors, []);
    console.log(
      "No discovery prompts, timeout, denial, late permissions, cleanup, private retention and reload passed",
    );
  } finally {
    await b.close();
  }
}
run().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
