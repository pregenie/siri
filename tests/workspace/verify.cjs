// Explicitly ask the local test harness to witness one disposable device.
const fs = require("node:fs"),
  path = require("node:path");
module.exports = async (page) => {
  const file = path.join(process.env.SIRI_FIXTURE_ROOT, "verify.json");
  fs.writeFileSync(file + ".part", JSON.stringify(await page.evaluate(() => [ledger, ownerKey])));
  fs.renameSync(file + ".part", file);
  for (let i = 0; i < 150; i++) {
    if (!fs.existsSync(file)) return;
    await new Promise((done) => setTimeout(done, 60));
  }
  throw Error("Missing fixture witnesses");
};
