// Only the local runner supplies fresh disposable device profiles on stdin.
const { chromium } = require("playwright"),
  assert = require("node:assert/strict"),
  fs = require("node:fs");
const { origin, profiles, research, pin } = JSON.parse(fs.readFileSync(0, "utf8"));
assert(/^https?:\/\/127\.0\.0\.1:\d+\/$/.test(origin));
(async () => {
  assert.equal(origin.startsWith("https:"), !!pin);
  const browser = await chromium.launch({
    args: pin ? ["--ignore-certificate-errors-spki-list=" + pin] : [],
  });
  const errors = [],
    requests = [],
    pages = [];
  const click = (p, id) =>
    p
      .locator('[data-do="' + id + '"]:visible')
      .first()
      .click();
  const home = async (p) => {
    await click(p, "plus");
    await click(p, "personal:home");
    await p.waitForSelector('#personal-start,[data-do="personal:stop"]');
  };
  const submit = (p, form) => p.locator("#personal-" + form + ' [type="submit"]').click();
  const question = "In one short sentence, what color is a ripe lemon?";
  try {
    for (const account of profiles) {
      const p = await browser.newPage({
        extraHTTPHeaders: pin ? { "X-SIRI-Remote-Client": "1" } : {},
        viewport: { width: pages.length === 0 ? 390 : 1280, height: 860 },
      });
      pages.push(p);
      p.setDefaultTimeout(14000);
      p.on("pageerror", (err) => errors.push(err.stack));
      p.on("request", (r) => {
        if (r.method() === "POST") requests.push(r.postData() || "");
      });
      await p.goto(origin);
      await p.waitForFunction(() => ledger !== "offline" && !!document.querySelector("#prompt"));
      assert.equal(await p.evaluate(() => personalNode && !node), !!pin);
      const stale = pages.length === 2;
      const phrase = require("node:crypto").randomBytes(16).toString("hex");
      await p.evaluate(
        async ({ account, stale, phrase }) => {
          if (stale) account.chain.pop();
          await signer.inspect(account);
          await enter(account, await signer.derive(phrase));
          await save();
          await connect();
          render();
          if (!!me === stale) throw Error("Approval history did not match");
        },
        { account, stale, phrase },
      );
      if (stale) {
        await click(p, "plus");
        await click(p, "personal:home");
        await click(p, "personal:sync");
        await p.setInputFiles("#documentFile", {
          name: "approvals.json",
          mimeType: "application/json",
          buffer: Buffer.from(JSON.stringify({ chain: account.chain })),
        });
        await p.fill("#secret", phrase);
        await submit(p, "sync");
        await p.waitForSelector("#personal-start");
        await click(p, "dismiss");
        console.log("Paired device refreshed a stale approval");
      }
    }
    const [phone, desk, travel] = pages;
    for (const page of [desk, travel]) {
      await home(page);
      await submit(page, "start");
      await page.waitForSelector('[data-do="personal:stop"]');
      await click(page, "dismiss");
    }
    await home(phone);
    const panel = () => phone.locator("dialog").innerText();
    for (const name of ["Desk", "Travel", "Server"]) assert((await panel()).includes(name));
    await phone.click("#manualTask summary");
    await phone.locator("#personal-run select").selectOption("statistics");
    await phone.fill("#personal-run textarea", "[131,176,293]");
    await submit(phone, "run");
    await phone.waitForSelector('#dialog-title:text("Private result")');
    assert.match(await panel(), /"sum": 600/);
    await click(phone, "dismiss");
    await home(travel);
    await click(travel, "personal:stop");
    await travel.waitForSelector("#personal-start");
    await click(travel, "dismiss");
    await travel.evaluate(() => {
      window.testPower = Object.assign(new EventTarget(), {charging:true});
      Object.defineProperty(navigator, "getBattery", {value:async()=>testPower});
    });
    await home(travel);
    await travel.check("#personal-start [name=power]");
    await submit(travel,"start");
    await travel.waitForSelector('[data-do="personal:stop"]');
    const withdrawal = travel.waitForResponse(r=>r.request().method()==="POST" &&
      r.request().postDataJSON().proof.body.op === "personal-stop");
    await travel.evaluate(() => {
      testPower.charging=false;
      testPower.dispatchEvent(new Event("chargingchange"));
    });
    assert((await withdrawal).ok());
    await travel.waitForFunction(()=>!Personal.busy());
    await home(phone);
    assert.match(await phone.locator("#personalDevices .deviceRow").filter({hasText:"Travel"}).innerText(), /Not offering/);
    await phone.click("#manualTask summary");
    await phone.locator("#personal-run select").selectOption("alphabetize");
    await phone.fill("#personal-run textarea", '["private kiwi","apple"]');
    await submit(phone, "run");
    await phone.waitForSelector('#dialog-title:text("Private result")');
    assert.match(await panel(), /apple[\s\S]+private kiwi/);
    await click(phone, "dismiss");
    await home(phone);
    await click(phone, "personal:enable");
    await phone.waitForFunction(() => Personal.enabled() && !modal.open);
    await phone.fill("#prompt", question);
    assert.equal(await phone.evaluate(() => R.draft), question);
    await phone.locator(".send").click();
    await phone.waitForFunction(() => R.logs.at(-1)?.question?.includes("ripe lemon"), undefined, {
      timeout: 4500,
    });
    await phone.waitForFunction(() => !R.logs.at(-1)?.pending, undefined, { timeout: 120000 });
    const outcome = await phone.evaluate(() => R.logs.at(-1));
    assert.ok(outcome.localAnswer, JSON.stringify(outcome.parts).slice(-300));
    console.log(
      "Private chat response",
      outcome.scope,
      outcome.parts.find((p) => p.kind === "Interpretation").text.slice(0, 115),
    );
    const follow = "Which fruit did I ask about?";
    if (pin) {
      await phone.fill("#prompt", follow);
      await phone.locator(".send").click();
      await phone.waitForFunction((q) => R.logs.at(-1)?.question === q && !R.logs.at(-1).pending, follow, {
        timeout: 90000,
      });
      assert(await phone.evaluate(() => R.logs.at(-1).localAnswer));
      await phone.locator(".showNav").click();
      await click(phone, "new");
      await phone.waitForFunction(() => !Personal.enabled() && !R.logs.length);
      console.log("Second encrypted turn included context. New chat remained local.");
    }
    for (const message of requests)
      for (const secret of [
        question,
        follow,
        "private kiwi",
        "131,176,293",
        ...profiles.map((x) => x.device),
      ])
        assert(!message.includes(secret), "Private input crossed the transport in plaintext");
    if (research) {
      await click(phone, "follow:open:2");
      await phone.click(".planDetails summary");
      await phone.fill('dialog [name="goal"]', "Improve classroom scheduling");
      await phone.fill('dialog [name="success"]', "Compare documented methods");
      await phone.fill('dialog [name="limits"]', "Public research only");
      await phone.fill('dialog [name="missing"]', "Which approaches have been studied?");
      await phone.locator("#follow-setup [type=submit]").click();
      await click(phone, "follow:search");
      await phone.locator("#follow-search select").selectOption({ label: "Journals · Crossref" });
      await phone.fill("#follow-search [name=query]", "classroom scheduling methods");
      assert.match(await panel(), /Approve and search once/);
      await phone.press("#follow-search [name=query]","Enter");
      assert(await phone.locator("#follow-search [type=submit]").evaluate(b=>b===document.activeElement));
      await phone.locator("#follow-search [type=submit]").click();
      await phone.waitForSelector("#follow-sources", { timeout: 35000 });
      await phone.locator("#follow-sources [type=submit]").click();
      await phone.waitForFunction(() => R.logs.at(-1)?.plan?.sources?.length > 0);
      assert.match(await panel(), /https:\/\/doi.org\//);
      await click(phone, "follow:setup");
      await phone.fill('dialog [name="start"]', "4");
      await phone.fill('dialog [name="target"]', "1");
      await phone.fill('dialog [name="metric"]', "Time");
      await phone.fill('dialog [name="unit"]', "hours");
      await phone.locator("#follow-setup [type=submit]").click();
      await click(phone, "follow:option");
      for (const [key, v] of Object.entries({
        name: "Trial",
        how: "Compare scheduling alternatives",
        trade: "Requires testing",
        expected: "1",
        cost: "0",
      }))
        await phone.fill('#follow-option [name="' + key + '"]', v);
      await phone.locator("#follow-option select").selectOption({ index: 1 });
      await phone.check('#follow-option [name="meets"]');
      await phone.locator("#follow-option [type=submit]").click();
      await phone.waitForFunction(() => R.logs.at(-1).plan.options[0]?.basis?.digest);
      await phone.evaluate(() => saving);
      assert.match(await panel(), /Research-\d+.md/);
      console.log("Publication search linked to plan and option");
    }
    assert.deepEqual(errors, []);
    console.log("Three isolated browser contexts and paired Python worker passed");
  } catch (e) {
    console.log(
      errors,
      await pages[0].evaluate(() => ({
        toast: document.querySelector("#notice")?.textContent,
        draft: R.draft,
        mode: R.mode,
        enabled: Personal.enabled(),
        logs: R.logs.length,
        pending: !!currentTask,
      })),
    );
    for (const p of pages) console.log((await p.innerText("body")).slice(-430));
    throw e;
  } finally {
    await browser.close();
  }
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
