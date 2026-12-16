// Run against a disposable local desktop server. Never use a personal browser profile.
const { chromium, webkit, firefox } = require("playwright");
const assert = require("node:assert/strict");
const url = process.env.SIRI_TEST_ORIGIN;
assert(/^http:\/\/127\.0\.0\.1:\d+\/$/.test(url));
async function scenario(engine) {
  const browser = await engine.launch(
    engine === chromium
      ? { args: ["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream"] }
      : {},
  );
  const p = await browser.newPage({ viewport: { width: engine === webkit ? 390 : 1280, height: 844 } });
  const errors = [];
  p.on("pageerror", (e) => {
    console.log(e.message);
    errors.push(e.message);
  });
  p.setDefaultTimeout(6500);
  const click = (op) =>
    p
      .locator('[data-do="' + op + '"]:visible')
      .first()
      .click();
  const follow = (op) => click("follow:" + op);
  const wait = (id) => p.waitForSelector("#follow-" + id);
  const field = (k) => p.locator('dialog [name="' + k + '"]');
  const fill = async (d) => {
    for (const [k, v] of Object.entries(d)) await field(k).fill(v);
  };
  const select = (k, v) => field(k).selectOption({ label: v });
  const submit = () => p.locator("dialog button[type=submit]").click();
  const dialog = () => p.locator("dialog").innerText();
  const ask = async (question) => {
    await p.fill("#prompt", question);
    await p.locator(".send").click();
    await p.waitForSelector('[data-do="follow:open:0"]');
  };
  const evidence = async () => {
    await click("models");
    await click("mode:Evidence");
  };
  const file = {
    name: "Intake.csv",
    mimeType: "text/csv",
    buffer: Buffer.from("date,food,protein (g)\n2026-12-15,egg,6\n2026-12-15,bread,9\n"),
  };
  try {
    await p.goto(url);
    await evidence();
    await p.setInputFiles("#upload", file);
    await p.waitForSelector(".chip");
    await ask("What is the total protein in this log?");
    assert.match(await p.innerText("article"), /6 \+ 9 = 15 g/);
    await follow("open:0");
    await wait("setup");
    await p.click(".planDetails summary");
    await select("purpose", "Improve an outcome");
    await fill({
      success: "All entries in the test record sum to 15 g",
      limits: "One test",
      start: "9",
      target: "15",
      metric: "protein",
      unit: "g",
      missing: "Check tomorrow's log",
      next: "2024-05-05T12:00",
      horizon: "2024-05-05T11:00",
    });
    await submit();
    await p.waitForSelector('[data-do="follow:option"]');
    assert.match(await dialog(), /Check-in due/);
    for (const name of ["Measure", "Repeat"]) {
      await follow("option");
      await fill({
        name,
        how: "Log individual entries",
        trade: "Requires time",
        cost: "0",
        expected: name === "Measure" ? "15" : "12",
      });
      await field("meets").check();
      await submit();
    }
    await follow("test:0");
    await field("file").selectOption({ index: 1 });
    await fill({ method: "Recalculate independent file" });
    await field("independent").check();
    await submit();
    assert.match(await dialog(), /Supported/);
    await follow("choose:0");
    await fill({ what: "Record", how: "Use a log", who: "Me", resources: "Spreadsheet" });
    await submit();
    await follow("done:0");
    await follow("review");
    await fill({ result: "No evidence yet" });
    await submit();
    assert.match(await dialog(), /Evidence missing/);
    await follow("learn");
    await fill({
      claim: "The file has 20 g",
      scope: "protein",
      column: "protein",
      expected: "20",
      unit: "g",
      falsifier: "Recalculate the file",
    });
    await field("file").selectOption({ index: 1 });
    await field("reuse").check();
    await submit();
    assert.match(await dialog(), /Refuted/);
    await click("dismiss");
    await p.reload();
    await follow("all");
    await p.locator('dialog [data-do^="follow:visit:"]').first().click();
    assert.match(await dialog(), /Record/);
    await follow("review");
    await fill({ result: "Verified all rows", value: "15" });
    await field("file").selectOption({ index: 1 });
    await field("verified").check();
    await select("decision", "Resolve");
    await submit();
    assert.match(await dialog(), /Resolved/);
    assert.match(await dialog(), /Expected 15 · observed 15 · error 0 g/);
    await click("dismiss");
    if (!(await p.locator('[data-do="new"]').first().isVisible())) await click("left");
    await click("new");
    await evidence();
    await p.setInputFiles("#upload", file);
    await p.waitForSelector(".chip");
    await ask("total protein");
    assert.match(await p.innerText("article"), /Do not repeat the disputed total/);
    await follow("all");
    await follow("library");
    await p.locator('[data-do^="follow:forget:"]').click();
    assert.match(await dialog(), /No saved lessons/);
    await click("dismiss");
    await p.setInputFiles("#upload", {
      name: "example.html",
      mimeType: "text/html",
      buffer: Buffer.from("<p>Recipe 451</p><script>bad()</script>"),
    });
    await p.waitForFunction(() => R.pending[0]?.text === "Recipe 451");
    await click("remove:0");
    if (engine === chromium) {
      for (const kind of ["photo", "sound", "video"]) {
        if (kind !== "photo") await click("plus");
        await click("media:" + kind);
        await p.waitForSelector('[data-do="media:finish"]');
        if (kind !== "photo")
          await p.waitForFunction(
            () => document.querySelector("#samples")?.textContent.includes("Microphone"),
            undefined,
            { timeout: 24000 },
          );
        await click("media:finish");
        await click("media:keep");
        await p.waitForFunction(() => R.pending.length === 1);
        const text = await p.evaluate(() => R.pending[0].text);
        if (kind !== "photo") assert.match(text, /Sound level/);
        if (kind !== "sound") assert.match(text, /Brightness/);
        if (kind === "video") assert.match(text, /Visual change/);
        await click("remove:0");
      }
    }
    assert.deepEqual(errors, []);
    console.log(engine.name(), "passed");
  } catch (e) {
    console.log((await p.locator("body").innerText()).slice(-660));
    throw e;
  } finally {
    await browser.close();
  }
}
(async () => {
  for (const engine of [chromium, firefox, webkit]) await scenario(engine);
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
