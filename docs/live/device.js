"use strict";
// Standalone PWA. No node transport, server credentials, remote model inference or telemetry.
const deviceRoom = (() => {
  const el = (id) => document.getElementById(id);
  const assetBase = new URL("./assets/", location.href).href;
  const ready = { speech: false, vision: false, language: false };
  const features = Object.keys(ready);
  const labels = { speech: "English speech", vision: "Text and scenes", language: "AI answers" };
  const workers = new Map();
  const namePattern = /^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}$/;
  let db,
    notify,
    current,
    grid,
    ocr,
    clearing = false;
  const stamp = () => new Date().toISOString();
  let heldLabel = null;
  function holdLabel(reading) {
    // Keep the original derived report during editing even after timeline rollover.
    heldLabel = reading ? structuredClone(reading) : null;
  }
  function empty() {
    return { cursor: 0, timeline: [], conversation: [], sensors: [], media: [], transcripts: [] };
  }
  // IndexedDB serializes concurrent read-modify-write operations even in separate tabs.
  // Media processing and inference happen outside the transaction.
  function transaction(room, change) {
    return new Promise((resolve, reject) => {
      const tx = db.transaction("rooms", change ? "readwrite" : "readonly");
      const store = tx.objectStore("rooms");
      const req = store.get(room);
      let result, failure;
      req.onsuccess = () => {
        const state = req.result || empty();
        try {
          if (change) {
            result = change(state);
            if (result === null) store.delete(room);
            else store.put(state, room);
          } else result = state;
        } catch (e) {
          failure = e;
          tx.abort();
        }
      };
      tx.oncomplete = () => resolve(result);
      tx.onabort = () => reject(failure || tx.error || Error("Storage unavailable."));
    });
  }

  function infer(task, data, append) {
    return SiriCapabilities.use(task, () => runModel(task, data, append));
  }
  function runModel(task, data, append) {
    if (!ready[task]) throw Error("Model unavailable.");
    if (!workers.has(task)) workers.set(task, new Worker("./models.js", { type: "module" }));
    const worker = workers.get(task);
    return new Promise((resolve, reject) => {
      const id = crypto.randomUUID();
      const timeout = setTimeout(fail, task === "language" ? 120000 : 30000);
      function cleanup() {
        clearTimeout(timeout);
        worker.removeEventListener("message", receive);
        worker.removeEventListener("error", fail);
      }
      function fail() {
        cleanup();
        worker.terminate();
        workers.delete(task);
        reject(Error("On-device " + task + " failed. Check memory and browser support."));
      }
      function receive(e) {
        if (e.data.id !== id) return;
        if (e.data.error) return fail();
        if (e.data.delta !== undefined) {
          append?.(e.data.delta);
          return;
        }
        cleanup();
        resolve(e.data.result);
      }
      worker.addEventListener("message", receive);
      worker.addEventListener("error", fail);
      worker.postMessage({ id, task, data });
    });
  }
  async function reader() {
    const script = document.createElement("script");
    await new Promise((resolve, reject) => {
      script.onload = resolve;
      script.onerror = reject;
      script.src = assetBase + "tesseract.min.js";
      document.head.appendChild(script);
    });
    return window.Tesseract.createWorker("eng", 1, {
      workerPath: assetBase + "worker.min.js",
      workerBlobURL: false,
      corePath: assetBase + "tesseract-core-lstm.wasm.js",
      langPath: assetBase,
      cacheMethod: "none",
      errorHandler: () => {},
    });
  }
  async function readText(pixels, width, height) {
    const canvas = document.createElement("canvas");
    canvas.width = width;
    canvas.height = height;
    const ctx = canvas.getContext("2d"),
      image = ctx.createImageData(width, height);
    for (let i = 0, j = 0; i < pixels.length; i += 3, j += 4) {
      image.data[j] = pixels[i];
      image.data[j + 1] = pixels[i + 1];
      image.data[j + 2] = pixels[i + 2];
      image.data[j + 3] = 255;
    }
    ctx.putImageData(image, 0, 0);
    ocr ??= reader();
    const worker = await ocr;
    const result = await worker.recognize(canvas, {}, { blocks: true });
    return (result.data.blocks || [])
      .flatMap((b) => b.paragraphs)
      .flatMap((p) => p.lines)
      .flatMap((line) => line.words)
      .filter((w) => w.confidence >= 55)
      .map((w) => w.text)
      .join(" ")
      .trim()
      .slice(0, 512);
  }

  async function media(packet) {
    const { pcm16, rgb24, ...input } = packet;
    const bytes = Uint8Array.from(atob(pcm16 || rgb24), (s) => s.charCodeAt(0));
    const view = { recognition: "off" };
    if (input.kind === "audio") {
      const floats = new Float32Array(bytes.length / 2);
      const raw = new DataView(bytes.buffer);
      let power = 0,
        peak = 0,
        clips = 0;
      for (let i = 0; i < floats.length; i++) {
        const x = (floats[i] = raw.getInt16(i * 2, true) / 32768);
        power += x * x;
        peak = Math.max(peak, Math.abs(x));
        if (Math.abs(x) >= 0.999) clips++;
      }
      const db = (v) => Math.round(200 * Math.log10(Math.max(0.00001, v))) / 10;
      view.rms_dbfs = db(Math.sqrt(power / floats.length));
      view.peak_dbfs = db(peak);
      view.clipped = clips >= floats.length * 0.01;
      view.summary =
        "Sound level " +
        view.rms_dbfs +
        " dBFS. Peak " +
        view.peak_dbfs +
        " dBFS." +
        (view.clipped ? " Clipping." : "");
      if (packet.transcribe) {
        view.recognition = "skipped";
        if (!view.clipped && floats.length >= 8000 && view.rms_dbfs >= -55) {
          try {
            view.transcript = await infer("speech", floats);
            view.recognition = "whisper-tiny.en";
          } catch {
            view.recognition = "failed";
          }
        }
      }
      return { input, view };
    }
    const { width, height } = input;
    const cells = new Float32Array(192),
      counts = new Uint32Array(192);
    let sum = 0,
      min = 255,
      max = 0;
    for (let i = 0, j = 0; i < bytes.length; i += 3, j++) {
      const y = 0.299 * bytes[i] + 0.587 * bytes[i + 1] + 0.114 * bytes[i + 2];
      min = Math.min(y, min);
      max = Math.max(max, y);
      sum += y;
      const k =
        Math.floor(((j % width) * 16) / width) + 16 * Math.floor((Math.floor(j / width) * 12) / height);
      cells[k] += y;
      counts[k]++;
    }
    for (let i = 0; i < 192; i++) cells[i] /= counts[i];
    view.brightness_pct = Math.round((1000 * sum) / (width * height * 255)) / 10;
    view.summary = "Brightness " + view.brightness_pct + "%.";
    if (packet.recognize) {
      view.recognition = "skipped";
      if (max - min >= 8) {
        const [text, scene] = await Promise.allSettled([
          SiriCapabilities.use("vision", () => readText(bytes, width, height)),
          infer("vision", { pixels: new Uint8ClampedArray(bytes.buffer), width, height }),
        ]);
        view.visible_text = text.value || "";
        view.labels = scene.value || [];
        view.recognition =
          text.status === "fulfilled" && scene.status === "fulfilled" ? "tesseract-mobilevit" : "failed";
      }
    }
    return { input, view, cells };
  }

  function interpret(state, input, view, cells) {
    const { kind, source, session, sequence } = input;
    const sensor = kind === "sensor",
      audio = kind === "audio";
    const list = sensor ? state.sensors : state.media;
    const prev = list.find((r) => r.input.source === source && r.input.kind === kind);
    if (sensor) {
      if (
        !namePattern.test(source) ||
        !Number.isFinite(input.value) ||
        Math.abs(input.value) > 1e100 ||
        !/^[a-zA-Z0-9°%µ/²._-]{1,24}$/.test(input.unit)
      )
        throw Error("Check source, value and unit.");
      if (!prev && list.length >= 64) throw Error("Room full. Start a new room.");
      if (prev && prev.input.unit !== input.unit) throw Error("Use a new source for a different unit.");
      view.usable = true;
      view.summary = "Baseline established.";
    }
    const metric = sensor ? "value" : audio ? "rms_dbfs" : "brightness_pct";
    const number = (r) => (sensor ? r.input.value : r.view[metric]);
    const value = sensor ? input.value : view[metric];
    const time = Date.parse(input.at || stamp());
    const span = prev ? time - Date.parse(prev.input.at || prev.received_at) : Infinity;
    if (!view.clipped)
      Object.assign(view, {
        forecast: value,
        method: "hold",
        comparisons: 0,
        hold_error: 0,
        trend_error: 0,
      });
    if (
      !prev ||
      span < 0 ||
      span > (sensor ? 60000 : 12000) ||
      prev.input.session !== session ||
      prev.input.sequence + 1 !== sequence ||
      (cells &&
        (grid?.cursor !== prev.cursor ||
          prev.input.width !== input.width ||
          prev.input.height !== input.height))
    )
      return;
    view.previous = prev.cursor;
    const before = number(prev),
      delta = value - before,
      prior = prev.view;
    if (view.forecast !== undefined && prior.forecast !== undefined) {
      view.absolute_error = Math.abs(value - prior.forecast);
      const trend = value + delta;
      view.trend = sensor ? trend : Math.max(audio ? -100 : 0, Math.min(audio ? 0 : 100, trend));
      if (prior.trend !== undefined) {
        view.comparisons = prior.comparisons + 1;
        view.hold_error = prior.hold_error + Math.abs(delta);
        view.trend_error = prior.trend_error + Math.abs(value - prior.trend);
        if (view.comparisons >= 3 && view.trend_error < view.hold_error) {
          view.method = "trend";
          view.forecast = view.trend;
        }
      }
    }
    let question;
    if (sensor) {
      view.summary = delta ? "Change " + Number(delta.toPrecision(5)) + " " + input.unit + "." : "Steady.";
      if (before !== 0 && Math.abs(delta) >= 0.2 * Math.abs(before))
        question =
          source + " changed from " + before + " to " + value + " " + input.unit + ". What changed?";
    } else if (audio) {
      if (delta >= 12 && value >= -45) question = "The sound level rose sharply. What changed nearby?";
    } else {
      const diff = cells.map((v, i) => v - grid.cells[i]).sort();
      const mid = (diff[95] + diff[96]) / 2;
      view.changed_pct = Math.round((1000 * diff.filter((d) => Math.abs(d - mid) >= 20).length) / 192) / 10;
      view.summary += " " + view.changed_pct + "% of image regions changed.";
      if (view.changed_pct >= 15 || Math.abs(delta) >= 25)
        question = "The camera view changed. What moved or changed in view?";
    }
    if (prior.asked_at && time - prior.asked_at < 30000) view.asked_at = prior.asked_at;
    else if (question) {
      view.follow_up = question;
      view.asked_at = time;
      view.evidence = [prev.cursor];
    }
  }

  function facts(state) {
    const now = Date.now(),
      rows = [];
    for (const r of [...state.sensors, ...state.media]) {
      const d = r.input,
        v = r.view;
      if (now - Date.parse(d.at || r.received_at) > (d.kind === "sensor" ? 60000 : 12000)) continue;
      rows.push({
        id: r.cursor,
        key: d.source,
        kind: d.kind,
        text: d.kind === "sensor" ? d.value + " " + d.unit : v.summary,
        visible: v.visible_text,
        labels: v.labels,
        forecast: v.forecast,
      });
    }
    for (const r of [
      ...state.transcripts,
      ...state.conversation.filter((r) => r.input.kind === "text").slice(-4),
      ...state.conversation.filter((r) => r.input.kind === "question").slice(-3),
    ]) {
      rows.push({
        id: r.cursor,
        key: r.input.source,
        kind: r.input.kind === "question" ? "question" : "report",
        text: (r.view.transcript || r.input.text).slice(0, 512),
        at: r.received_at,
      });
    }
    return rows;
  }

  async function record(room, input, view = {}, cells) {
    if (clearing) throw Error("Room closed.");
    const result = await transaction(room, (state) => {
      const kind = input.kind;
      const reading = ["sensor", "audio", "video"].includes(kind);
      if (kind === "label") {
        // Labels survive timeline rollover. Never silently evict a saved correction.
        const labels = state.labels ??= [];
        if (labels.length >= 500) throw Error("Label history full. Use a new room.");
        const head = labels.findLast((r) => r.input.target === input.target);
        if ((head?.cursor ?? null) !== input.replaces) throw Error("Label changed. Review it again.");
        const target = state.timeline.find((r) => r.cursor === input.target) || head?.view.reading ||
          (heldLabel?.cursor === input.target && state.cursor >= input.target ? heldLabel : null);
        if (!target || !["sensor", "audio", "video"].includes(target.input.kind) ||
            (target.input.quality || "ok") !== "ok")
          throw Error("This report is no longer available. Choose a retained reading.");
        if (!input.label.trim() || input.label.length > 160 ||
            !["Observed", "Unsure", "Retracted"].includes(input.certainty) ||
            (!head && input.certainty === "Retracted")) throw Error("Invalid human report.");
        const summary = target.input.kind === "sensor" ? target.input.value + " " + target.input.unit
          : target.view.summary;
        view = { summary: "Human report · Unverified", about_source: target.input.source,
          target_at: target.input.at || target.received_at, target_summary: summary,
          reading: { cursor: target.cursor, received_at: target.received_at,
            input: target.input, view: { summary: target.view.summary } } };
      }
      if (reading) interpret(state, input, view, cells);
      const evidence = kind === "question" ? facts(state) : [];
      if (kind === "question") view.evidence = evidence.map((f) => f.id);
      const row = { input, view, cursor: ++state.cursor, received_at: stamp() };
      if (kind === "label") state.labels.push(row);
      if (reading) {
        const key = kind === "sensor" ? "sensors" : "media";
        state[key] = state[key]
          .filter((r) => r.input.source !== input.source || r.input.kind !== kind)
          .concat(row);
      }
      if (view.transcript) state.transcripts = state.transcripts.concat(row).slice(-3);
      if (view.follow_up || ["question", "answer", "text"].includes(kind))
        state.conversation = state.conversation.concat(row).slice(-32);
      state.timeline = state.timeline.concat(row).slice(-50);
      return { row, evidence };
    });
    if (room === current) {
      if (cells) grid = { cursor: result.row.cursor, cells };
      notify(result.row);
    }
    return result;
  }

  async function submit(room, packet) {
    if (packet.kind === "audio" || packet.kind === "video") {
      const { input, view, cells } = await media(packet);
      return record(room, input, view, cells);
    }
    const { row, evidence } = await record(room, packet);
    if (packet.kind !== "question") return;
    const q = packet.text.toLowerCase();
    const camera = evidence.find((f) => f.kind === "video");
    const audio = evidence.find((f) => f.kind === "audio");
    const exact = evidence.filter(
      (f) => f.kind === "sensor" && q.includes(f.key.split(".")[0].toLowerCase()),
    );
    const describe = (f) =>
      f.key +
      " · " +
      (f.at ? new Date(f.at).toLocaleTimeString() + " · " : "") +
      [
        f.text,
        f.visible ? "Possible text “" + f.visible + "”" : "",
        f.labels?.length ? "Possible labels · " + f.labels.join(", ") : "",
      ]
        .filter(Boolean)
        .join(" ");
    const summary = evidence
      .filter((f) => f.kind !== "question")
      .map(describe)
      .join("\n");
    let direct = "";
    if (/what did i (just |last )?ask|last question|previous question/.test(q)) {
      direct = evidence.filter((f) => f.kind === "question").at(-1)?.text || "No earlier question saved.";
    } else if (/summari[sz]e|summary|what changed|what do you observe/.test(q)) {
      direct = summary || "No recent observations.";
    } else if (exact.length && /current|what is|how much|reading|where|what's/.test(q)) {
      direct = exact.map((f) => f.key + " " + f.text).join(". ");
    } else if (/\b(text|read|written|label|says)\b/.test(q) && camera?.visible) {
      direct = camera.visible;
    } else if (/what.*(see|visible|camera)|show.*view/.test(q)) {
      direct = camera ? describe(camera) : "No recent camera observation.";
    } else if (/what.*(hear|spoken|said)|last transcript/.test(q)) {
      direct =
        evidence
          .filter((f) => f.key === "microphone" && f.kind === "report" && f.text !== packet.text)
          .map(describe)
          .at(-1) || "No previous speech report.";
    } else if (/how loud|sound level|audio level/.test(q)) {
      direct = audio ? describe(audio) : "No recent sound measurement.";
    }
    let text = direct,
      generated = false;
    if (!text && ready.language && summary) {
      try {
        const notes = evidence
          .map(
            (f) =>
              "#" +
              f.id +
              " " +
              f.kind +
              " " +
              f.key +
              " — " +
              f.text +
              (f.visible ? " Visible text: " + f.visible : "") +
              (f.labels?.length ? " Possible labels: " + f.labels.join(", ") : "") +
              (f.at ? " Recorded at " + f.at : ""),
          )
          .join("\n");
        text = await infer(
          "language",
          "Local observations:\n" + notes.slice(0, 3800) + "\n\n" + packet.text,
          (delta) => {
            const area = el("pending");
            if (!generated) area.textContent = "";
            generated = true;
            area.textContent += delta;
          },
        );
      } catch {
        generated = false;
        el("notice").textContent = "AI unavailable. Showing saved observations.";
      }
    }
    if (!text) text = summary || "No recent observations. Start an input or record a reading.";
    await record(
      room,
      { kind: "answer", source: packet.source, text, question: row.cursor },
      {
        direct: !generated,
        basis: generated ? summary.slice(0, 3800) : "",
        as_of: row.received_at,
        evidence: row.view.evidence,
      },
    );
  }
  // Standalone operation has no trust journal. Import pinned files locally.
  async function installModels() {
    const progress = el("modelProgress");
    if (!navigator.serviceWorker || !window.caches || !window.Worker)
      throw Error("Offline models need HTTPS, service workers and storage.");
    await navigator.serviceWorker.register("../sw.js");
    await navigator.serviceWorker.ready;
    if (!navigator.serviceWorker.controller)
      await new Promise((resolve) =>
        navigator.serviceWorker.addEventListener("controllerchange", resolve, { once: true }),
      );
    async function update() {
      const { groups } = await SiriCapabilities.inventory();
      for (const task of features) {
        const size = groups[task].need;
        ready[task] = !size;
        const button = el("get-" + task);
        button.textContent = (size ? "Import " : "") + labels[task] +
          (size ? " · " + Math.ceil(size / 1e6) + " MB" : " · Ready");
        button.disabled = !size;
        if (size && workers.has(task)) {
          workers.get(task).terminate();
          workers.delete(task);
        }
        if (size && task === "vision" && ocr) {
          ocr.then((worker) => worker.terminate()).catch(() => {});
          ocr = null;
        }
      }
      el("model").textContent = ready.language
        ? "SmolLM2 135M · On device · Direct readings when matched"
        : "Direct evidence · Install AI answers for interpretation";
      liveMedia.configure(ready, true);
    }
    SiriCapabilities.changed(() => update().catch((e) => { progress.textContent = e.message; }));
    async function importPack(task, files) {
      for (const f of features) el("get-" + f).disabled = true;
      progress.textContent = "Checking " + labels[task] + "…";
      try {
        await SiriCapabilities.importFiles(task, files);
        progress.textContent = labels[task] + " installed. Restart the relevant input to enable recognition.";
      } catch (e) {
        progress.textContent = e.message;
      } finally {
        await update();
      }
    }
    for (const task of features) el("get-" + task).onclick = () => {
      const input=document.createElement("input");
      input.type="file";input.multiple=true;
      input.onchange=()=>importPack(task,[...input.files]);
      input.click();
    };
    await update();
  }

  async function start(room, add) {
    if (!namePattern.test(room))
      throw Error("Use letters, digits, dots, hyphens or underscores for the room name.");
    notify = add;
    current = room;
    el("hostName").textContent = "This device";
    el("offlineTools").hidden = false;
    el("retention").textContent =
      "Raw media stays in memory. Hiding this page stops device inputs. Recognized text can be sensitive.";
    el("answerHint").textContent =
      "Questions use this browser’s readings and reports. Verify estimates and AI explanations.";
    el("clearRoom").onclick = async () => {
      if (!db || clearing) return;
      if (el("pending").textContent) {
        el("notice").textContent = "Wait for the answer before clearing.";
        return;
      }
      if (el("message").value || el("value").value || el("eventLabelText").value) {
        el("notice").textContent = "Save your draft before clearing the room.";
        return;
      }
      if (!confirm("Delete saved readings and conversation for this room? This cannot be undone.")) return;
      clearing = true;
      deviceSensors.stopAll();
      liveMedia.stopAll();
      try {
        await transaction(room, () => null);
        grid = null;
        location.reload();
      } catch {
        clearing = false;
        el("notice").textContent = "Could not clear this room.";
      }
    };
    db = await new Promise((resolve, reject) => {
      const request = indexedDB.open("siri-observations-v1", 1);
      request.onupgradeneeded = () => request.result.createObjectStore("rooms");
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(Error("Allow browser storage to save this room."));
    });
    const state = await transaction(room);
    el("status").className = "online";
    el("status").textContent = "On device";
    installModels().catch((e) => {
      el("modelProgress").textContent = e.message;
    });
    return {
      ...state,
      as_of: stamp(),
      streaming: true,
      model: "Direct evidence · No model required",
      recognizers: ready,
    };
  }
  return { start, submit, holdLabel };
})();
