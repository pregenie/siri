// Against a local workspace only. Set SIRI_COMPARE=1 to run the fixed local benchmark.
const assert = require("node:assert/strict");
const { chromium, firefox, webkit } = require("playwright");
const origin = process.env.SIRI_TEST_ORIGIN;
assert(/^http:\/\/127\.0\.0\.1:\d+\/$/.test(origin));
async function suite(browserType) {
  const browser = await browserType.launch();
  try {
    const context = await browser.newContext({
      viewport: { width: 1280, height: 850 },
    });
    const page = await context.newPage();
    const errors = [],
      out = [];
    page.on("pageerror", (e) => errors.push(e.message));
    page.on("request", (r) => {
      if (!r.url().startsWith(origin)) out.push(r.url());
    });
    const click = (op) =>
      page
        .locator('[data-do="' + op + '"]:visible')
        .first()
        .click();
    const shot = async (name) => {
      if (browserType === chromium && process.env.SIRI_SCREENSHOTS)
        await page.screenshot({
          path: process.env.SIRI_SCREENSHOTS + "/" + name + ".png",
        });
    };
    await page.goto(origin);
    await page.waitForSelector("#prompt");
    const draft = "Do not submit this private draft to the comparison";
    await page.fill("#prompt", draft);
    await click("models");
    await page.waitForSelector("[data-do=comparison]");
    if (process.env.SIRI_COMPARE && browserType === chromium) {
      const received = page.waitForResponse(
        (r) => r.url().endsWith("/desktop/compare"),
        { timeout: 240000 },
      );
      await click("compare");
      const res = await received;
      assert.deepEqual(res.request().postDataJSON(), { scope: "installed" });
      const result = await res.json();
      console.log("Compared", result);
      assert(
        res.ok() &&
          Object.values(result.results).every((x) => x === "Compared"),
      );
      await page.waitForSelector("[data-do=comparison]");
    }
    const plan = await (
      await context.request.get(origin + "api/desktop/engines")
    ).json();
    console.log(
      browserType.name(),
      Object.fromEntries(
        Object.entries(plan.decisions).map(([k, d]) => [k, d.model]),
      ),
    );
    await shot("efficiency-picker");
    await click("comparison");
    const dlg = page.locator("dialog");
    const text = await dlg.innerText();
    assert(text.includes("How Sifris chooses") && text.includes("Accuracy"));
    if (plan.active.trial) assert(text.includes("Passed per Wh"));
    await shot("efficiency-report");
    await page.setViewportSize({ width: 360, height: 760 });
    assert(await dlg.evaluate((el) => el.scrollWidth <= el.clientWidth + 1));
    await shot("efficiency-phone");
    await page.selectOption("#scoreTask", { label: "Sifris guide" });
    assert((await dlg.innerText()).includes("6 guide cases"));
    if (plan.active.trial)
      assert((await dlg.innerText()).includes("Score · Sifris guide"));
    assert(await dlg.evaluate((el) => el.scrollWidth <= el.clientWidth + 1));
    await dlg.locator(`[data-do="models"]`).click();
    await page.waitForSelector("[data-do=comparison]");
    await click("dismiss");
    assert.equal(await page.inputValue("#prompt"), draft);
    await page.setViewportSize({ width: 1280, height: 850 });
    async function ask(q, kind, pin) {
      const response = page.waitForResponse(
        (r) => r.url().endsWith("/desktop/answer"),
        { timeout: 60000 },
      );
      await page.fill("#prompt", q);
      await page.locator(".send").click();
      const res = await response;
      const body = await res.json();
      assert(res.ok(), JSON.stringify(body));
      assert.equal(res.request().postDataJSON().model, pin || "auto");
      assert.equal(body.task, kind);
      assert.equal(body.model, pin || plan.decisions[kind].model);
      const answer = page.locator("article").last();
      await answer.locator(".answerActions:visible").waitFor();
      if (!body.guide || body.guide.exact)
        assert((await answer.innerText()).includes(body.label));
      if (kind === "platform") assert(body.answer.includes("Compare models"));
    }
    await ask("How does Sifris choose a model?", "platform");
    await ask("Calculate 17 + 19. Reply with the number only.", "reasoning");
    const index = plan.installed.findIndex(
      (m) => !m.issue && m.model !== plan.active.model,
    );
    if (index >= 0) {
      await click("models");
      await click("computer:" + index);
      await ask(
        "What is the capital of France?",
        "general",
        plan.installed[index].model,
      );
      await click("models");
      await click("mode:Auto");
    }
    await ask("What is the capital of France?", "general");
    // Compare only fixed items in the browser fallback, even with a draft present.
    const test = await page.evaluate(async () => {
      const policy = await (await fetch("./live/engine-policy.json")).json();
      const seen = [];
      const controller = new AbortController();
      const run = (perfect) => async (question) => {
        seen.push(question);
        const item = [...policy.general, ...policy.complex].find(([q]) =>
          question.startsWith(q),
        );
        if (item) return perfect ? item[1].split("|")[0] : "wrong";
        const evidence = policy.evidence.find(
          ([a, b, claim]) =>
            question.includes(a) &&
            question.includes(b) &&
            question.endsWith(claim),
        );
        if (!evidence) throw Error("Unexpected prompt");
        return perfect || question.includes("Record 1: " + evidence[0])
          ? evidence[3]
          : "wrong";
      };
      const scores = await window.SiriEfficiency.compare(
        { Native: run(false), Device: run(true) },
        controller.signal,
        () => {},
      );
      return [
        seen.length,
        scores.general[1].points,
        window.SiriEfficiency.choice("Calculate 2 + 2"),
      ];
    });
    assert.deepEqual(test, [68, 0, "Device"]);
    assert.deepEqual(errors, []);
    assert.deepEqual(out, []);
    console.log(
      "Manual and Auto, route labels, draft and mobile layout passed",
      browserType.name(),
    );
  } finally {
    await browser.close();
  }
}
(async () => {
  for (const b of [chromium, firefox, webkit])
    if (!process.env.BROWSER || process.env.BROWSER === b.name())
      await suite(b);
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
