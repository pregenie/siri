"use strict";
const { chromium, firefox, webkit } = require("playwright");
const assert = require("node:assert/strict");
const url = process.env.SIRI_TEST_ORIGIN;
assert.match(url, /^http:\/\/127\.0\.0\.1:\d+\/$/);
async function test(browserType) {
  const browser = await browserType.launch();
  try {
    const p = await browser.newPage({
      viewport: { width: browserType === webkit ? 375 : 1320, height: 844 },
    });
    const errors = [];
    p.on("pageerror", (e) => {
      console.error(e);
      errors.push(e.message);
    });
    p.setDefaultTimeout(5000);
    const click = (op) =>
      p
        .locator('[data-do="' + op + '"]:visible')
        .first()
        .click();
    const study = (op) => click("study:" + op);
    const panel = () => p.locator("dialog").innerText();
    const fill = async (d) => {
      for (const [key, value] of Object.entries(d))
        await p.locator('dialog [name="' + key + '"]').fill(value);
    };
    const submit = async () => {
      await p.locator("dialog button[type=submit]").click();
      const alert = p.locator("dialog #error");
      if (await alert.count()) throw Error(await alert.innerText());
    };
    const first = () => p.locator('dialog [data-do^="study:open:"]').first().click();
    const open = async () => {
      await click("follow:all");
      await study("all");
    };
    const fits = async () =>
      assert.ok(await p.locator("dialog").evaluate((el) => el.scrollWidth <= el.clientWidth + 1));
    await p.goto(url);
    await p.fill("#prompt", "My unfinished question");
    await p.setInputFiles("#upload", {
      name: "archive.md",
      mimeType: "text/markdown",
      buffer: Buffer.from("Earlier sightings were reported. <img src=x onerror=alert()>"),
    });
    await p.waitForSelector(".chip");
    await open();
    await fits();
    await study("example:3");
    await fits();
    await submit();
    await study("add");
    await study("find");
    await fill({ query: "sightings" });
    await submit();
    await study("quote:0");
    await p.selectOption("[name=verdict]", { label: "Favors proposal" });
    await submit();
    assert.match(await panel(), /Preliminary evidence/);
    await study("add");
    await fill({
      source: "Independent account",
      origin: "archive B",
      detail: "More observers reported in early spring.",
    });
    await p.selectOption("[name=verdict]", { label: "Favors alternative" });
    await submit();
    assert.match(await panel(), /Conflicting evidence/);
    await fits();
    await click("dismiss");
    assert.equal(await p.inputValue("#prompt"), "My unfinished question");
    await p.reload();
    await open();
    await first();
    assert.match(await panel(), /Conflicting evidence/);
    await p.getByText(/Evidence and corrections/).click();
    await p.locator("#studyView details summary").filter({ hasText: "case-1" }).click();
    assert.equal(await p.locator("dialog img").count(), 0);
    await study("withdraw:0");
    await fill({ reason: "Transcription error in the archive." });
    await submit();
    assert.match(await panel(), /Paused/);
    await study("revise");
    await fill({ reason: "Check another season." });
    await submit();
    assert.match(await panel(), /Test 2/);
    await study("state:Resolved");
    await fill({ reason: "Record for review." });
    await submit();
    await study("add");
    await fill({ source: "Report 3", origin: "archive C", detail: "Not enough information." });
    await submit();
    assert.match(await panel(), /Active/);
    const report = p.waitForEvent("download");
    await study("report");
    assert.equal((await report).suggestedFilename(), "Investigation.md");
    await study("all");
    await study("demo");
    assert.match(await panel(), /9 tests/);
    assert.match(await panel(), /Mean absolute error/);
    await study("combine");
    const invitation = p.waitForEvent("download");
    await study("task");
    const path = await (await invitation).path();
    const other = await browser.newPage();
    await other.goto(url);
    await other.locator('[data-do="follow:all"]:visible').first().click();
    await other.click('[data-do="study:all"]');
    assert.equal(await other.locator('[data-do^="study:open:"]').count(), 0);
    await other.click('[data-do="study:worker"]');
    await other.setInputFiles("dialog input[type=file]", path);
    await other.fill("[name=site]", "device B");
    await other.fill("[name=values]", "1 3 5 7 9");
    await other.check("dialog [name=approve]");
    const reply = other.waitForEvent("download");
    await other.click("dialog button[type=submit]");
    const file = await (await reply).path();
    await p.setInputFiles("dialog input[type=file]", file);
    await p.check("dialog [name=approve]");
    await submit();
    await other.close();
    await p.getByText("How the next estimate was calculated").click();
    assert.match(await panel(), /Site device b/);
    await study("all");
    for (const i of [0, 1, 2, 4, 5, 6, 7, 8, 9, 10]) {
      await study("new");
      await study("example:" + i);
      await submit();
      if (i === 8) {
        await study("replay");
        await fill({ source: "Forecast example", values: "0,1,2,3,4,5,6,7" });
        await submit();
        assert.match(await panel(), /5 tests/);
      } else if (i === 10) {
        for (const [question, chanceA, chanceB] of [
          ["Did hours change?", "60", "40"],
          ["Did the counter change?", "10", "90"],
        ]) {
          await study("probe");
          await fill({ question, chanceA, chanceB });
          await submit();
        }
        assert.match(await panel(), /Next question · Did the counter change/);
        await study("add");
        await fill({ source: "Minutes", origin: "A", detail: "A change was reported." });
        await p.selectOption("[name=answer]", { label: "Yes" });
        await submit();
        assert.match(await panel(), /alternative 90%/);
        assert.match(await panel(), /Next question · Did hours change/);
      } else if (i === 2 || i === 6) {
        await study("add");
        await fill({
          source: "Record 1",
          origin: "model",
          detail: "Observed in a matching trial",
          value: "2",
          ...(i === 6 ? { baseline: "120" } : {}),
        });
        await submit();
        assert.match(await panel(), /Preliminary evidence/);
      }
      await study("all");
    }
    await click("dismiss");
    await click("models");
    await click("mode:Evidence");
    await p.fill("#prompt", "Summarize sightings");
    await p.locator(".send").click();
    await click("follow:open:0");
    await submit();
    await p.waitForSelector("#follow-success");
    await fill({ success: "Compare two reports" });
    await submit();
    await p.locator('dialog [data-do^="study:from:"]').click();
    await study("method:review");
    assert.match(await p.inputValue("[name=goal]"), /sightings/);
    await fill({ proposal: "One explanation", alternative: "Another", test: "Compare dated surveys" });
    await submit();
    await study("watch");
    await fill({ query: "sightings" });
    await submit();
    assert.match(await panel(), /Possible evidence/);
    await study("lead:0");
    await submit();
    assert.doesNotMatch(await panel(), /Possible evidence/);
    await p.locator('dialog [data-do^="follow:visit:"]').click();
    await first();
    assert.match(await panel(), /1 test/);
    await click("dismiss");
    if (browserType === chromium) {
      await p.clock.install();
      await p.reload();
      await click("sensors");
      await click("define:manual");
      await fill({ sample: "7.8" });
      await submit();
      await click("view:chat");
      await open();
      await study("new");
      await study("example:2");
      await p.click("#study-create summary");
      await fill({ unit: "L/min", interval: "1" });
      await submit();
      await study("bind");
      await p.check("dialog [name=approve]");
      await submit();
      await click("dismiss");
      await p.clock.fastForward(20000);
      await click("sensor:0");
      await click("read:0");
      await fill({ sample: "8.9" });
      await submit();
      await p.clock.fastForward(50000);
      await open();
      await first();
      assert.match(await panel(), /1 test/);
      await p.clock.fastForward(75000);
      assert.match(await panel(), /Paused.*No fresh usable reading/);
    }
    assert.deepEqual(errors, []);
    console.log(browserType.name() + " passed · " + (process.env.SIRI_TEST_OFFLINE ? "export" : "node"));
  } finally {
    await browser.close();
  }
}
(async () => {
  for (const b of [chromium, firefox, webkit]) await test(b);
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
