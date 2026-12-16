// Exercise guide retrieval, permission boundaries and explicit correction export.
const { chromium, firefox, webkit } = require("playwright");
const assert = require("node:assert/strict");
const fs = require("node:fs/promises");
const origin = process.env.SIRI_TEST_ORIGIN;
assert(/^http:\/\/127\.0\.0\.1:\d+\/$/.test(origin));
async function suite(engine) {
  const browser = await engine.launch();
  try {
    const ctx = await browser.newContext({
      viewport: { width: 1280, height: 850 },
    });
    const page = await ctx.newPage(),
      errors = [],
      outgoing = [],
      posts = [];
    page.setDefaultTimeout(18000);
    page.on("pageerror", (e) => errors.push(e.message));
    page.on("request", (r) => {
      if (!r.url().startsWith(origin) && !r.url().startsWith("blob:"))
        outgoing.push(r.url());
      if (r.method() === "POST") posts.push([r.url(), r.postDataJSON()]);
    });
    const click = (op) =>
      page
        .locator('[data-do="' + op + '"]:visible')
        .first()
        .click();
    const shot = async (name) => {
      if (engine === chromium && process.env.SIRI_SCREENSHOTS)
        await page.screenshot({
          path: process.env.SIRI_SCREENSHOTS + "/" + name + ".png",
        });
    };
    const ask = async (q) => {
      const num = await page.locator("article").count();
      await page.fill("#prompt", q);
      await page.locator(".send").click();
      const next = page.locator("article").nth(num);
      await next.locator(".answerActions:visible").waitFor();
      return next.innerText();
    };
    await page.goto(origin);
    await page.waitForSelector("#prompt");
    const desktop = await page.locator("body[data-desktop]").count();
    if (desktop)
      await page
        .locator("#engineHint")
        .filter({ hasText: /Qwen|gemma/i })
        .waitFor();
    const cases = (
      await fs.readFile("benchmarks/platform_v1/held_out.jsonl", "utf8")
    )
      .trim()
      .split("\n")
      .map(JSON.parse);
    const misses = await page.evaluate(async (items) => {
      const guide = window.SiriGuide;
      const book = await guide.load();
      return [
        ...items,
        ...book.topics.flatMap((t) =>
          t.questions.map((prompt) => ({ topic: t.id, prompt })),
        ),
      ].filter(
        (x) => guide.intent(x.prompt) || guide.find(x.prompt)?.id !== x.topic,
      );
    }, cases);
    assert.deepEqual(misses, []);
    const desktopReply = desktop
      ? page.waitForResponse(
          (response) => response.url() === origin + "api/desktop/answer",
        )
      : null;
    const identity = await ask(
      "What does Sifris stand for in this platform, and what is its purpose?",
    );
    console.log(engine.name(), identity.slice(0, 220));
    assert.match(identity, /Sovereign Intelligence for Real-World Inquiry and Solutions/);
    let paired = false;
    if (desktopReply) {
      const reply = await (await desktopReply).json();
      assert.equal(reply.guide.topic, "identity");
      paired = reply.guide.platform_adapter;
      if (process.env.SIRI_EXPECT_ADAPTER)
        assert.equal(paired, process.env.SIRI_EXPECT_ADAPTER === "1");
      assert.equal(
        identity.includes("Platform adapter"),
        paired && reply.guide.exact,
      );
      assert.equal(
        identity.includes("Checked against guide"),
        reply.guide.exact,
      );
      assert(identity.includes(reply.answer));
    }
    await shot("guide-answer");
    await click("ref:0:0");
    assert.match(await page.locator("dialog").innerText(), /CHARTER.md/);
    await page.locator("dialog [data-do=guide]").click();
    await page.fill("#guideSearch", "credit reference");
    await page.locator('dialog [data-do="topic:credit"]').waitFor();
    await shot("guide-search");
    await page.setViewportSize({ width: 360, height: 740 });
    const noOverflow = () =>
      page.evaluate(() =>
        [
          document.documentElement,
          ...document.querySelectorAll("dialog[open], dialog[open] section"),
        ].every((el) => el.scrollWidth <= el.clientWidth + 1),
      );
    assert(await noOverflow(), "guide too wide at 360px");
    await page.locator('dialog [data-do="topic:credit"]').first().click();
    assert.match(await page.locator("dialog").innerText(), /250 Wh/);
    assert(await noOverflow(), "source too wide at 360px");
    await shot("guide-credit-mobile");
    await page.setViewportSize({ width: 1280, height: 850 });
    await click("dismiss");
    const count = posts.length;
    const earnings = await ask("How much have I earned this month?");
    assert.match(earnings, /Unlock your ID/);
    assert.doesNotMatch(earnings, /\d+ credits|Correct/);
    assert.match(
      await ask("What research is my computer participating in?"),
      /authorized local node/,
    );
    assert.match(
      await ask("How much processing capacity am I contributing?"),
      /authorized local node/,
    );
    assert.match(
      await ask("Is any of my information leaving my computer?"),
      /cannot verify all network traffic/,
    );
    const model = await ask("Can my computer support a better model?");
    assert.match(model, desktop ? /GiB/ : /Open local Sifris/);
    assert.equal(posts.length, count);
    assert.match(
      await ask("What is the SIRI moon colony schedule?"),
      /cannot verify/,
    );
    await click("flag:6");
    await page.fill(
      '#guideGap [name="question"]',
      "How do I confirm SIRI documentation revisions?",
    );
    await page.fill(
      '#guideGap [name="proposal"]',
      "Check the version and the section listed under Sources.",
    );
    await page.check('#guideGap [name="consent"]');
    await page.locator("#guideGap button[type=submit]").click();
    await page.waitForSelector('[data-do="exportGap:6"]');
    await click("dismiss");
    await page.reload();
    await page
      .locator('[data-do="flag:6"]')
      .filter({ hasText: "Review correction" })
      .waitFor();
    await click("admin");
    await click("guide");
    await page.locator("dialog [data-do=reviews]").click();
    const [download] = await Promise.all([
      page.waitForEvent("download"),
      click("exportGap:6"),
    ]);
    const packet = JSON.parse(await fs.readFile(await download.path(), "utf8"));
    assert.deepEqual(Object.keys(packet).sort(), [
      "kind",
      "proposal",
      "question",
      "section",
      "source",
      "version",
    ]);
    assert(!JSON.stringify(packet).includes("colony"));
    await click("removeGap:6");
    assert.equal(await page.locator('[data-do="exportGap:6"]').count(), 0);
    await click("dismiss");
    assert.match(
      await ask("How do I give feedback?"),
      /Remove private details/,
    );
    const training = await ask("How can I train SIRI about the platform?");
    assert.match(training, /siri knowledge prepare/);
    if (desktop)
      assert.match(
        training,
        paired ? /locally tested Sifris adapter/ : /without a platform adapter/,
      );
    if (process.env.SIRI_TEST_OFFLINE) {
      await page.waitForFunction(() => !!navigator.serviceWorker.controller);
      await ctx.setOffline(true);
      await page.reload();
      await page.waitForSelector("#prompt");
      assert.match(await ask("What is a SIRI credit worth?"), /250 Wh/);
    }
    assert.deepEqual(errors, []);
    assert.deepEqual(outgoing, []);
    assert.equal(posts.length, count);
    console.log(
      "Passed all packaged routes, source, privacy, permissions, export and removal",
      engine.name(),
    );
  } finally {
    await browser.close();
  }
}
(async () => {
  for (const engine of [chromium, firefox, webkit])
    if (!process.env.BROWSER || process.env.BROWSER === engine.name())
      await suite(engine);
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
