"use strict";
// This script is injected by the hosted service only. No keys or session tokens in web storage.
window.SiriPublic = (() => {
  let seed,
    key,
    token,
    status,
    request,
    locked = false;
  const preview = document.body.dataset.preview === "1";
  const home = preview ? "https://pregenie.github.io/siri/" : "./";
  let showingEarnings = !preview && location.hash === "#earn";
  const bytes = (s) => new TextEncoder().encode(s);
  async function api(op, data = {}, anon = false, binary = false, signal) {
    const url = new URL("/api/public/" + op, location.origin);
    const body = binary ? data : JSON.stringify(data);
    const headers = {
      "Content-Type": binary ? "application/octet-stream" : "application/json",
      "X-SIRI-Workspace": "1",
    };
    if (!anon) {
      const nonce = signer.random();
      const signed = await signer.sign(seed, {
        purpose: "siri.public.request.v1",
        origin: location.origin,
        path: url.pathname,
        query: url.search.slice(1),
        session: await signer.digest(bytes(token)),
        nonce,
        body: await signer.digest(binary ? data : bytes(body)),
      });
      headers.Authorization = "Bearer " + token;
      headers["X-Nonce"] = nonce;
      headers["X-Proof"] = signed.signature;
    }
    const res = await fetch(url, {
      method: "POST",
      body,
      headers,
      credentials: "omit",
      redirect: "error",
      cache: "no-store",
      signal,
    });
    if (op === "download" && res.ok) return res.blob();
    const result = await res.json().catch(() => ({}));
    assert(res.ok, result.detail || "Sifris Public is unavailable. Check your account before retrying.");
    return result;
  }
  const slot = () => "public:" + status.owner;
  const money = (units) => preview && units === 0 ? "Free" :
    status.trial ? units + (units === 1 ? " trial unit" : " trial units") : "$" + (units / 1000).toFixed(3);
  const current = () => status.models.find((m) =>
    m.name === R.provider || (preview && (!R.provider || R.provider === "auto"))
  );
  const label = () =>
    R.mode === "Evidence"
      ? "Evidence"
      : current()?.label || (R.provider && R.provider !== "auto" ? "Unavailable" : "Public · Auto");
  function login(join = false) {
    document.body.classList.add("light");
    $("app").removeAttribute("aria-busy");
    $("app").innerHTML =
      '<main class="publicLogin"><section><a href="' + home + '" class="publicBrand" aria-label="AI We Own home"><img src="./site/mark.svg" width="40" alt=""><span>AI We <strong>Own</strong></span></a>' +
      (document.body.dataset.trial ? "<p><b>Local trial · No real charges</b></p>" : "") +
      "<h1>" +
      (join ? "Join Sifris Public" : showingEarnings ? "Earn with Sifris" : "Sign in to Sifris Public") +
      "</h1>" +
      (preview ?
        "<p>Free preview · Ask up to 20 questions a day while capacity lasts. Sifris processes your questions on its server. No payment or model download needed.</p>" :
        showingEarnings ?
        "<p>Sign in to review contributions and credit receipts. You choose when to share. No purchase or device access is required.</p>" :
        "<p>Use hosted AI without installing a model or offering your device. Review every charge before sending.</p>") +
      '<form id="public-login"><label>Username<input required autocomplete="username" name="name" pattern="[a-zA-Z0-9][a-zA-Z0-9._\\-]{2,47}" maxlength="48" minlength="3" /></label>' +
      '<label>Passphrase<input type="password" name="secret" autocomplete="' +
      (join ? "new-password" : "current-password") +
      '" required minlength="12" maxlength="1024" placeholder="At least 12 characters"></label>' +
      (join
        ? '<input type="hidden" name="join" value="1"><p>Keep this passphrase safe. It protects your encrypted history and cannot be recovered.</p>'
        : "") +
      '<p id="loginError" role="alert"></p><button type="submit">' +
      (join ? "Create account" : "Sign in") +
      " →</button></form>" +
      '<button id="changeLogin">' +
      (join ? "I already have an account" : "Create an account") +
      "</button>" +
      '<a href="' + home + 'app.html">Use Sifris Local for free ↗</a></section></main>';
    $("changeLogin").onclick = () => login(!join);
  }
  async function signIn(f, d) {
    const submit = f.querySelector("button");
    $("changeLogin").disabled = true;
    submit.disabled = true;
    try {
      const name = d.name.toLowerCase(),
        { nonce, box } = await api("challenge", { name }, true);
      assert(
        d.join ? !box : box,
        d.join ? "Choose another username." : "Check your username and passphrase.",
      );
      let envelope = null;
      if (d.join) {
        seed = signer.random();
        key = await signer.derive(d.secret);
        envelope = await signer.seal({ seed, name }, key, "public-key");
      } else {
        const [identity, keys] = await signer.open(box, d.secret, "public-key");
        assert(identity.name === name, "Check the account name");
        seed = identity.seed;
        key = keys;
      }
      const proof = await signer.sign(seed, {
        purpose: "siri.public.login.v1",
        origin: location.origin,
        nonce,
        name,
        box: envelope,
      });
      ({ token } = await api(
        "login",
        { nonce, name, owner: proof.public, signature: proof.signature, box: envelope },
        true,
      ));
      status = await api("status");
      const old = await read(slot());
      const data = old ? await signer.unseal(old.value, key, "public-history") : null;
      assert(!data || data.owner === status.owner, "Account mismatch");
      f.reset();
      await enter(null, null, data, old?.revision);
      discovery.refresh();
      if (showingEarnings) await earnings();
      else if ((!preview && (!status.approved || d.join)) || (!old && status.version)) await panel();
    } catch (e) {
      if ($("loginError")) $("loginError").textContent = e.message;
      else throw e;
    } finally {
      submit.disabled = false;
      if ($("changeLogin")) $("changeLogin").disabled = false;
    }
  }
  const seal = (data) => signer.seal({ ...data, owner: status.owner }, key, "public-history");
  function section(title, body) {
    return '<details class="publicSection"><summary>' + esc(title) + "</summary>" + body + "</details>";
  }
  const action = (key, label) => btn("public-" + key, esc(label), "", "action");
  async function earnings() {
    status = await api("status");
    showingEarnings = true;
    const s = status;
    const request = s.interests.find(r=>r.expires>now());
    const dates = seconds => esc(new Date(seconds*1000).toLocaleString());
    const membership = s.trial
      ? "Private trial. You can try the controls here. No real work, credits or earnings."
      : !s.approved ? "Account awaiting independent approval. Your public key is under Account and privacy."
      : s.linked ? "Your account is linked for credit settlement. Review the agreed reward before starting each task."
      : "A verified membership is needed to receive credits. Ask to join below. Wait for a funded agreement before doing paid work.";
    const requests = request ?
      intro("Request recorded for " + esc({compute:"computing",review:"review",both:"computing and review"}[request.kind]) +
        ". Expires " + dates(request.expires) + ". No device has been offered by this request.") +
        action("interest:withdraw","Withdraw request") :
      s.approved ? form("public-interest",
        '<label>I’m interested in<select name="kind"><option value="compute">Contributing computer time</option><option value="review">Reviewing evidence</option><option value="both">Both</option></select></label>' +
        intro("Share your account key and choice with the operator for 30 days. You can withdraw at any time. This does not start work or authorize device access."),
        s.trial ? "Try an enrollment request" : "Request enrollment") : "";
    const devices = s.resources.map(r=>{
      const offer = s.offers.find(o=>o.model===r.name && o.until>now());
      return "<p><strong>"+esc(r.label)+"</strong><br>"+esc(r.kind+" · "+r.destination)+"<br>"+
        (offer ? "Offered until " + dates(offer.until) : "Off")+"</p>"+
        (offer || s.approved ? action((offer ? "stop:" : "offer:")+r.name,
        (offer ? "Withdraw " : "Offer for one hour · ")+r.label) : "");
    }).join("");
    const work = s.work.map(w=>"<p>"+esc(w.kind==="knowledge"?"Reviewed finding":"Model answer")+" · "+
        (w.settlement ? esc(w.earnings) + " credits earned" : "Awaiting independent acceptance")+
        "<small>Work "+esc(w.id)+(w.settlement ? "<br>Receipt "+esc(w.settlement) : "")+"</small></p>").join("");
    const submissions = s.submissions.map(p=>"<p>"+esc(p.topic)+" · "+esc(p.state)+"</p>"+
        (p.state==="released" ? "" : action("withdraw:"+p.id,"Withdraw"))).join("");
    show("Earn with Sifris",
      '<div class="publicBalance"><strong>Verified earnings</strong><b>'+esc(s.earnings)+' credits</b></div>'+
      intro(membership)+
      (s.approved ? action("propose","Contribute evidence") : "")+submissions+
      section("Join the contributor program",requests)+
      section("Devices and permissions",intro("Only devices configured by their owner appear here. Withdrawing stops new assignments. Your own private devices cannot earn from your own requests.")+
        (devices || intro("No devices enrolled. Request enrollment to get started.")))+
      section("Work and credit receipts",work||intro("No paid assignments yet. Credits depend on independent acceptance of funded work. They are separate from your prepaid usage balance."))+
      action("panel","Account and spending"),"award");
  }
  async function panel() {
    showingEarnings = false;
    status = await api("status");
    const s = status;
    const options = [
      { name: "auto", label: "Automatic · Sifris hosts only" },
      { name: "evidence", label: "Evidence only · Free on this device" },
      ...s.models,
    ];
    const selected = R.mode === "Evidence" ? "evidence" : R.provider || "auto";
    const picker =
      '<label>Processing and model<select name="provider">' +
      options
        .map(
          (m) =>
            '<option value="' +
            esc(m.name) +
            '" ' +
            (selected === m.name ? "selected" : "") +
            ">" +
            esc(m.label + (m.kind ? " · " + m.kind + " · " + money(m.price) : "")) +
            "</option>",
        )
        .join("") +
      "</select></label>";
    const manage = preview
      ? intro(s.remaining + " of " + s.daily + " free answers available today. Shared capacity is limited. Resets at 00:00 UTC. Keep questions and context short. Check important answers independently.") +
        form("public-settings", picker, "Save choices")
      : s.approved
      ? form(
          "public-settings",
          picker +
            "<label>Maximum per answer " +
            (s.trial ? "in trial units" : "in US dollars") +
            '<input name="cap" type="number" min="0" required ' +
            (s.trial ? 'step="1" max="1000000"' : 'step="0.001" max="1000"') +
            ' value="' +
            (s.trial ? s.cap : s.cap / 1000) +
            '"></label>' +
            intro(
              "Zero limits you to free models. Automatic chooses the best task score within your limit, then the lower price. Every charge still requires approval.",
            ),
          "Save choices",
        )
      : intro(
          "Awaiting independent network approval. Share your account key with the operator to verify access. You can still use Sifris Local.",
        );
    show(
      "Sifris Public",
      '<div class="publicBalance"><strong>' +
        esc(s.name) +
        "</strong><b>" +
        esc(money(s.balance)) +
        "</b></div>" +
        (s.trial ? intro("Private trial on this computer. No purchases, earnings or real charges.") : "") +
        manage +
        (s.card && s.approved ? action("checkout", "Add " + money(s.card * 10) + " via Stripe") : "") +
        section(
          preview ? "Recent answers" : "Balance and receipts",
          (s.treasury && s.rate
            ? intro(
                "One Sifris credit buys " +
                  s.rate +
                  " units. Transfer to " +
                  esc(s.treasury) +
                  " with this exact note.",
              ) +
              "<code>siri-public:" +
              esc(location.origin) +
              ":" +
              esc(s.owner) +
              "</code>" +
              form(
                "public-redeem",
                '<label>Settled transfer ID<input name="id" required maxlength="128"></label>',
                "Apply receipt",
              )
            : "") +
            (s.entries
              .map(
                (r) =>
                  "<p>" +
                  esc(r.reason) +
                  " · " +
                  esc(money(r.units)) +
                  "<small>" +
                  esc(r.receipt) +
                  "</small></p>",
              )
              .join("") || intro("No activity yet.")),
        ) +
        section(
          "History and portability",
          intro(
            "Saved on this browser with encryption. Backup sends an encrypted snapshot including drafts, saved readings, and files. Restore opens the saved copy as additional chats. Export saves a readable copy to your device.",
          ) +
            btn("memory", "Chat memory", "message-square") +
            action("backup", "Back up to account") +
            (s.version
              ? action("restore", "Restore account copy") + action("delete", "Delete account copy")
              : "") +
            btn("transfer", "Move one chat to or from Local", "download") +
            action("export", "Export my work"),
        ) +
        (preview ? "" : section(
          "Learning and releases",
          intro(
            "Corrections stay private until you choose to submit evidence for review. No chat or file is included automatically.",
          ) +
            action("propose", "Propose a correction") +
            s.submissions
              .map(
                (p) =>
                  "<p>" +
                  esc(p.topic) +
                  " · " +
                  esc(p.state) +
                  "</p>" +
                  (p.state !== "released" ? action("withdraw:" + p.id, "Withdraw") : ""),
              )
              .join("") +
            s.releases
              .map((r) => action("download:" + r.id, "Download " + r.track + " · " + r.version))
              .join(""),
        ) +
        action("earn","Contributions and earnings")) +
        section(
          "Account and privacy",
          intro(
            "Processing is limited to the destination shown. The public host receives each submitted question. External providers see what you approve. Community computers never receive work automatically.",
          ) +
            "<small>Public key</small><code>" +
            esc(s.owner) +
            "</code>",
        ) +
        '<div class="row between"><a href="' + home + 'app.html">Go to Sifris Local</a>' +
        action("logout", "Sign out") +
        "</div>",
      "lock",
    );
  }
  async function ask(prompt, selected = null, onAnswer = null) {
    if (!preview && !status.approved) return panel();
    if (
      !status.models.some(
        (m) =>
          m.price <= status.cap &&
          (R.provider && R.provider !== "auto" ? m.name === R.provider : m.kind === "hosted"),
      )
    ) {
      await panel();
      return error(Error("Check your model and maximum per answer. Your draft is still here."));
    }
    const room = R;
    const question = prompt || "Review the attached files";
    const refs = selected || snapshot(room, question);
    if (!selected) refs.push(...FollowUp.recall(question, refs));
    const history =
      selected || R.memory === false
        ? []
        : R.logs
            .slice(R.memoryStart || 0)
            .filter((l) => l.hosted && !l.disagreement && l.scope === scope())
            .slice(-3)
            .map(
              (l) =>
                l.question.slice(0, 400) +
                "\n" +
                l.parts.find((x) => x.kind === "Interpretation")?.text.slice(0, 600),
            );
    const evidence = SiriAnalysis.contextFor(refs);
    let context = [...history, evidence].filter(Boolean).join("\n").slice(0, 9000);
    if (preview) {
      assert(bytes(question).length <= 3200, "Shorten the question to fit 3,200 UTF-8 bytes.");
      while (history.length && bytes(question + context).length > 3200) {
        history.shift();
        context = [...history, evidence].filter(Boolean).join("\n").slice(0, 9000);
      }
    }
    request = {
      room,
      refs,
      draft: R.draft,
      selected,
      onAnswer,
      pending: selected ? [] : [...R.pending],
      data: { question, context, model: R.provider || "auto", maximum: status.cap },
    };
    if (context)
      return show(
        "Review evidence",
        intro(
          preview ? "Sifris will receive your question and the text below. Edit or remove any private details. Both must fit within 3,200 UTF-8 bytes." :
          "Only the question and the text below will go to Sifris Public for pricing and processing. Remove anything you wish to keep private.",
        ) +
          form(
            "public-evidence",
            '<label>Evidence and recent context<textarea rows="7" name="context" maxlength="9000">' +
              esc(context) +
              "</textarea></label>",
            preview ? "Send to Sifris · Free" : "Get price",
          ),
      );
    await quote();
  }
  function scope() {
    return R.mode === "Evidence" ? "This browser" : "Sifris Public · " + (current()?.name || "Auto");
  }
  async function quote() {
    const p = request;
    if (preview) assert(bytes(p.data.question + p.data.context).length <= 3200,
      "Shorten the context to fit the preview limit.");
    const quote = await api("quote", p.data);
    if (p !== request || p.room !== R || p.draft !== R.draft) return;
    p.quote = quote;
    if (preview) {
      assert(quote.kind === "hosted" && quote.price === 0 && quote.name === current()?.name &&
        quote.destination === "Sifris host", "The preview model changed. Review your settings.");
      return send({});
    }
    const external = quote.kind !== "hosted";
    show(
      "Review answer cost",
      '<div class="publicBalance"><strong>' +
        esc(quote.label) +
        "</strong><b>" +
        esc(money(quote.price)) +
        "</b></div>" +
        intro(esc(quote.kind + " · " + quote.destination + " · " + quote.revision)) +
        (external
          ? intro(
              "This destination receives the text below. Only send content you have permission to share.",
            )
          : "") +
        '<div class="publicPreview">' +
        esc(p.data.question + "\n" + p.data.context) +
        "</div>" +
        (quote.lessons.length
          ? intro("Includes checked evidence from " + esc(quote.lessons.map((l) => l.source).join(", ")))
          : "") +
        form(
          "public-send",
          external
            ? '<label class="check"><input required type="checkbox" name="external">Allow this destination once</label>'
            : "",
          "Send · " + money(quote.price),
        ) +
        action("panel", "Change model or spending limit"),
    );
  }
  async function send(d) {
    const p = request;
    assert(!currentTask && p?.room === R && p.draft === R.draft, "The draft changed. Review again.");
    const { quote: q } = p;
    const controller = new AbortController();
    currentTask = controller;
    dismiss();
    const sendButton = document.querySelector("#composer .send");
    sendButton.disabled = true;
    sendButton.setAttribute("aria-busy", "true");
    tell("Waiting for " + q.label + "…");
    try {
      const result = await api(
        "confirm",
        { ...p.data, order: q.order, destination: q.name, price: q.price, external: !!d.external },
        false,
        false,
        controller.signal,
      );
      status.balance -= result.price;
      if (preview) status.remaining = result.remaining;
      const room = p.room;
      const log = {
        question: p.data.question,
        at: Date.now(),
        scope: scope(),
        hosted: true,
        refs: p.refs,
        parts: [
          { kind: "Interpretation", model: result.model, text: result.answer },
          {
            kind: "Receipt",
            text: result.model + " · " + money(result.price) + " · " + result.order.slice(0, 12),
          },
          ...result.sources.map((s) => ({
            kind: s.refuted ? "Refuted" : "Checked",
            text: s.finding + " · " + s.source,
          })),
        ],
      };
      room.logs.push(log);
      if (room.name === "New chat") room.name = log.question.slice(0, 44);
      if (!p.selected && room.draft === p.draft) room.draft = "";
      const provenance = log.parts.splice(1);
      FollowUp.audit(log, result.answer);
      log.parts.push(...provenance);
      if (p.onAnswer) p.onAnswer(log.parts[0].text);
      for (const f of p.pending) if (!room.files.some((x) => x.digest === f.digest)) room.files.push(f);
      room.pending = room.pending.filter((f) => !p.pending.includes(f));
      $("notice").textContent = "";
      request = null;
    } catch (e) {
      throw Error(controller.signal.aborted ? "Stopped here. Check receipts before retrying." : e.message);
    } finally {
      sendButton.disabled = false;
      sendButton.removeAttribute("aria-busy");
      if (controller === currentTask) {
        currentTask = null;
        update(true);
      }
    }
  }
  async function submit(f) {
    const d = Object.fromEntries(new FormData(f));
    switch (f.id) {
      case "public-login":
        return signIn(f, d);
      case "public-settings":
        if (!preview) status.cap = (
          await api("limit", { units: Math.round(Number(d.cap) * (status.trial ? 1 : 1000)) })
        ).cap;
        R.mode = d.provider === "evidence" ? "Evidence" : "Auto";
        R.provider = R.mode === "Evidence" ? "auto" : d.provider;
        dismiss();
        update();
        return;
      case "public-evidence":
        request.data.context = d.context;
        return quote();
      case "public-send":
        return send(d);
      case "public-interest":
        await api("interest", {kind:d.kind});
        return earnings();
      case "public-propose":
        await api("propose", { topic: d.topic, evidence: d.evidence, consent: !!d.consent });
        break;
      case "public-redeem":
        await api("redeem", { id: d.id });
        break;
    }
    if (showingEarnings) return earnings();
    await panel();
  }
  async function act(action) {
    const [op, id] = action.split(":");
    switch (op) {
      case "public-earn":
        return earnings();
      case "public-interest":
        await api("interest", {kind:id});
        return earnings();
      case "public-logout":
        if (currentTask) throw Error("Wait until the current answer finishes.");
        await save();
        try {
          await api("logout");
        } finally {
          locked = true;
          location.replace("/public.html");
        }
        return;
      case "public-checkout": {
        await save();
        const { url } = await api("checkout");
        location.assign(url);
        return;
      }
      case "public-offer":
      case "public-stop":
        await api("offer", { model: id, hours: op === "public-offer" ? 1 : 0 });
        return earnings();
      case "public-export": {
        const text = rooms
          .map(
            (room) =>
              "# " +
              room.name +
              "\n\n" +
              room.logs
                .map(
                  (l) =>
                    "## " + l.question + "\n\n" + l.parts.map((p) => p.kind + " · " + p.text).join("\n\n"),
                )
                .join("\n\n"),
          )
          .join("\n\n");
        download("Sifris-work.md", text, "text/markdown");
        return download("Sifris-work.json", durableData());
      }
      case "public-backup":
      case "public-delete": {
        const deleting = op === "public-delete";
        if (
          !confirm(
            deleting
              ? "Delete the encrypted copy from your account?"
              : "Replace the account copy with this encrypted workspace?",
          )
        )
          return;
        const { version } = await api("archive", {
          version: status.version,
          box: deleting ? null : await seal(durableData()),
        });
        status.version = version;
        dismiss();
        return tell(deleting ? "Account copy deleted" : "Encrypted account copy saved");
      }
      case "public-restore": {
        const { box } = await api("history");
        assert(box, "No backup is available.");
        const restored = await signer.unseal(box, key, "public-history");
        assert(restored.owner === status.owner, "Wrong account");
        const incoming = restored.rooms.map((room) => ({
          ...room,
          id: random(12),
          name: "Restored · " + room.name,
        }));
        assert(!S() && !currentTask, "Stop active work before restoring.");
        dismiss();
        await enter(null, null, { rooms: [...rooms, ...incoming], current: incoming[0].id }, revision);
        return update();
      }
      case "public-download": {
        const blob = await api("download", { id });
        const a = document.createElement("a");
        a.href = URL.createObjectURL(blob);
        a.download = "siri-" + id.slice(0, 12) + ".zip";
        a.click();
        return setTimeout(() => URL.revokeObjectURL(a.href), 30000);
      }
      case "public-withdraw":
        await api("withdraw", { id });
        if (showingEarnings) return earnings();
        break;
      case "public-propose":
        return show(
          "Submit evidence for review",
          intro(
            "Remove private information. Write a claim, what supports or refutes it, and how someone else can check it.",
          ) +
            form(
              "public-propose",
              '<label>Topic<input name="topic" minlength="3" maxlength="140" required></label><label>Evidence and source<textarea name="evidence" minlength="12" maxlength="4000" rows="5" required></textarea></label><label class="check"><input type="checkbox" required name="consent">Share this text for review and allow verified findings to be published and used for training.</label>',
              "Submit for review",
            ),
        );
    }
    return panel();
  }
  window.addEventListener("pageshow", (e) => {
    if (e.persisted || locked) location.reload();
  });
  return {
    preview,
    login,
    ask,
    submit,
    act,
    scope,
    label,
    seal,
    slot,
    panel,
    name: () => status?.name,
    hint: () =>
      preview ? "Free preview · " + status.remaining + " answers left today · Account" :
      status.approved
        ? money(status.balance) + " available · Manage public AI"
        : "Public access pending · View account",
    handles: (a) =>
      a.startsWith("public-") ||
      ["owner", "about", "scope", "myDevices", "installed", "models", "lock", "messages", "admin"].includes(
        a,
      ),
    files: () => status?.files && status?.approved,
    research: () => status?.research && status?.approved,
    search: (kind, query) => api("search", { kind, query, approved: true }),
    extract: (bytes, ext, signal) => {
      assert(
        status.files &&
          confirm(
            "Upload this " +
              ext.toUpperCase() +
              " file to Sifris Public for extraction? Only approve files you want the server to process.",
          ),
        "File upload canceled or unavailable",
      );
      return api("extract?format=" + encodeURIComponent(ext), bytes, false, true, signal);
    },
  };
})();
