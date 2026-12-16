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
      window.permissions = {};
      navigator.permissions.query = async ({ name }) => (window.permissions[name] ||= { state: "prompt" });
      window.inputs = [
        { kind: "videoinput", deviceId: "one" },
        { kind: "audioinput", deviceId: "two" },
      ];
      navigator.mediaDevices.enumerateDevices = async () => inputs;
      navigator.mediaDevices.getUserMedia = () => {
        testIO.requests++;
        return new Promise((resolve, reject) => {
          window.deny = () => reject(new DOMException("Denied", "NotAllowedError"));
          window.busy = () => reject(new DOMException("In use", "NotReadableError"));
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
    const other = async () => {
      if (!(await p.locator("#otherSensors").evaluate((e) => e.open)))
        await p.locator("#otherSensors summary").click();
    };
    const sample = (x) =>
      p.evaluate((value) => {
        sensor.x = value;
        sensor.dispatchEvent(new Event("reading"));
      }, x);
    const checkMotion = async () => {
      await other();
      await click("checkSensor:acceleration");
      await sample(0);
      await p.waitForSelector('[data-do="preview:acceleration"]');
      await click("dismiss");
    };
    await click("sensors");
    await p.getByRole("button", { name: /Check once Microphone/ }).click();
    await p.evaluate(() => deny());
    await other();
    await p
      .getByText(/Access denied/)
      .first()
      .waitFor();
    assert.equal(await p.locator('[data-do="preview:mic"]').count(), 0);
    await click("checkSensor:camera");
    await p.evaluate(() => busy());
    await p.getByText(/Busy or unavailable/).waitFor();
    await click("dismiss");
    await click("stopall");
    await click("new");
    await click("sensors");
    await other();
    await click("checkSensor:acceleration");
    await sample(null);
    assert.equal(await p.locator('[data-do="preview:acceleration"]').count(), 0);
    await p.getByText(/No reading received/).waitFor({ timeout: 12000 });
    assert.equal(await p.locator(".sens").count(), 0);
    assert.equal(await p.evaluate(() => testIO.stopped), 1);
    await click("rediscover");
    await checkMotion();
    assert.equal(await p.evaluate(() => R.sensors.length), 0);
    await start("acceleration", true);
    await sample(12.34567);
    await p.waitForSelector("#readings .sens");
    await click("sensors");
    await click("checkSensor:camera");
    await p.evaluate(() => {
      Object.defineProperty(document, "hidden", { configurable: true, value: true });
      document.dispatchEvent(new Event("visibilitychange"));
      allow();
    });
    await p.waitForFunction(() => testIO.tracks === 1 && testIO.stopped === 3);
    assert.doesNotMatch(await p.innerText("#app"), /12[.]34567/);
    await p.reload();
    await p.waitForSelector("#prompt");
    await click("view:monitor");
    assert.doesNotMatch(await p.innerText("#app"), /12[.]34567/);
    assert.equal(await p.locator('[data-do^="stop:"]').count(), 0);
    await click("sensors");
    await p.getByRole("button", { name: /Check once Camera/ }).waitFor();
    await p.evaluate(() => {
      inputs.pop();
      navigator.mediaDevices.dispatchEvent(new Event("devicechange"));
    });
    await other();
    await p.getByText(/Disconnected · Reconnect/).waitFor();
    assert.equal(await p.locator('[data-do="checkSensor:mic"]').count(), 0);
    await p.evaluate(() => {
      inputs.push({ kind: "audioinput", deviceId: "new" });
      navigator.mediaDevices.dispatchEvent(new Event("devicechange"));
    });
    await p.getByRole("button", { name: /Check once Microphone/ }).waitFor();
    await checkMotion();
    await start("acceleration");
    await p.evaluate(() => {
      permissions.accelerometer.state = "denied";
      permissions.accelerometer.onchange();
    });
    await p.waitForFunction(() => testIO.stopped === 2);
    await click("sensors");
    assert.equal(await p.locator('[data-do="preview:acceleration"]').count(), 0);
    assert.equal(await p.locator('[data-do="checkSensor:acceleration"]').count(), 0);
    await p.evaluate(() => {
      permissions.accelerometer.state = "prompt";
      permissions.accelerometer.onchange();
    });
    await checkMotion();
    await start("acceleration");
    await click("new");
    assert.equal(await p.evaluate(() => testIO.stopped), 3);
    await click("leave:new");
    assert.equal(await p.evaluate(() => testIO.stopped), 4);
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
