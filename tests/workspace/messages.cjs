// Two distinct vaults. Only this disposable node receives synthetic operator attestations.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const url = process.env.SIRI_TEST_ORIGIN;
assert(
  /^http:\/\/127\.0\.0\.1:\d+\/$/.test(url) &&
    process.env.SIRI_TEMPORARY_DB === "yes" &&
    !process.env.SIRI_TEST_OFFLINE,
);
const pass = "temporary fixture password";
const texts = [
  "Canary one 🐦 <b>private</b>",
  "Canary two — offline reply",
  "Canary three — hidden draft",
];
const engine = process.env.BROWSER || "chromium";
const wav = process.env.SIRI_TEST_SPEECH_WAV,
  speech = process.env.SIRI_TEST_SPEECH_PACK;
const voice = engine === "chromium" && wav && speech;
const language = voice && process.env.SIRI_TEST_PACK;
async function run() {
  const browser = await require("playwright")[engine].launch(
    engine === "chromium"
      ? {
          channel: "chrome",
          args: voice
            ? [
                "--use-fake-device-for-media-stream",
                "--use-fake-ui-for-media-stream",
                "--use-file-for-fake-audio-capture=" + wav,
              ]
            : [],
        }
      : {},
  );
  const errors = [],
    pages = [];
  try {
    async function person() {
      const p = await browser.newPage();
      pages.push(p);
      p.setDefaultTimeout(8500);
      p.on("pageerror", (e) => errors.push(e.message));
      p.on("request", (req) => {
        if (
          [pass, ...texts].some((v) => req.postData()?.includes(v)) ||
          /my friend|tomorrow|pcm16|sample_rate/i.test(req.postData() || "")
        )
          errors.push("Plaintext sent to node");
      });
      await p.route("**/*", (r) =>
        r.request().url().startsWith(url) || r.request().url().startsWith("blob:")
          ? r.continue()
          : r.abort(),
      );
      const click = (a) =>
        p
          .locator('[data-do="' + a + '"]:visible')
          .first()
          .click();
      const submit = () => p.locator("dialog button[type=submit]").click();
      const get = async (file) => {
        const event = p.waitForEvent("download");
        await click(file);
        return { path: await (await event).path(), code: await p.innerText("#dmCode") };
      };
      const approve = async (file, label, wrong = false) => {
        await click("dm-import");
        await p.setInputFiles("#dmFile", file.path);
        await p.fill("#dmName", label);
        if (wrong) {
          await p.fill("#dmCompare", "junk");
          await submit();
          await p.getByText(/Codes do not match/).waitFor();
        }
        await p.fill("#dmCompare", file.code);
        await submit();
      };
      const unlock = async () => {
        await click("owner");
        await click("unlock");
        await p.fill("#secret", pass);
        await submit();
        await p.waitForSelector("dialog [data-do=grants]");
        await click("dismiss");
        await click("messages");
        await click("dm-thread:0");
      };
      if (voice)
        await p.addInitScript(() => {
          const md = navigator.mediaDevices;
          const stream = md.getUserMedia.bind(md);
          window.micTracks = [];
          md.getUserMedia = async (opts) => {
            const s = await stream(opts);
            micTracks.push(...s.getAudioTracks());
            return s;
          };
        });
      await p.goto(url);
      if (voice && pages.length === 1) {
        await p.waitForFunction(() => navigator.serviceWorker?.controller);
        await p.waitForSelector('[data-do="dictate:prompt"]:visible');
        await p.evaluate(async () => {
          const md = navigator.mediaDevices;
          const original = md.enumerateDevices.bind(md);
          md.enumerateDevices = async () => [];
          await discovery.refresh();
          if (!document.querySelector(".voiceButton").hidden) throw Error("Absent microphone exposed");
          md.enumerateDevices = original;
          await discovery.refresh(true);
        });
        await p.fill("#prompt", "Keep my local chat draft");
        await click("dictate:prompt");
        await click("importCapability:speech");
        await p.waitForSelector("#packFiles");
        assert.equal(await p.evaluate(() => micTracks.length), 0);
        await p.setInputFiles(
          "#packFiles",
          fs.readdirSync(speech).map((n) => speech + "/" + n),
        );
        await submit();
        await p.waitForSelector("#packBudget", { timeout: 30000 });
        if (language) {
          await click("importCapability:language");
          await p.waitForSelector("#packFiles");
          await p.setInputFiles(
            "#packFiles",
            fs.readdirSync(language).map((n) => language + "/" + n),
          );
          await submit();
          await p.waitForSelector("#packBudget", { timeout: 60000 });
        }
        await click("dismiss");
        assert.equal(await p.inputValue("#prompt"), "Keep my local chat draft");
        await click("dictate:prompt");
        await p.getByText(/Listening · Pause/).waitFor();
        await click("messages");
        assert(await p.evaluate(() => micTracks.every((t) => t.readyState === "ended")));
        await click("dismiss");
        assert.equal(await p.inputValue("#prompt"), "Keep my local chat draft");
        await click("dictate:prompt");
        await p.getByText(/Listening · Pause/).waitFor();
        await p.waitForTimeout(2200);
        await p.getByRole("button", { name: "Stop and transcribe" }).click();
        await p.getByText(/Review the draft before sending/).waitFor({ timeout: 60000 });
        assert.match(await p.inputValue("#prompt"), /^Keep my local chat draft .*friend/i);
        assert.equal(await p.locator("article").count(), 0);
        assert(await p.evaluate(() => micTracks.every((t) => t.readyState === "ended")));
        console.log("Manual stop preserved the AI chat draft and appended local dictation");
      }
      await click("messages");
      await p.getByText(/Sign in with your Sifris ID/).waitFor();
      await p.click("dialog [data-do=owner]");
      await click("create");
      await p.fill("#secret", pass);
      await p.fill("#confirm", pass);
      await submit();
      await p.waitForSelector("[data-do=grants]");
      await require("./verify.cjs")(p);
      await click("trustCheck");
      await p.waitForSelector("dialog [data-do=grants]");
      await p.waitForFunction(() => !!me);
      await click("dismiss");
      await click("messages");
      await click("permissions");
      await p.check("#messaging");
      await p.fill("#secret", pass);
      await submit();
      await p.waitForSelector("dialog [data-do=grants]");
      await click("dismiss");
      await click("messages");
      return { p, click, submit, get, approve, unlock };
    }
    const a = await person(),
      b = await person();
    await a.p.evaluate(async () => {
      const api = await import("./live/siri_olm.js");
      await api.default();
      const { identity, prekey, account } = JSON.parse(api.invite());
      const reply = JSON.parse(api.answer(identity, prekey, "challenge"));
      const state = api.finish(
        JSON.stringify(account),
        reply.identity,
        JSON.stringify(reply.hello),
        "challenge",
      );
      const { packet } = JSON.parse(api.encrypt(state, "first"));
      const before = JSON.stringify(reply.session);
      const decoded = JSON.parse(api.decrypt(before, JSON.stringify(packet)));
      if (decoded.text !== "first") throw Error("Unreadable Olm plaintext");
      const changed = { ...packet, body: packet.body.slice(0, -6) + "aaaaaa" };
      for (const [key, doc] of [
        [before, changed],
        [JSON.stringify(decoded.session), packet],
      ]) {
        let rejected = false;
        try {
          api.decrypt(key, JSON.stringify(doc));
        } catch {
          rejected = true;
        }
        if (!rejected) throw Error("Expected rejection for a changed or already decrypted message");
      }
    });
    await a.click("dm-invite");
    await a.p.fill("#dmName", "Bob");
    await a.submit();
    const invite = await a.get("dm-download:0");
    await b.approve(invite, "Alice", true);
    const reply = await b.get("dm-reply:0");
    await a.approve(reply, "Bob");
    await a.p.waitForSelector("#dmText");
    if (voice) {
      await a.p.fill("#dmText", "Check my draft.");
      await a.click("dictate:dmText");
      await a.p.getByText(/Listening · Pause/).waitFor();
      await a.submit();
      assert.equal(await a.p.locator(".dm-bubble").count(), 0);
      // The fixture includes trailing silence. Wait for capture to finish on its own.
      await a.p.getByText(/Review the draft before sending/).waitFor({ timeout: 60000 });
      const draft = await a.p.inputValue("#dmText");
      console.log("Whisper from synthetic microphone", draft);
      assert.match(draft, /^Check my draft\. .*friend|^Check my draft\. .*tomorrow/i);
      assert.equal(await a.p.locator(".dm-bubble").count(), 0);
      assert(
        await a.p.evaluate(
          () => micTracks.length >= 2 && micTracks.every((t) => t.readyState === "ended"),
        ),
      );
      await a.submit();
      await a.p
        .getByText(/Queued · local/)
        .last()
        .waitFor();
      await b.click("dm-home");
      await b.click("dm-thread:0");
      await b.p.getByText(draft, { exact: true }).waitFor();
    }
    await b.click("dismiss");
    await b.click("lock");
    await b.p.waitForFunction(() => !profile);
    await a.p.fill("#dmText", texts[0]);
    await a.submit();
    await a.p
      .locator(".dm-bubble")
      .filter({ hasText: texts[0] })
      .getByText(/Queued · local/)
      .waitFor();
    await b.unlock();
    await b.p.getByText(texts[0], { exact: true }).waitFor();
    assert.equal(await b.p.locator("#dmFeed b").count(), 0);
    await b.click("dm-sync");
    await b.p.waitForSelector("#dmStatus");
    await b.p.context().setOffline(true);
    await b.p.fill("#dmText", texts[1]);
    await b.submit();
    await b.p
      .getByText(/In outbox/)
      .first()
      .waitFor();
    await b.p.context().setOffline(false);
    await b.click("dm-sync");
    await b.p.getByText(/Queued · local/).waitFor();
    await a.click("dm-sync");
    await a.p.getByText(texts[1], { exact: true }).waitFor();
    await a.click("dm-sync");
    await a.p.waitForFunction(() =>
      document.querySelector("#dmStatus")?.textContent.startsWith("Checked"),
    );
    assert.equal(await a.p.locator(".dm-bubble").count(), voice ? 3 : 2);
    await a.p.fill("#dmText", texts[2]);
    await a.click("dm-ai");
    await a.p.getByText(/Rewrite only the current draft/).waitFor();
    if (language) {
      await a.click("dm-run-ai");
      await a.p.waitForSelector('[data-do="dm-use"]', { timeout: 120000 });
      assert.equal(await a.p.inputValue("#dmText"), texts[2]);
      assert.equal(await a.p.locator(".dm-bubble").count(), 3);
      console.log("Local draft suggestion stayed private until dismissed");
    }
    await a.click("dm-discard");
    await a.click("dm-home");
    await a.click("dm-thread:0");
    await a.p.waitForFunction((text) => document.querySelector("#dmText")?.value === text, texts[2]);
    await a.p.reload();
    await a.p.waitForSelector("#prompt");
    await a.unlock();
    assert.equal(await a.p.inputValue("#dmText"), texts[2]);
    for (const p of pages) {
      assert(
        !(await p.evaluate(async (texts) => {
          const data = JSON.stringify(
            await new Promise((resolve) => {
              db.transaction("profiles").objectStore("profiles").getAll().onsuccess = (e) =>
                resolve(e.target.result);
            }),
          );
          return texts.some((t) => data.includes(t) || JSON.stringify(rooms).includes(t));
        }, texts)),
      );
    }
    for (const width of [320, 1440]) {
      await a.p.setViewportSize({ width, height: 800 });
      assert(await a.p.evaluate(() => modal.scrollWidth <= modal.clientWidth + 1));
      if (process.env.SIRI_SCREENSHOTS)
        await a.p.screenshot({ path: process.env.SIRI_SCREENSHOTS + "/messages-" + width + ".png" });
    }
    await a.click("dm-info");
    await a.click("dm-block");
    await a.click("dm-confirm");
    await a.p.getByText(/Blocked · Local history/).waitFor();
    await b.p.fill("#dmText", "Cannot reach the other end");
    await b.submit();
    await b.p.getByText(/Contact unavailable/).waitFor();
    for (const s of texts)
      assert(!fs.readFileSync(process.env.SIRI_FIXTURE_ROOT + "/fixture.db").includes(s));
    assert.deepEqual(errors, []);
    console.log(engine, "passed mutual contact approval, offline delivery, reload, privacy and block");
  } catch (e) {
    for (const p of pages)
      console.error(
        (
          await p
            .locator("dialog")
            .innerText({ timeout: 1000 })
            .catch(() => "")
        ).slice(-500),
      );
    console.error(errors);
    throw e;
  } finally {
    await browser.close();
  }
}
run().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
