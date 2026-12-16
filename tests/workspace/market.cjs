const { chromium } = require("playwright"),
  assert = require("node:assert/strict");
const url = process.env.SIRI_TEST_ORIGIN;
assert(/^http:\/\/127\.0\.0\.1:\d+\/$/.test(url) && process.env.SIRI_TEMPORARY_DB === "yes");
const fs = require("node:fs"),
  path = require("node:path");
async function run() {
  const browser = await chromium.launch({ channel: "chrome" });
  try {
    let requests = 0;
    const pass = "test ledger browser passphrase";
    async function init(member) {
      const p = await browser.newPage();
      p.setDefaultTimeout(6500);
      await p.route("**/api/v2/command", async (route) => {
        if (route.request().postDataJSON().proof.body.op === "settle") {
          requests++;
          const reply = await route.fetch();
          assert(reply.ok(), await reply.text());
          return route.abort();
        }
        return route.continue();
      });
      await p.goto(url);
      await p.waitForSelector("#prompt");
      const encrypted = JSON.parse(
        fs.readFileSync(path.join(process.env.SIRI_ENCRYPTED_FIXTURES, member, "device.json")),
      );
      // Only stage the encrypted test vault. Everything from unlock to posting uses the visible interface.
      await p.evaluate(
        async ([enc, phrase]) => {
          const [account] = await signer.open(enc, phrase, "device");
          const v = await signer.seal(
            { account, data: { rooms: [] } },
            await signer.derive(phrase),
            "workspace",
          );
          await write("secure", v, 0);
        },
        [encrypted, pass],
      );
      await p.reload();
      await p.waitForSelector("#prompt");
      const click = (a) =>
        p
          .locator('[data-do="' + a + '"]:visible')
          .first()
          .click();
      const submit = async (secret = false) => {
        if (secret) await p.fill("#secret", pass);
        await p.click("dialog button[type=submit]");
      };
      await click("owner");
      await click("unlock");
      await submit(true);
      await p.waitForSelector("dialog [data-do=grants]");
      await click("dismiss");
      return { p, click, submit };
    }
    const b = await init("devon"),
      s = await init("marcus");
    await b.click("admin");
    await b.click("credits");
    await b.p.waitForSelector("dialog h1");
    assert.equal(await b.p.innerText("dialog h1"), "18");
    const statement = await b.p.innerText("dialog");
    assert.match(statement, /Awaiting verification\s*2/);
    assert.match(statement, /In personal escrow\s*0/);
    await b.click("filter");
    await b.submit();
    await b.p.waitForSelector("dialog h1");
    await b.click("dismiss");
    await b.click("admin");
    await b.click("market");
    await b.click("listing:0");
    const ledger = await b.p.evaluate(() => market[0].ledger);
    await b.click("dismiss");
    await b.p.context().setOffline(true);
    await b.click("admin");
    await b.click("market");
    await b.click("orderDraft");
    await b.p.fill("#listingId", "repair-01");
    assert.equal(await b.p.inputValue("#originLedger"), ledger);
    await b.p.fill("#price", "12");
    await b.submit();
    await b.p.getByText("Saved privately", { exact: true }).waitFor();
    await b.click("dismiss");
    await b.p.context().setOffline(false);
    await b.click("admin");
    await b.click("market");
    await b.click("checkDraft:0");
    await b.p.getByText("Latest listed terms").waitFor();
    assert.match(await b.p.innerText("dialog"), /Available\s*5/);
    await b.click("listing:0");
    await b.click("offer:0");
    await b.p.fill("#price", "12");
    await b.submit();
    await b.submit(true);
    await b.p.waitForSelector('[data-do="review:0"]');
    await b.click("dismiss");
    await s.click("admin");
    await s.click("market");
    await s.click("orders");
    await s.click("review:0");
    await s.click("counter:0");
    await s.p.fill("#price", "15");
    await s.submit();
    await s.submit(true);
    await s.p.waitForSelector('[data-do="review:0"]');
    await b.click("admin");
    await b.click("market");
    await b.click("orders");
    await b.click("review:0");
    await b.click("agree:0");
    await b.click("review:0");
    await b.p.waitForSelector("#trade-payment");
    assert.match(await b.p.innerText("dialog"), /Remaining\s*3/);
    assert.equal(requests, 0);
    await b.submit(true);
    await b.p.getByText("Order receipt", { exact: true }).waitFor();
    assert.equal(requests, 1);
    assert.match(await b.p.innerText("dialog"), /unverified/);
    await b.click("dismiss");
    await b.click("admin");
    await b.click("market");
    await b.click("checkDraft:0");
    await b.p.getByText("Latest listed terms").waitFor();
    assert.match(await b.p.innerText("dialog"), /Available\s*4/);
    assert.equal(requests, 1);
    console.log(
      "One payment after explicit review. Recovered the receipt after dropping the committed response.",
    );
  } finally {
    await browser.close();
  }
}
run().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
