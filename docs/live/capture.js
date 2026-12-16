"use strict";

const liveMedia = (() => {
  const workletURL = new URL("audio-worklet.js", document.currentScript.src);
  const get = (id) => document.getElementById(id);
  const kinds = ["audio", "video"];
  const input = { audio: "mic", video: "camera" };
  const names = { audio: "microphone", video: "camera" };
  const options = { audio: "speech", video: "vision" };
  const devices = new Map();
  const heads = new Map();
  const transcripts = [];
  let send,
    ask,
    busy = false,
    nodeOffset = 0;
  const nodeNow = () => Date.now() + nodeOffset;
  function describe(record) {
    const v = record.view;
    const lines = [v.summary];
    if (v.peak_hz) lines.push("Spectral peak " + v.peak_hz + " Hz.");
    if (v.transcript) lines.push("Possible speech “" + v.transcript + "”");
    if (v.labels?.length) lines.push("Possible scene labels · " + v.labels.join(", "));
    if (v.visible_text) lines.push("Visible text “" + v.visible_text + "”");
    if (["failed", "unavailable"].includes(v.recognition)) lines.push("Recognition " + v.recognition + ".");
    return lines.join(" ");
  }
  function render(kind) {
    const record = heads.get(kind);
    if (!record) return;
    const date = new Date(record.input.at || record.received_at);
    const prefix = nodeNow() - date.getTime() > 12000 ? "Last sample" : record.input.source;
    get(kind + "Result").textContent =
      prefix + " · " + date.toLocaleTimeString() + " · " + describe(record);
    if (prefix !== "Last sample" && record.view.forecast !== undefined) {
      const next = document.createElement("p");
      next.className = "small";
      next.textContent =
        (kind === "audio" ? "Next level estimate " : "Next brightness estimate ") +
        record.view.forecast.toFixed(1) +
        (kind === "audio" ? " dBFS" : "%") +
        " · " +
        record.view.method;
      get(kind + "Result").append(next);
    }
  }
  function showSpeech() {
    const area = get("speechResult");
    area.replaceChildren();
    if (!transcripts.length) return;
    const label = document.createElement("strong");
    label.textContent = "Possible speech";
    area.append(label);
    for (const r of transcripts) {
      const note = document.createElement("p");
      note.textContent = "#" + r.cursor + " · " + r.view.transcript;
      area.append(note);
    }
    const use = document.createElement("button");
    use.className = "tiny";
    use.textContent = "Copy latest into message";
    use.onclick = () => {
      const box = get("message");
      const text = transcripts.at(-1).view.transcript;
      if (box.value.length + text.length + 1 > box.maxLength) {
        get("notice").textContent = "Message full. Shorten your draft before adding the transcript.";
        box.focus();
        return;
      }
      box.value += (box.value ? " " : "") + text;
      box.focus();
    };
    area.append(use);
  }
  function observe(record) {
    heads.set(record.input.kind, record);
    render(record.input.kind);
    if (record.view.transcript) {
      transcripts.push(record);
      if (transcripts.length > 3) transcripts.shift();
      showSpeech();
    }
    const mic = devices.get("audio");
    if (mic?.once && record.input.kind === "audio" && record.input.session === mic.session) {
      stop(mic);
      if (!record.view.transcript) {
        get("notice").textContent = "No speech recognized. Try again or type your question.";
      } else if (busy) {
        get("notice").textContent = "Sifris is answering. Copy the transcript to ask again.";
      } else {
        ask(record.view.transcript);
      }
    }
  }
  function encode(bytes) {
    let text = "";
    for (let i = 0; i < bytes.length; i += 8192)
      text += String.fromCharCode(...bytes.subarray(i, i + 8192));
    return btoa(text);
  }
  function active(device) {
    return devices.get(device.kind) === device;
  }
  function status(device, message) {
    get(device.kind + "Status").textContent = message;
    if (device.once && active(device)) get("voiceHint").textContent = message;
  }
  function voiceBusy(value) {
    busy = value;
    const mic = devices.get("audio");
    const ready = deviceSensors.discovery.canStart("mic");
    get("askVoice").disabled = busy || (!mic && !ready) || !!(mic && !mic.once);
    get("askVoice").textContent = mic?.once ? "Cancel voice question" : "Ask by voice";
    if (!mic?.once)
      get("voiceHint").textContent = mic
        ? "Stop the microphone to ask by voice."
        : ready ? "Ask by voice sends one English question after you pause, up to 6 seconds."
          : "Check microphone access under Audio and video first.";
  }
  function updateControls(kind) {
    const device = devices.get(kind);
    const cap = deviceSensors.discovery.state(input[kind]);
    const ready = cap.state === "ready";
    if (kind === "video") get("facing").disabled = !!device || !ready;
    const button = get(kind + "Toggle");
    button.setAttribute("aria-pressed", String(!!device));
    button.disabled = !device && !cap.action;
    button.textContent = device ? "Stop " + names[kind] : ready ? "Start " + names[kind]
      : (kind === "audio" ? "Microphone" : "Camera") + (cap.action ? " · " + cap.action : "");
    if (!device && !ready) get(kind + "Status").textContent = cap.detail;
    if (!device && ready && !button.dataset.ready) get(kind + "Status").textContent = "Ready";
    button.dataset.ready = ready ? "yes" : "";
    get(options[kind]).disabled = !!device || !ready || !get(options[kind]).dataset.available;
    get("captureState").textContent = devices.size ? devices.size + " active" : "Devices off";
    voiceBusy(busy);
  }
  function stop(device, reason = "Stopped") {
    if (!active(device)) return;
    devices.delete(device.kind);
    device.releasePack?.();
    clearTimeout(device.timer);
    device.stream?.getTracks().forEach((track) => track.stop());
    if (device.kind === "audio") {
      if (device.worklet) device.worklet.port.onmessage = null;
      device.source?.disconnect();
      device.worklet?.disconnect();
      device.context?.close().catch(() => {});
      get("soundMeter").hidden = true;
    } else {
      get("preview").srcObject = null;
      get("preview").hidden = true;
    }
    device.waiting = null;
    status(device, reason);
    updateControls(device.kind);
  }
  function fail(device, error) {
    if (!active(device)) return;
    if (!device.stream || error.name === "NotAllowedError")
      deviceSensors.discovery.fail(input[device.kind], error);
    stop(device);
    get(device.kind + "Error").textContent =
      error.name === "NotAllowedError"
        ? "Access denied. Check your browser's device permissions."
        : error.name === "NotFoundError"
          ? "No device found."
          : error.message || "Capture failed.";
  }
  // One in flight, one waiting. Never queue unbounded recording data on a slow machine.
  async function submit(device, fields) {
    if (!active(device)) return;
    const packet = {
      kind: device.kind,
      source: names[device.kind],
      session: device.session,
      sequence: device.sequence++,
      at: new Date(nodeNow()).toISOString(),
      ...fields,
    };
    if (device.sending) {
      if (device.waiting) device.dropped++;
      device.waiting = packet;
      return;
    }
    device.sending = true;
    try {
      let next = packet;
      while (next && active(device)) {
        await send("/media", next);
        if (!active(device)) return;
        device.sent++;
        if (!device.once)
          status(
            device,
            "Live · " +
              device.sent +
              (device.sent === 1 ? " sample" : " samples") +
              (device.dropped ? " · " + device.dropped + " skipped" : ""),
          );
        next = device.waiting;
        device.waiting = null;
      }
    } catch (error) {
      fail(device, error);
    } finally {
      device.sending = false;
    }
  }
  async function microphone(device) {
    const context = device.context;
    if (!context.audioWorklet) throw Error("This browser needs Web Audio worklet support.");
    await context.audioWorklet.addModule(workletURL.href);
    if (!active(device)) return;
    const source = context.createMediaStreamSource(device.stream);
    const worklet = new AudioWorkletNode(context, "live-pcm", {
      channelCount: 1,
      channelCountMode: "explicit",
    });
    device.source = source;
    device.worklet = worklet;
    const meter = get("soundMeter");
    meter.hidden = false;
    const pcm = new DataView(new ArrayBuffer(16000 * 6 * 2));
    let used = 0,
      quiet = 0,
      heard = false;
    function flush() {
      if (used < 2000) return;
      submit(device, {
        sample_rate: 16000,
        pcm16: encode(new Uint8Array(pcm.buffer, 0, used * 2)),
        transcribe: device.recognize,
      });
      used = 0;
      quiet = 0;
      heard = false;
    }
    if (!device.once) device.flush = flush;
    if (device.once) {
      status(device, "Listening for one question…");
      device.timer = setTimeout(() => fail(device, Error("Voice question timed out.")), 25000);
    }
    worklet.port.onmessage = ({ data }) => {
      if (!active(device)) return;
      let power = 0;
      for (const v of data) {
        power += v * v;
        pcm.setInt16(used * 2, Math.round(Math.max(-1, Math.min(v, 1)) * 32767), true);
        used++;
      }
      const db = 10 * Math.log10(Math.max(power / data.length, 1e-10));
      meter.value = Math.max(0, 100 + db);
      if (db > -42) {
        heard = true;
        quiet = 0;
      } else quiet++;
      const end = device.once
        ? (heard && quiet >= 6) || used >= 96000
        : device.recognize && heard
          ? quiet >= 5 || used >= 64000
          : used >= 16000;
      if (end) {
        if (device.once) {
          worklet.port.onmessage = null;
          device.stream.getTracks().forEach((track) => track.stop());
          status(device, "Microphone off · Transcribing…");
        }
        flush();
      }
    };
    source.connect(worklet).connect(context.destination);
    await context.resume();
  }
  async function camera(device) {
    const video = get("preview");
    video.srcObject = device.stream;
    video.hidden = false;
    await video.play();
    if (!active(device)) return;
    const canvas = document.createElement("canvas");
    const scale = Math.min(480 / video.videoWidth, 360 / video.videoHeight, 1);
    const width = (canvas.width = Math.floor(video.videoWidth * scale));
    const height = (canvas.height = Math.floor(video.videoHeight * scale));
    const ctx = canvas.getContext("2d", { willReadFrequently: true });
    function tick() {
      if (!active(device)) return;
      try {
        if (video.readyState >= 2 && !device.sending) {
          ctx.drawImage(video, 0, 0, width, height);
          const rgba = ctx.getImageData(0, 0, width, height).data;
          const rgb = new Uint8Array(width * height * 3);
          for (let i = 0, j = 0; i < rgba.length; i += 4) {
            rgb[j++] = rgba[i];
            rgb[j++] = rgba[i + 1];
            rgb[j++] = rgba[i + 2];
          }
          submit(device, { width, height, rgb24: encode(rgb), recognize: device.recognize });
        }
        device.timer = setTimeout(tick, device.recognize ? 1500 : 500);
      } catch (error) {
        fail(device, error);
      }
    }
    tick();
  }
  async function toggle(kind, once = false) {
    if (devices.has(kind)) {
      const running = devices.get(kind);
      if (!running.sending) running.flush?.();
      stop(running);
      return;
    }
    if (document.hidden) return;
    if (!deviceSensors.discovery.canStart(input[kind])) {
      if (!once) {
        get(kind + "Error").textContent = "";
        deviceSensors.discovery.check(input[kind]);
      }
      return;
    }
    const device = {
      kind,
      once,
      session: crypto.randomUUID(),
      sequence: 0,
      sent: 0,
      dropped: 0,
      recognize: once || get(options[kind]).checked,
    };
    devices.set(kind, device);
    get(kind + "Error").textContent = "";
    updateControls(kind);
    status(device, "Waiting for device access…");
    try {
      if (device.recognize && typeof deviceRoom !== "undefined") {
        // Protect the pack between recognition windows as well as during inference.
        SiriCapabilities.use(options[kind], () => new Promise((resolve) => {
          if (!active(device)) return resolve();
          device.releasePack = resolve;
        })).catch((error) => fail(device, error));
      }
      if (!navigator.mediaDevices?.getUserMedia)
        throw Error("Open this page on localhost in a browser that supports device capture.");
      if (kind === "audio") {
        device.context = new AudioContext();
        // Resume within the user gesture, before a mobile permission dialog can consume it.
        device.context.resume().catch((error) => fail(device, error));
      }
      const stream = await navigator.mediaDevices.getUserMedia(
        kind === "audio"
          ? {
              audio: {
                channelCount: 1,
                autoGainControl: false,
                noiseSuppression: false,
                echoCancellation: false,
              },
              video: false,
            }
          : {
              audio: false,
              video: {
                facingMode: { ideal: get("facing").value },
                width: { ideal: 640 },
                height: { ideal: 480 },
              },
            },
      );
      if (!active(device)) {
        stream.getTracks().forEach((t) => t.stop());
        return;
      }
      device.stream = stream;
      for (const track of stream.getTracks()) {
        const lost = (error) => {
          if (active(device)) stop(device, deviceSensors.discovery.fail(input[kind], error));
        };
        track.onended = () => lost(Error("Disconnected"));
        track.onmute = () => lost(new DOMException("Muted", "NotReadableError"));
      }
      status(device, "Live · Analyzing…");
      if (kind === "audio") await microphone(device);
      else await camera(device);
    } catch (error) {
      fail(device, error);
    }
  }
  function stopAll() {
    for (const device of devices.values()) stop(device, "Stopped when page hidden");
  }
  window.addEventListener("pagehide", stopAll);
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) stopAll();
  });
  function configure(recognizers, streaming) {
    get("askVoice").hidden = get("voiceHint").hidden = !(streaming && recognizers.speech);
    get("askVoice").onclick = () => toggle("audio", true);
    for (const kind of kinds) {
      const option = get(options[kind]);
      if (recognizers[options[kind]]) {
        option.dataset.available = "yes";
        if (!devices.has(kind)) get(kind + "Status").textContent = "Ready";
      } else {
        delete option.dataset.available;
        option.checked = false;
        get(kind + "Status").textContent =
          kind === "audio"
            ? "Sound levels only · Whisper unavailable"
            : "Image changes only · Vision unavailable";
      }
      const button = get(kind + "Toggle");
      button.disabled = false;
      button.onclick = () => toggle(kind);
      updateControls(kind);
    }
  }
  function init(state, post, askQuestion) {
    nodeOffset = Math.min(0, Date.parse(state.as_of) - Date.now());
    send = post;
    ask = askQuestion;
    configure(state.recognizers, state.streaming);
    for (const r of state.media) observe(r);
    transcripts.splice(0, transcripts.length, ...state.transcripts);
    showSpeech();
    setInterval(() => kinds.forEach(render), 2000);
  }
  return {
    init,
    configure,
    refresh: () => kinds.forEach(updateControls),
    lost(name, reason) {
      const device = devices.get(kinds.find((kind) => input[kind] === name));
      if (device) stop(device, reason);
    },
    stopAll,
    describe,
    observe,
    voiceBusy,
    newer: (cursor) => [...heads.values()].some((r) => r.cursor > cursor),
  };
})();
