// Disposable browser profile. Chromium's synthetic microphone never touches the host input.
const assert = require("node:assert/strict");
const fs = require("node:fs/promises");
const { chromium } = require("playwright");
const url = process.env.SIRI_TEST_ORIGIN;
assert(/^http:\/\/127\.0\.0\.1:\d+\/$/.test(url) && process.env.SIRI_TEMPORARY_DB === "yes");
const offline = !!process.env.SIRI_TEST_OFFLINE;
async function run() {
  const browser = await chromium.launch({
    args: ["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream"],
  });
  const p = await browser.newPage({ viewport: { width: 1320, height: 860 } });
  p.setDefaultTimeout(8500);
  // Simulate the serial hardware boundary only. The production reader must handle
  // transport chunks that split a measurement and contain multiple channels.
  await p.addInitScript(() => {
    const serial = new EventTarget();
    serial.requestPort = async () => ({
      open: async ({ baudRate }) => {
        window.testBaudRate = baudRate;
      },
      readable: new ReadableStream({
        start(stream) {
          window.nextTemperature = (value) =>
            stream.enqueue(
              new TextEncoder().encode(JSON.stringify({ source: "temperature", value, unit: "C" }) + "\n"),
            );
          const bytes = new TextEncoder();
          stream.enqueue(bytes.encode('{"source":"temperature","value":17.'));
          stream.enqueue(bytes.encode('25,"unit":"C"}\n{"source":"humidity","value":48,"unit":"%"}\n'));
        },
      }),
      close: async () => {
        window.testSerialClosed = true;
      },
    });
    Object.defineProperty(navigator, "serial", { value: serial });
  });
  const errors = [],
    requests = [];
  p.on("pageerror", (e) => errors.push(e.message));
  p.on("request", (r) => {
    if (r.method() === "POST" || (!r.url().startsWith(url) && !r.url().startsWith("blob:")))
      requests.push(r.url());
  });
  const click = async (action) => {
    const scope = (await p.locator("dialog").isVisible()) ? "dialog " : "#app ";
    await p
      .locator(scope + '[data-do="' + action + '"]:visible')
      .first()
      .click();
  };
  const shoot = async (name) => {
    if (process.env.SIRI_SCREENSHOTS)
      await p.screenshot({
        path: process.env.SIRI_SCREENSHOTS + "/" + name + (offline ? "-offline" : "") + ".png",
      });
  };
  const fit = async () => {
    const bad = await p.evaluate(() =>
      ["body", "#feed", ".top", ".composer", "dialog[open]"].filter((s) => {
        const e = document.querySelector(s);
        return e && e.scrollWidth > e.clientWidth + 1;
      }),
    );
    assert.deepEqual(bad, []);
    const bounds = await p.locator(".send").boundingBox();
    const plus = await p.locator(".composeBottom [data-do=plus]").boundingBox();
    assert(Math.abs(bounds.y - plus.y) < 6, "Send and attach controls should stay together");
    assert(
      bounds.x + bounds.width <= p.viewportSize().width + 1 &&
        bounds.y + bounds.height <= p.viewportSize().height + 1,
    );
  };
  try {
    await p.goto(url);
    await p.waitForSelector("#prompt");
    await p.waitForFunction(() => !!navigator.serviceWorker.controller);
    await click("theme");
    await shoot("welcome");
    for (const width of [320, 360, 390, 430, 660, 870, 1080, 1460]) {
      await p.setViewportSize({ width, height: width === 430 ? 480 : 780 });
      await fit();
      if (width === 390) await shoot("start-mobile");
    }
    await click("theme");
    await click("begin:create");
    assert.match(await p.inputValue("#prompt"), /create/);
    await p.fill("#prompt", "An unsent draft");
    await click("begin:improve");
    assert.equal(await p.inputValue("#prompt"), "An unsent draft");
    await p.locator(".starters [data-do=sensors]").click();
    await p.waitForSelector('[data-do="connectSensor:mic"],[data-do="preview:mic"]');
    await shoot("connect");
    await p.locator('[data-do="connectSensor:mic"],[data-do="preview:mic"]').first().click();
    await p.waitForFunction(() => R.sensors.some((s) => s.adapter === "mic" && s.count >= 2));
    assert.match(await p.innerText("#readings"), /signal/i);
    assert.match(await p.innerText("#streamSummary"), /1 channel · 1 stream/);
    assert.equal(await p.evaluate(() => durableData().rooms[0].sensors[0].samples.length), 0);
    await p.setViewportSize({ width: 360, height: 770 });
    await fit();
    await shoot("preview-mobile");
    await click("quickAnalysis:free");
    assert.match(await p.innerText("dialog"), /Relative microphone/);
    await click("dismiss");
    await p.evaluate(() => navigator.serviceWorker.dispatchEvent(new Event("controllerchange")));
    await click("reloadWorkspace");
    assert.equal(await p.evaluate(() => S()), 1);
    assert.equal(await p.inputValue("#prompt"), "An unsent draft");
    await click("later");
    await click("left");
    await click("new");
    assert.match(await p.innerText("dialog"), /stop capture/);
    await click("dismiss");
    await p.keyboard.press("Escape");
    assert.equal(await p.evaluate(() => S()), 1);
    await p.locator('#readings [data-do^="retain:"]').click();
    await click("dismiss");
    assert.equal(await p.evaluate(() => transient(R.sensors[0])), true);
    await p.locator('#readings [data-do^="retain:"]').click();
    await p.locator('dialog [data-do^="keepReadings:"]').click();
    await p.waitForFunction(() => R.sensors[1]?.count >= 1);
    assert(
      await p.evaluate(() => {
        const [preview, saved] = R.sensors;
        return (
          !preview.samples.length &&
          !saved.closed &&
          saved.retain === "Private history" &&
          saved.samples.every((x) => x.at >= saved.validFrom)
        );
      }),
    );
    await click("sensors");
    await click("preview:serial");
    await p.waitForFunction(() => R.sensors.filter((s) => s.adapter === "serial").length === 2);
    assert.equal(await p.evaluate(() => testBaudRate), 115200);
    assert.match(await p.innerText("#streamSummary"), /3 channels · 2 streams/);
    assert.match(await p.innerText("#readings"), /17.25 C/);
    assert.match(await p.innerText("#readings"), /48 %/);
    await fit();
    await click("stop:serial");
    const before = await p.evaluate(() => R.sensors[1].count);
    await p.waitForFunction((n) => window.testSerialClosed && R.sensors[1].count > n, before);
    assert(
      await p.evaluate(
        () => active.has("mic") && S() === 1 && R.sensors.slice(2).every((s) => !s.samples.length),
      ),
    );
    await click("view:chat");
    await click("stopall");
    assert.equal(await p.evaluate(() => S()), 0);
    await p.evaluate(() => saving);
    await p.reload();
    await p.waitForSelector("#prompt");
    assert.deepEqual(await p.evaluate(() => R.sensors.map((s) => !!s.samples.length)), [
      false,
      true,
      false,
      false,
    ]);
    assert.equal(await p.inputValue("#prompt"), "An unsent draft");
    assert.equal(await p.locator("article").count(), 0);
    await p.fill("#prompt", "What time is it?");
    await p.click(".send");
    await p.waitForSelector("article");
    assert.match(await p.innerText("article"), /Device clock/);
    await click("follow:research:0");
    assert.equal(await p.locator("#follow-search").count(), 0);
    assert.match(await p.innerText("dialog"), /local node|Unlock your Sifris ID/);
    await click("dismiss");
    await p.setViewportSize({ width: 1280, height: 860 });
    await click("new");
    const chooser = p.waitForEvent("filechooser");
    await p.locator("#composer [data-do=attach]").click();
    const picker = await chooser;
    assert.equal((await p.getAttribute("#upload", "accept")).includes(".pdf"), !offline);
    await picker.setFiles({
      name: "totals.csv",
      mimeType: "text/csv",
      buffer: Buffer.from("food,protein (g)\negg,6\nbread,9"),
    });
    await p.waitForSelector(".files .chip");
    await p.fill("#prompt", "Total protein?");
    await p.press("#prompt", "Enter");
    await p.waitForSelector('[data-do="verifyAnswer:0"]');
    await shoot("answer");
    await click("verifyAnswer:0");
    assert.match(await p.innerText("dialog"), /Verified subtotal/);
    await click("dismiss");
    const dl = p.waitForEvent("download");
    await click("exportAnswer:0");
    const answer = await fs.readFile(await (await dl).path(), "utf8");
    assert.match(answer, /## Sources[\s\S]+totals.csv/);
    assert(!answer.includes('"digest":'));
    assert.equal(await p.evaluate(() => R.outputs.length), 0);
    for (let n = 0; n < 2; n++) {
      await click("output:0");
      await click("dismiss");
      await click("files");
      await p.locator('dialog [data-do^="libraryReport:"]').first().click();
      assert.match(await p.innerText("dialog"), /15 g/);
      await click("dismiss");
      assert.equal(await p.evaluate(() => R.outputs.length), 1);
    }
    await click("follow:remember:0");
    await p.fill("dialog [name=claim]", "Show totals in grams");
    await p.fill("dialog [name=scope]", "protein");
    assert.equal(await p.locator("dialog [name=falsifier]").isVisible(), false);
    await p.click("#follow-learn [type=submit]");
    assert.match(await p.innerText("dialog"), /Personal/);
    assert(await p.evaluate(() => !R.logs[0].plan && R.logs[0].notes.learning.length === 1));
    await click("dismiss");
    await click("follow:open:0");
    await p.fill("#follow-setup [name=next]", "2020-01-01T08:00");
    await p.click("#follow-setup [type=submit]");
    await p.waitForSelector("#follow-success");
    assert(
      await p.evaluate(
        () =>
          R.logs[0].plan.learning.length === 1 &&
          R.logs[0].plan.budget === "" &&
          R.logs[0].plan.horizon === null,
      ),
    );
    await p.fill("#follow-success [name=success]", "Check the complete record");
    await p.click("#follow-success [type=submit]");
    await click("dismiss");
    await click("new");
    await p.fill("#prompt", "Unsent in the new chat");
    await click("files");
    await p.locator('dialog [data-do^="libraryReport:"]').click();
    const report = p.waitForEvent("download");
    await p.locator('dialog [data-do^="libraryDownload:"]').click();
    assert.equal(await fs.readFile(await (await report).path(), "utf8"), answer);
    await click("dismiss");
    assert.equal(await p.inputValue("#prompt"), "Unsent in the new chat");
    await p.setViewportSize({ width: 320, height: 480 });
    await fit();
    assert.match(await p.innerText(".mobileWork"), /1 due/);
    await click("follow:all");
    await fit();
    await shoot("work-mobile");
    await p.locator('dialog [data-do^="follow:visit:"]').click();
    assert.match(await p.innerText("dialog"), /Check the complete record/);
    await click("dismiss");
    assert.equal(await p.evaluate(() => R.outputs.length), 1);
    // A stream event should bring a saved question back before its date.
    await p.setViewportSize({ width: 1220, height: 850 });
    await click("new");
    await click("sensors");
    await click("preview:serial");
    await p.waitForFunction(() => R.sensors.length === 2);
    await p.locator('#readings [data-do^="retain:"]').click();
    await p.locator('dialog [data-do^="keepReadings:"]').click();
    await p.evaluate(() => window.nextTemperature(18));
    await p.waitForFunction(() => R.sensors.some((s) => !transient(s) && latest(s)?.value === 18));
    await click("view:chat");
    await p.fill("#prompt", "What is the latest temperature reading?");
    await p.press("#prompt", "Enter");
    await click("follow:open:0");
    await p.click(".planDetails summary");
    const watch = p.locator("#follow-setup [name=binding]");
    const channel = await watch.locator("option").filter({ hasText: "temperature" }).getAttribute("value");
    await watch.selectOption(channel);
    await p.click("#follow-setup [type=submit]");
    await p.waitForSelector("#follow-success");
    assert.doesNotMatch(await p.innerText("dialog"), /New reading/);
    await click("dismiss");
    // Production aggregates raw inputs into one-second reports.
    await p.waitForFunction(
      () => Date.now() - R.sensors.find((s) => s.id === R.logs[0].plan.binding).samples[0].at > 1100,
    );
    await p.evaluate(() => window.nextTemperature(19));
    await p.waitForFunction(
      () => latest(R.sensors.find((s) => s.id === R.logs[0].plan.binding)).value === 19,
    );
    await click("follow:open:0");
    assert.match(await p.innerText("dialog"), /New reading/);
    await click("dismiss");
    await click("stopall");
    assert.deepEqual(errors, []);
    assert.deepEqual(requests, []);
    console.log(
      offline ? "Static" : "Local node",
      "guest stream, retention, no network writes, reports, research gate, memory and review passed",
    );
  } catch (e) {
    console.log(errors, (await p.innerText("body")).slice(-650));
    await shoot("failure");
    throw e;
  } finally {
    await browser.close();
  }
}
run().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
