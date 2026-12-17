// Run against the loopback preview only. Uses a real model and a disposable local account.
const assert = require("node:assert/strict");
const { randomUUID } = require("node:crypto");
const { chromium, firefox, webkit } = require("playwright");
const origin = "http://127.0.0.1:18770";

async function check(engine) {
  const browser = await engine.launch();
  const username = "reader_" + randomUUID(), passphrase = randomUUID();
  const calls = [], errors = [];
  const open = async (width, join) => {
    const p = await browser.newPage({viewport: {width, height: 810}, reducedMotion: "reduce"});
    p.setDefaultTimeout(15000);
    p.on("pageerror", e => errors.push(e.message));
    p.on("request", req => {
      if (req.url().startsWith("blob:")) return;
      const url = new URL(req.url());
      if (url.origin !== origin || req.postData()?.includes(passphrase)) errors.push("Unexpected transfer");
      if (req.method() === "POST") calls.push(url.pathname.split("/").pop());
    });
    await p.goto(origin);
    await p.waitForSelector("body[data-preview] #public-login");
    assert.match(await p.innerText("main"), /Free preview/);
    if (join) await p.click("#changeLogin");
    await p.fill("#public-login [name=name]", username);
    await p.fill("#public-login [name=secret]", passphrase);
    await p.click("#public-login button");
    await p.waitForSelector("#prompt");
    assert(await p.evaluate(() => document.documentElement.scrollWidth === innerWidth));
    return p;
  };
  try {
    const p = await open(1240, true);
    await p.fill("#prompt", "What is 16 + 8? Give only the number.");
    await p.click(".send");
    await p.waitForSelector("article.reply", {timeout: 100000});
    assert.match(await p.innerText("article.reply"), /\b24\b/);
    assert.equal(calls.filter(x => x === "confirm").length, 1);
    assert(!calls.includes("archive"));
    await p.click(".model");
    await p.waitForSelector("#public-settings");
    assert.match(await p.innerText("#modal"), /19 of 20 free/);
    assert.equal(await p.locator("[name=cap], [data-do=public-checkout], [data-do=public-earn]").count(), 0);
    await p.getByText("History and portability").click();
    p.once("dialog", d => d.accept());
    await p.click("[data-do=public-backup]");
    await p.waitForSelector("#modal[open]", {state:"hidden"});
    await p.click(".model");
    await p.click("[data-do=public-logout]");
    await p.waitForSelector("#public-login");
    const mobile = await open(390, false);
    await mobile.getByText("History and portability").click();
    await mobile.click("[data-do=public-restore]");
    await mobile.waitForSelector("article.reply");
    assert.match(await mobile.innerText("article.reply"), /\b24\b/);
    assert.deepEqual(errors, []);
    console.log(engine.name(), "signed up, answered, backed up, signed out, restored on mobile");
  } finally {
    await browser.close();
  }
}

(async () => {
  for (const engine of [chromium, firefox, webkit]) await check(engine);
})().catch(e => { console.error(e); process.exitCode = 1; });
