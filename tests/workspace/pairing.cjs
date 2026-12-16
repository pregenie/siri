// Independent client vaults, one isolated authoritative node. No real membership or payment.
const { chromium } = require("playwright"),
  assert = require("node:assert/strict");
const url = process.env.SIRI_TEST_ORIGIN;
assert(
  /^http:\/\/127\.0\.0\.1:\d+\/$/.test(url) &&
    process.env.SIRI_TEMPORARY_DB === "yes" &&
    !process.env.SIRI_TEST_OFFLINE,
);
const pass = "temporary fixture password",
  kit = "standalone test kit password",
  dataKey = "standalone data password";
async function run() {
  const b = await chromium.launch({ channel: "chrome" }),
    errors = [];
  try {
    async function client() {
      const page = await b.newPage();
      page.setDefaultTimeout(6500);
      page.on("pageerror", (e) => errors.push(e.message));
      page.on("request", (r) => {
        if ([pass, kit, dataKey].some((x) => r.postData()?.includes(x)))
          errors.push("secret crossed transport");
      });
      await page.route("**/*", (r) =>
        r.request().url().startsWith(url) || r.request().url().startsWith("blob:")
          ? r.continue()
          : r.abort(),
      );
      await page.goto(url);
      await page.waitForSelector("#prompt");
      const click = (a) =>
        page
          .locator('[data-do="' + a + '"]:visible')
          .first()
          .click();
      const fill = async (values) => {
        for (const [name, value] of Object.entries(values)) await page.fill("#" + name, value);
      };
      const submit = async (values = {}, file) => {
        if (file) await page.setInputFiles("#documentFile", file);
        await fill(values);
        await page.click("dialog button[type=submit]");
      };
      return {
        page,
        click,
        submit,
        fill,
        wait: (action) => page.waitForSelector('dialog [data-do="' + action + '"]'),
        code: () => page.innerText("dialog code"),
        async receive(values, file) {
          const dl = page.waitForEvent("download");
          await submit(values, file);
          return (await dl).path();
        },
      };
    }
    const owner = await client(),
      phone = await client(),
      fresh = await client();
    await owner.click("owner");
    await owner.click("create");
    await owner.submit({ secret: pass, confirm: pass });
    await owner.wait("grants");
    const ownerID = await owner.code();
    await owner.click("dismiss");
    await owner.fill({ prompt: "Private archive draft" });
    await owner.click("owner");
    await owner.click("archive");
    const archive = await owner.receive({ secret: pass, dataKey, dataConfirm: dataKey });
    await owner.click("dismiss");
    await owner.click("myDevices");
    await owner.click("personal:add");
    await owner.click("invite:personal");
    assert(await owner.page.isChecked("#personal"));
    await owner.page.uncheck("#personal");
    const invitation = await owner.receive({ secret: pass });
    await phone.click("myDevices");
    await phone.click("personal:add");
    await phone.click("respond");
    const response = await phone.receive({ secret: pass, confirm: pass }, invitation);
    const code = await phone.code();
    await owner.click("grants");
    await owner.click("approve");
    const grant = await owner.receive({ code, secret: pass }, response);
    await phone.click("finish");
    await phone.submit({ secret: pass }, grant);
    await phone.wait("grants");
    assert.equal(await phone.code(), ownerID);
    assert.equal(await phone.page.locator("dialog [data-do=backup]").count(), 0);
    await phone.click("dismiss");
    await phone.click("sensors");
    await phone.click("preview:display");
    await phone.page.waitForSelector("#readings .sens");
    await phone.click("sensor:0");
    await phone.click("history:0");
    assert.equal(await phone.page.locator("[data-do^='sync:']").count(), 0);
    await phone.click("dismiss");
    await phone.click("stopall");
    await phone.click("sensors");
    await phone.click("define:manual");
    await phone.submit({ system: "Local system", sample: "27" });
    await phone.click("sensor:1");
    await phone.click("history:1");
    assert.equal(await phone.page.locator("[data-do^='sync:']").count(), 0);
    await phone.click("dismiss");
    await require("./verify.cjs")(phone.page);
    const denied = await phone.page.evaluate(async () => {
      try {
        await call("capture", {});
        return "";
      } catch (e) {
        return e.message;
      }
    });
    assert.match(denied, /inputs.send/);
    await phone.click("admin");
    await phone.click("devices");
    await phone.click("jobs");
    await phone.page.getByText(/No jobs for this account/).waitFor();
    await phone.click("dismiss");
    await owner.click("grants");
    await owner.click("approve");
    await owner.submit({ code, secret: pass }, response);
    await owner.page.waitForSelector("#error");
    await owner.click("dismiss");
    await owner.click("owner");
    await owner.click("grants");
    await owner.page.click('[data-do^="revoke:"]');
    await owner.submit({ secret: pass });
    await owner.wait("grants");
    await phone.click("admin");
    await phone.click("devices");
    await phone.click("jobs");
    await phone.page.waitForSelector("#error");
    await owner.click("backup");
    const ownerKit = await owner.receive({ kit, repeat: kit, secret: pass });
    await fresh.click("owner");
    await fresh.click("restore");
    await fresh.submit(
      { expected: ownerID, kit: "invalid passphrase", secret: pass, confirm: pass },
      ownerKit,
    );
    await fresh.page.waitForSelector("#error");
    await fresh.submit({ kit });
    await fresh.wait("reconcile");
    await require("./verify.cjs")(fresh.page);
    await fresh.click("reconcile");
    await fresh.submit({ secret: pass });
    await fresh.wait("grants");
    assert.equal(await fresh.code(), ownerID);
    assert.match(await fresh.page.innerText("dialog"), /Signed in · checked on use/);
    await fresh.click("unarchive");
    await fresh.submit({ secret: pass, dataKey }, archive);
    await fresh.wait("grants");
    await fresh.click("dismiss");
    await fresh.page.locator(".thread button").filter({ hasText: "Imported" }).first().click();
    assert.equal(await fresh.page.inputValue("#prompt"), "Private archive draft");
    await owner.click("audit");
    await owner.page.waitForSelector("#error");
    assert.deepEqual(errors, []);
    console.log(
      "Independent browser profiles passed pairing, revocation, recovery, private archive and stale authority checks",
    );
  } finally {
    await b.close();
  }
}
run().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
