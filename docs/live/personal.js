"use strict";
// Private work is signed by the paired device and sealed to one active worker key.
// The coordinator receives task type, device IDs, timing, and ciphertext.
const Personal = (() => {
  const subtle = crypto.subtle,
    curve = { name: "ECDH", namedCurve: "P-256" };
  const bytes = (s) => new TextEncoder().encode(s);
  const fromHex = (s) => Uint8Array.from(s.match(/../g) || [], (c) => parseInt(c, 16));
  const hex = (b) => Array.from(new Uint8Array(b), (n) => n.toString(16).padStart(2, "0")).join("");
  const b64 = (b) => {
    const u = new Uint8Array(b);
    let out = "";
    for (let j = 0; j < u.length; j += 8192) out += String.fromCharCode(...u.subarray(j, j + 8192));
    return btoa(out);
  };
  let serving = null,
    routing = null,
    manual = null;
  const enabled = () =>
    !!routing &&
    routing.room === R &&
    routing.session === session &&
    now() < sessionUntil &&
    allowed("personal.compute");
  const delay = (ms) => new Promise((r) => setTimeout(r, ms));
  const pair = async () => {
    const k = await subtle.generateKey(curve, false, ["deriveBits"]);
    return { secret: k.privateKey, key: hex(await subtle.exportKey("raw", k.publicKey)) };
  };
  const purpose = (name) => "siri.personal." + name + ".v1";
  function scope() {
    assert(
      personalNode && session && me && allowed("personal.compute") && now() < sessionUntil,
      "Sign in to a verified personal node and enable private tasks for this device.",
    );
    return { owner: state().owner, ledger, device: ownerKey, login: session, chain: profile.chain };
  }
  function live(s) {
    assert(
      s.login === session && s.device === ownerKey && s.chain === profile?.chain && now() < sessionUntil,
      "Device session ended.",
    );
  }
  async function verify(s, packet, activity, peer) {
    live(s);
    const body = await signer.verify(packet, peer, purpose(activity)),
      g = state().devices[peer];
    assert(
      g?.scopes.includes("personal.compute") &&
        g.audience === s.ledger &&
        g.expires > now() &&
        body.owner === s.owner &&
        body.ledger === s.ledger &&
        body.head === (await signer.sha(s.chain.at(-1))) &&
        body.expires > now(),
      "Device approval changed or expired.",
    );
    return body;
  }
  async function shared(keys, peer, id, kind) {
    const k = await subtle.importKey("raw", fromHex(peer), curve, false, []);
    const raw = await subtle.deriveBits({ name: "ECDH", public: k }, keys.secret, 256);
    const base = await subtle.importKey("raw", raw, "HKDF", false, ["deriveKey"]);
    return subtle.deriveKey(
      { name: "HKDF", salt: fromHex(id), info: bytes(purpose(kind)), hash: "SHA-256" },
      base,
      { name: "AES-GCM", length: 256 },
      false,
      ["encrypt", "decrypt"],
    );
  }
  async function seal(s, keys, peer, publicKey, id, task, value, kind) {
    const key = await shared(keys, publicKey, id, kind),
      iv = random(12);
    const body = {
      purpose: purpose(kind),
      owner: s.owner,
      ledger: s.ledger,
      head: await signer.sha(s.chain.at(-1)),
      expires: Math.min(sessionUntil, now() + 300),
      id,
      task,
      peer,
      key: keys.key,
      iv,
    };
    const raw = bytes(JSON.stringify(value));
    assert(raw.length <= 262128, "Reduce this task to under 256 KiB.");
    const data = b64(
      await subtle.encrypt(
        { name: "AES-GCM", iv: fromHex(iv), additionalData: bytes(await signer.sha(body)) },
        key,
        raw,
      ),
    );
    live(s);
    return signer.sign(profile.device, { ...body, data });
  }
  async function open(s, keys, packet, kind, peer) {
    const { data, ...head } = await verify(s, packet, kind, peer);
    assert(head.peer === s.device, "Wrong recipient");
    const key = await shared(keys, head.key, head.id, kind);
    const raw = await subtle.decrypt(
      { name: "AES-GCM", iv: fromHex(head.iv), additionalData: bytes(await signer.sha(head)) },
      key,
      Uint8Array.from(atob(data), (c) => c.charCodeAt(0)),
    );
    live(s);
    return JSON.parse(new TextDecoder().decode(raw));
  }
  async function list(s) {
    const { workers } = await call("personal-list");
    for (const w of workers) await verify(s, w.offer, "offer", w.offer.public);
    return workers;
  }
  async function run(task, input, signal) {
    const s = scope(),
      ignored = new Set();
    for (let retry = 0; retry < 4; retry++) {
      live(s);
      signal.throwIfAborted();
      const workers = await list(s);
      const w = workers.find(
        (w) =>
          !w.busy &&
          !ignored.has(w.offer.public) &&
          w.offer.public !== s.device &&
          w.offer.body.tasks.includes(task),
      );
      if (!w) {
        if (retry < 3 && workers.some((x) => x.busy && x.offer.body.tasks.includes(task))) {
          await delay(3000);
          continue;
        }
        throw Error(
          "No available private worker for " + task + ". Start another device or choose a local engine.",
        );
      }
      const keys = await pair(),
        id = random(16),
        dest = w.offer.public;
      const packet = await seal(s, keys, dest, w.offer.body.key, id, task, input, "request");
      signal.throwIfAborted();
      try {
        await call("personal-send", { packet, offer: await signer.sha(w.offer) });
      } catch (e) {
        if (e.denial === "stale") {
          ignored.add(dest);
          continue;
        }
        throw e;
      }
      try {
        while (now() < packet.body.expires) {
          await delay(3000);
          signal.throwIfAborted();
          live(s);
          const reply = await call("personal-check", { id });
          if (reply.state === "unavailable") {
            if (!["chat", "statistics", "word_count"].includes(task))
              throw Error("Worker disconnected. Check the outcome before repeating this task.");
            ignored.add(dest);
            break;
          }
          if (reply.state !== "complete") continue;
          const output = await open(s, keys, reply.packet, "result", dest);
          assert(
            reply.packet.body.id === id &&
              reply.packet.body.task === task &&
              reply.packet.body.key === w.offer.body.key,
            "Mismatched result",
          );
          assert(output.ok === true, "The worker could not complete this task.");
          return { device: dest, value: output.value };
        }
      } finally {
        if (s.login === session) await call("personal-cancel", { id }).catch(() => {});
      }
      if (!ignored.has(dest)) throw Error("Private task expired.");
    }
    throw Error("No eligible private worker is available.");
  }
  async function compute(task, payload, signal) {
    if (task === "word_count") {
      assert(typeof payload === "string", "Enter text");
      return { words: payload.match(/\S+/g)?.length || 0, characters: [...payload].length };
    }
    if (task === "statistics") {
      assert(
        Array.isArray(payload) &&
          payload.length > 0 &&
          payload.length <= 16000 &&
          payload.every(Number.isFinite),
        "Expected a list of numbers",
      );
      const sum = payload.reduce((a, b) => a + b, 0);
      assert(Number.isFinite(sum), "Sum outside range");
      return {
        count: payload.length,
        sum,
        mean: sum / payload.length,
        minimum: Math.min(...payload),
        maximum: Math.max(...payload),
      };
    }
    assert(
      task === "chat" &&
        typeof payload.question === "string" &&
        payload.question.length <= 3000 &&
        Array.isArray(payload.history) &&
        payload.history.length <= 4 &&
        typeof payload.context === "string" &&
        payload.context.length <= 4000,
      "Invalid question",
    );
    const engine = localEngine(payload.question);
    assert(engine && !engine.computer && !currentTask, "Local model busy or unavailable");
    // Only a local browser engine can be selected on a browser worker.
    const l = { question: payload.question, parts: [], refs: [] };
    await generateLocal(engine, l, signal, payload.history, payload.context, true);
    signal.throwIfAborted();
    return { text: l.parts[0].text, model: engine.label };
  }
  async function work(w, packet) {
    const task = packet.body.task,
      ctl = new AbortController();
    w.job = { id: packet.body.id, ctl };
    let output;
    try {
      const value = await open(w, w.keys, packet, "request", packet.public);
      assert(w.tasks.includes(task), "Task unavailable");
      output = { ok: true, value: await compute(task, value, ctl.signal) };
    } catch {
      output = { ok: false };
    }
    if (!ctl.signal.aborted && w === serving) {
      const reply = await seal(
        w,
        w.keys,
        packet.public,
        packet.body.key,
        packet.body.id,
        task,
        output,
        "result",
      );
      if (!ctl.signal.aborted && w === serving) await call("personal-finish", { packet: reply });
    }
    if (w.job?.ctl === ctl) w.job = null;
  }
  async function tick(w) {
    if (w !== serving) return;
    try {
      live(w);
      if (!w.offer || w.offer.body.expires < now() + 30) {
        const offer = await signer.sign(profile.device, {
          purpose: purpose("offer"),
          head: await signer.sha(w.chain.at(-1)),
          owner: w.owner,
          ledger: w.ledger,
          expires: Math.min(sessionUntil, now() + 600),
          key: w.keys.key,
          tasks: w.tasks,
        });
        await call("personal-offer", { offer });
        w.offer = offer;
      }
      if (w !== serving) return;
      const result = await call("personal-take");
      if (w !== serving) return;
      if (w.job && result.running !== w.job.id) {
        w.job.ctl.abort();
        w.job = null;
      }
      if (result.packet) {
        await verify(w, result.packet, "request", result.packet.public);
        work(w, result.packet).catch((e) => {
          if (serving === w && w.job?.id === result.packet.body.id) {
            w.job = null;
            tell(e.message);
          }
        });
      }
      if (w === serving) w.timer = setTimeout(() => tick(w), 3500);
    } catch (e) {
      if (w === serving) {
        clear();
        tell("Private worker stopped. " + e.message);
      }
    }
  }
  function clear() {
    const w = serving;
    serving = null;
    routing = null;
    if (w) {
      clearTimeout(w.timer);
      w.job?.ctl.abort();
    }
    manual?.abort();
    manual = null;
  }
  function stop() {
    const send = !!session && !!serving;
    clear();
    if (send) return call("personal-stop").catch(() => {});
  }
  const button = (name, title) => btn("personal:" + name, title);
  async function home() {
    const ready = personalNode && session && me && allowed("personal.compute");
    const s = ready ? scope() : null,
      workers = ready ? await list(s) : [];
    if (s) live(s);
    const available = Array.from(
      new Set(workers.flatMap((x) => (x.offer.public !== ownerKey ? x.offer.body.tasks : []))),
    );
    const rows = workers
      .map((w) =>
        box(
          "<b>" +
            esc(state().devices[w.offer.public].label) +
            " · " +
            esc(w.offer.public.slice(0, 10)) +
            "</b>" +
            intro(esc(w.offer.body.tasks.join(", ")) + " · " + (w.busy ? "Working" : "Ready")),
        ),
      )
      .join("");
    show(
      "My private devices",
      note(
        "Only devices on your signed owner list can participate. The coordinator sees task type, timing and device IDs. Inputs and results travel encrypted. A device performing work can read that task.",
      ) +
        (!ready
          ? intro(
              "Unlock your verified node workspace. Under Devices & permissions allow private tasks. When pairing another device, grant private tasks on its invitation. Refresh older devices with the latest signed list.",
            ) + btn("owner", "My SIRI ID")
          : "") +
        (profile
          ? button("sync", "Refresh device list from file") +
            (profile.root ? button("export", "Export signed device list") : "")
          : "") +
        (ready
          ? box(
              "<b>Use other devices</b>" +
                intro(
                  "For this chat only, Auto can send each question, selected excerpts and up to four recent turns to one of your available chat workers. Other chats stay local. Your original files remain here.",
                ) +
                (enabled()
                  ? button("disable", "Stop routing this chat")
                  : button("enable", "Use private workers for this chat")),
            ) +
            box(
              "<b>Offer this device</b>" +
                intro(
                  "One private task at a time while this workspace is open, visible and unlocked. You can withdraw at any time.",
                ) +
                (serving
                  ? button("stop", "Withdraw this device")
                  : form(
                      "personal-start",
                      check(
                        "Allow local model questions if an installed browser engine is available",
                        "chat",
                      ),
                      "Start private worker",
                      "personal:home",
                    )),
            ) +
            rows +
            button("home", "Refresh availability") +
            (available.length
              ? form(
                  "personal-run",
                  select("Private task", "task", available) +
                    '<label class="field">Input as JSON, such as [2,4,6] for statistics or a quoted string for word_count<textarea name="payload" rows="4" required maxlength="120000"></textarea></label>',
                  "Send encrypted task",
                  "personal:home",
                )
              : intro("No other active workers yet."))
          : ""),
      "smartphone",
      true,
    );
  }
  async function act(id) {
    if (id === "home") return home();
    if (id === "export") {
      assert(profile?.root);
      return download("siri-device-list.json", { chain: profile.chain });
    }
    if (id === "sync")
      return show(
        "Refresh device approvals",
        form("personal-sync", inputFile() + pw(), "Verify and refresh"),
      );
    if (id === "cancel") {
      manual?.abort();
      return home();
    }
    if (id === "stop") {
      await stop();
      render();
      return home();
    }
    if (id === "disable") {
      routing = null;
      render();
      return home();
    }
    if (id === "enable") {
      const s = scope(),
        room = R,
        workers = await list(s);
      assert(
        R === room &&
          workers.some((w) => w.offer.public !== s.device && w.offer.body.tasks.includes("chat")),
        "Start a chat worker on another device first.",
      );
      routing = { room, session };
      R.mode = "Auto";
      R.evidenceOnly = false;
      dismiss();
      update();
      tell("Auto now uses your private workers for this chat.");
      return;
    }
  }
  async function submit(f) {
    const formData = new FormData(f);
    if (f.id === "personal-sync") {
      const previous = profile;
      const [saved] = await signer.open(vault, formData.get("secret"), "workspace");
      assert(
        profile === previous &&
          saved.account.device === previous.device &&
          saved.account.root === previous.root,
        "Unlock this device to refresh its signed list.",
      );
      const { chain } = await readFile(formData.get("documentFile"));
      const updated = { ...profile, chain, verified: false };
      const next = await signer.inspect(updated);
      assert(
        profile === previous &&
          next.owner === state().owner &&
          chain.length >= profile.chain.length &&
          (await signer.sha(chain[profile.chain.length - 1])) === (await signer.sha(profile.chain.at(-1))),
        "The approval does not extend this device’s current owner history.",
      );
      profile = updated;
      await save();
      await connect();
      return home();
    }
    if (f.id === "personal-start") {
      const s = scope(),
        keys = await pair();
      live(s);
      assert(!serving, "Private worker already running.");
      const tasks = ["word_count", "statistics"];
      if (formData.get("chat")) {
        const engine = localEngine("private model");
        assert(engine && !engine.computer, "Choose an installed browser model first.");
        tasks.push("chat");
      }
      const w = (serving = { ...s, keys, tasks });
      await tick(w);
      return home();
    }
    if (f.id === "personal-run") {
      assert(!manual, "A task is already running.");
      const task = formData.get("task");
      let payload = JSON.parse(formData.get("payload"));
      if (task === "chat" && typeof payload === "string")
        payload = { question: payload, history: [], context: "" };
      const ctl = (manual = new AbortController()),
        room = R;
      show("Working on your devices", intro(esc(task)) + button("cancel", "Cancel"));
      try {
        const result = await run(task, payload, ctl.signal);
        if (ctl.signal.aborted || manual !== ctl || R !== room) return;
        const text = JSON.stringify(result.value, null, 2);
        room.logs.push({
          question: "Private task · " + task,
          parts: [{ kind: "Private result · " + result.device.slice(0, 10), text }],
          scope: "My devices",
          refs: [],
          at: Date.now(),
        });
        update(true);
        if (modal.open && modal.querySelector('[data-do="personal:cancel"]'))
          show("Private result", dump(text) + button("home", "Devices"));
      } finally {
        if (manual === ctl) manual = null;
      }
    }
  }
  async function answer(l, signal, history, context) {
    const { device, value } = await run("chat", { question: l.question, history, context }, signal);
    signal.throwIfAborted();
    assert(typeof value?.text === "string", "Invalid worker answer");
    l.scope = "Private device · " + device.slice(0, 10);
    l.localAnswer = true;
    l.parts.push({ kind: "Interpretation", text: value.text, model: value.model });
    FollowUp.audit(l, value.text);
  }
  document.addEventListener("visibilitychange", () => {
    if (document.hidden && serving) stop();
  });
  window.addEventListener("pagehide", () => {
    if (serving) stop();
  });
  return { act, submit, enabled, answer, clear };
})();
