// Opt-in smoke test against a running personal workspace. No downloads or saved profiles.
const { chromium, firefox, webkit } = require("playwright");
const assert = require("node:assert/strict");
const url = process.env.SIRI_TEST_ORIGIN;
assert(/^http:\/\/127\.0\.0\.1:\d+\/$/.test(url));
async function test(engine) {
  const browser = await engine.launch();
  try {
    const context = await browser.newContext({ viewport: { width: 1280, height: 820 } });
    const blocked = [],
      errors = [],
      calls = [];
    await context.route("**/*", (route) => {
      const r = route.request();
      if (r.url().startsWith(url) && r.method() === "GET") return route.continue();
      if (r.url() === url + "api/desktop/answer" && r.method() === "POST") {
        return route.continue();
      }
      blocked.push(r.url());
      return route.abort();
    });
    const page = await context.newPage();
    page.on("request", (r) => {
      if (r.method() === "POST" && r.url() === url + "api/desktop/answer")
        calls.push(r.postDataJSON());
      else if (r.method() !== "GET" || !r.url().startsWith(url)) blocked.push(r.url());
    });
    page.on("pageerror", (e) => errors.push(e.message));
    const plan = await (await context.request.get(url + "api/desktop/engines")).json();
    assert(plan.active, "A local chat model must be installed and fit in memory");
    const shot = async (name) => {
      if (process.env.SIRI_SCREENSHOTS && engine === chromium)
        await page.screenshot({ path: process.env.SIRI_SCREENSHOTS + "/" + name + ".png" });
    };
    const click = (name) => page.locator('[data-do="' + name + '"]').click();
    await page.goto(url);
    await page.locator("#engineHint").filter({ hasText: plan.active.label }).waitFor();
    await shot("desktop");
    await click("models");
    const modal = page.locator("#modal");
    await modal.locator('[data-do^="computer:"]').first().waitFor();
    const choices = await modal.innerText();
    assert(choices.includes(plan.active.label) && choices.includes("Free disk"));
    assert.equal(await modal.locator("[data-do=installAI]").count(), 0);
    console.log(engine.name(), choices);
    await shot("desktop-models");
    if (await page.locator("[data-do=reviewEngine]").count()) {
      await click("reviewEngine");
      await page.locator("[data-do=installEngine]").waitFor();
      await modal.locator("[data-do=models]").click();
      await modal.locator('[data-do^="computer:"]').first().waitFor();
    }
    await click("dismiss");
    const question = "What is the capital of France?";
    await page.fill("#prompt", question);
    await page.locator(".send").click();
    await page.locator("article .answerActions:visible").waitFor({ timeout: 120000 });
    const reply = await page.locator("article").innerText();
    console.log(engine.name(), reply.slice(0, 220));
    await shot("desktop-answer");
    assert.match(reply, /Paris/i);
    assert(reply.includes(plan.active.label));
    assert.deepEqual(calls, [{ model: plan.active.model, question }]);
    await page.setViewportSize({ width: 350, height: 720 });
    assert(
      await page
        .locator(".send")
        .evaluate((x) => x.getBoundingClientRect().right <= innerWidth + 1),
    );
    await click("models");
    await modal.locator('[data-do^="computer:"]').first().waitFor();
    await shot("desktop-mobile");
    assert.deepEqual(errors, []);
    assert.deepEqual(blocked, []);
  } finally {
    await browser.close();
  }
}
(async () => {
  for (const engine of [chromium, firefox, webkit])
    if (!process.env.BROWSER || process.env.BROWSER === engine.name()) await test(engine);
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
