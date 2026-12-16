// Disposable browser storage, real UI, simulated numeric inputs, no device permission.
const assert = require("node:assert/strict");
const { chromium, firefox, webkit } = require("playwright");
const origin = process.env.SIRI_TEST_ORIGIN;
assert(/^http:\/\/127\.0\.0\.1:\d+\/$/.test(origin) && process.env.SIRI_TEMPORARY_DB === "yes");

async function run(engine) {
  const browser = await engine.launch();
  try {
    const p = await browser.newPage({ viewport: { width: 390, height: 850 } });
    const errors = [];
    p.on("pageerror", (e) => errors.push(e.message));
    p.on("request", (req) => {
      if (!req.url().startsWith(origin) || req.method() !== "GET") errors.push(req.url());
    });
    p.setDefaultTimeout(8000);
    const click = (name) =>
      p
        .locator('[data-do="' + name + '"]:visible')
        .first()
        .click();
    const submit = () => p.locator("dialog button[type=submit]").click();
    await p.goto(origin);
    await p.fill("#prompt", "Keep this draft");
    await click("view:monitor");
    await p.click(".sensorTools summary");
    await click("capPanel");
    await click("capInput:manual");
    await p.selectOption("#reports", "30");
    await submit();
    await click("dismiss");
    await click("sensors");
    await click("define:manual");
    await p.fill("#sample", "42");
    await submit();
    await p.click(".rawReadings summary");
    await click("annotate:0:0");
    await p.fill("#eventText", "Pump stopped");
    // A new report arrives during typing. The label must stay with 42.
    await p.evaluate(() => {
      addSample(R.sensors[0], 99);
      refreshReadings();
    });
    await submit();
    await p.waitForSelector("#eventLabel", { state: "detached" });
    await p.click(".sensorTools summary");
    await click("labelHistory");
    await click("revision:0");
    assert.match(await p.innerText("#eventLabel"), /42 L\/min/);
    await p.fill("#eventText", "Valve closed");
    await p.selectOption("#certainty", "Unsure");
    await submit();
    await p.waitForSelector("#eventLabel", { state: "detached" });
    await p.reload();
    await p.waitForSelector("#prompt");
    assert.equal(await p.inputValue("#prompt"), "Keep this draft");
    assert.deepEqual(
      await p.evaluate(() => {
        const event = R.annotations[0];
        return [
          R.sensors[0].reportLimit,
          event.evidence[0].sample.value,
          ...event.revisions.map((r) => r.label + "/" + r.certainty),
        ];
      }),
      [30, 42, "Pump stopped/Observed", "Valve closed/Unsure"],
    );
    await p.click(".sensorTools summary");
    await click("packStorage");
    await p.waitForSelector("#packBudget");
    assert.match(await p.innerText("#packBudget"), /65.5 MB/);
    assert(await p.evaluate(() => modal.scrollWidth <= modal.clientWidth + 2));
    if (process.env.SIRI_SCREENSHOTS)
      await p.screenshot({ path: process.env.SIRI_SCREENSHOTS + "/models.png" });
    await p.fill("#packLimitMB", "0");
    await submit();
    await p.waitForFunction(
      () =>
        document.querySelector("#packLimitMB")?.value === "0" &&
        !document.querySelector("#packBudget")?.dataset.busy,
    );
    await click("dismiss");
    assert.equal(await p.evaluate(async () => (await SiriCapabilities.inventory()).limit), 0);
    if (!process.env.SIRI_TEST_OFFLINE) {
      assert.deepEqual(errors, []);
      return;
    }
    await p.goto(origin + "live/");
    await p.waitForFunction(() => document.getElementById("status").textContent === "On device");
    await p.locator("#sensorForm").evaluate((f) => {
      f.closest("details").open = true;
    });
    await p.fill("#value", "25");
    await p.click("#sensorForm button");
    await p.locator("#timeline button").first().click();
    await p.fill("#eventLabelText", "Pump started");
    await p.click("#liveLabel .primary");
    await p.waitForSelector("#liveLabel", { state: "hidden" });
    await p.reload();
    await p.click("#savedLabels summary");
    await p.locator("#labelList button").first().click();
    assert.equal(await p.inputValue("#eventLabelText"), "Pump started");
    await p.selectOption("#labelCertainty", "Retracted");
    await p.click("#liveLabel .primary");
    await p.waitForSelector("#liveLabel", { state: "hidden" });
    assert.match(await p.innerText("#labelList"), /Retracted.*Superseded/s);
    assert.deepEqual(errors, []);
    console.log(engine.name(), "settings, frozen event, revisions, budget and Live labels passed");
  } finally {
    await browser.close();
  }
}
(async () => {
  for (const engine of [chromium, firefox, webkit])
    if (!process.env.BROWSER || process.env.BROWSER === engine.name()) await run(engine);
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
