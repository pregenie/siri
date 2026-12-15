"use strict";

// Use Live's 16 kHz capture worklet and Whisper worker without opening a journal or
// emitting an observation. Each invocation belongs to exactly one mounted composer.
const workspaceVoice = (() => {
  let job;
  const button = (id) =>
    '<button type="button" class="ico voiceButton" data-do="dictate:' + id + '" hidden></button>';
  const status = (id) => '<div class="voiceStatus" role="status" id="voice-' + id + '" hidden></div>';
  function report(input, text, install = false) {
    if (!input.isConnected) return;
    const area = $("voice-" + input.id);
    area.hidden = !text;
    area.textContent = text;
    if (install)
      area.insertAdjacentHTML(
        "beforeend",
        btn("importCapability:speech", "Import speech files", "download", "action quiet"),
      );
  }
  function paint() {
    const m = discovery.state("mic");
    const present = m.listedByBrowser || m.detectedByOS || m.state === "ready";
    const unavailable = ["missing", "unsupported", "disconnected"].includes(m.state);
    if (job && (unavailable || ["blocked", "denied"].includes(m.state))) cancel(m.detail);
    for (const b of document.querySelectorAll(".voiceButton")) {
      const busy = job && b.dataset.do === "dictate:" + job.input.id;
      b.hidden = !present || unavailable || !window.AudioWorkletNode;
      const label = busy
        ? job.transcribing
          ? "Transcribing on this device"
          : job.finish
            ? "Stop and transcribe"
            : "Cancel dictation"
        : "Dictate on this device";
      b.title = label;
      b.disabled = !!(busy && job.transcribing);
      b.setAttribute("aria-label", label);
      b.setAttribute("aria-pressed", String(!!busy));
      b.innerHTML = i(busy ? "square" : "mic", 19);
    }
  }
  function release(j) {
    clearTimeout(j.timer);
    if (j.worklet) {
      j.worklet.port.onmessage = null;
      j.worklet.port.close();
      j.worklet.disconnect();
    }
    j.source?.disconnect();
    j.stream?.getTracks().forEach((t) => t.stop());
    j.context?.close().catch(() => {});
    j.source = j.stream = j.worklet = j.context = j.finish = null;
  }
  function cancel(message = "") {
    const j = job;
    if (!j) return;
    job = null;
    release(j);
    j.abort.abort();
    report(j.input, message);
    paint();
  }
  const valid = (j) => job === j && j.input.isConnected && !document.hidden && j.profile === profile;
  async function recognize(j, pcm) {
    const result = await SiriCapabilities.use(
      "speech",
      () =>
        new Promise((resolve, reject) => {
          if (!valid(j)) return reject(Error("Stopped"));
          const worker = new Worker("./live/models.js", { type: "module" });
          const stop = () => {
            worker.terminate();
            clearTimeout(j.timer);
          };
          const fail = () => {
            stop();
            reject(
              Error("Local transcription unavailable. Check the speech files or type your message."),
            );
          };
          j.abort.signal.addEventListener("abort", fail, { once: true });
          j.timer = setTimeout(fail, 90000);
          worker.onerror = fail;
          worker.onmessage = ({ data }) => {
            if (data.id !== j.id) return;
            if (data.error || typeof data.result !== "string") return fail();
            stop();
            resolve(data.result.trim());
          };
          worker.postMessage({ task: "speech", id: j.id, data: pcm }, [pcm.buffer]);
        }),
    );
    if (!valid(j)) return;
    if (!result) return cancel("No speech recognized. Try again.");
    const input = j.input;
    // Never replace selected or newly typed text. Respect the current caret.
    const pos = input.selectionEnd ?? input.value.length;
    const left = input.value.slice(0, pos),
      right = input.value.slice(pos);
    const extra = (/\S$/.test(left) ? " " : "") + result + (/^\S/.test(right) ? " " : "");
    if (input.maxLength >= 0 && input.value.length + extra.length > input.maxLength)
      return cancel("Message full. Shorten the draft and try again.");
    input.setRangeText(extra, pos, pos, "end");
    input.dispatchEvent(new Event("input", { bubbles: true }));
    input.focus();
    cancel("Microphone off · Review the draft before sending.");
  }
  async function start(j) {
    const info = discovery.state("mic");
    if (["blocked", "denied", "busy"].includes(info.state)) return cancel(info.detail);
    if (active.has("mic")) return cancel("Stop the microphone in Sensors before dictating.");
    j.context = new AudioContext();
    j.context.resume().catch(() => {
      if (valid(j)) cancel("Microphone audio unavailable.");
    });
    const inventory = await SiriCapabilities.inventory();
    if (!valid(j)) return;
    if (inventory.groups.speech.need || !navigator.serviceWorker?.controller) {
      cancel();
      return report(
        j.input,
        inventory.groups.speech.need
          ? "Dictation uses Whisper Tiny English on this device. Import the verified files first."
          : "Reopen this page to finish activating offline speech.",
        !!inventory.groups.speech.need,
      );
    }
    report(j.input, "Allow microphone access to dictate in English.");
    await j.context.audioWorklet.addModule("./live/audio-worklet.js");
    if (!valid(j)) return;
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true, video: false });
    if (!valid(j)) {
      stream.getTracks().forEach((t) => t.stop());
      return;
    }
    j.stream = stream;
    for (const track of stream.getAudioTracks()) {
      for (const type of ["ended", "mute"])
        track.addEventListener(type, () => {
          if (valid(j) && j.stream) cancel("Microphone disconnected or muted. Draft unchanged.");
        });
    }
    const samples = new Float32Array(16000 * 20);
    let used = 0,
      heard = false,
      quiet = 0;
    j.source = j.context.createMediaStreamSource(stream);
    j.worklet = new AudioWorkletNode(j.context, "live-pcm", {
      channelCount: 1,
      channelCountMode: "explicit",
    });
    j.finish = () => {
      if (!valid(j) || !j.finish) return;
      release(j);
      if (!heard || used < 3200) return cancel("No speech heard. Try again.");
      // A tap to stop recording can land just as the silence timer finishes it.
      // Keep cancellation separate so that tap cannot discard the transcript.
      j.transcribing = true;
      paint();
      report(j.input, "Microphone off · Transcribing on this device…");
      $("voice-" + j.input.id).insertAdjacentHTML(
        "beforeend", btn("stop-dictation", "Cancel", "", "action quiet"),
      );
      recognize(j, samples.slice(0, used)).catch((e) => {
        if (valid(j)) cancel(e.message);
      });
    };
    j.worklet.port.onmessage = ({ data }) => {
      if (!valid(j) || !j.finish) return;
      samples.set(data.subarray(0, samples.length - used), used);
      used = Math.min(samples.length, used + data.length);
      const power = data.reduce((n, v) => n + v * v, 0) / data.length;
      if (power > 10 ** -4.2) {
        heard = true;
        quiet = 0;
      } else quiet++;
      if (used >= samples.length || (heard && quiet >= 10)) j.finish();
    };
    j.source.connect(j.worklet).connect(j.context.destination);
    clearTimeout(j.timer);
    j.timer = setTimeout(j.finish, 21000);
    report(j.input, "Listening · Pause or press stop to transcribe. Up to 20 seconds.");
    paint();
  }
  function toggle(id) {
    const input = $(id);
    if (job?.transcribing) return;
    if (job?.input === input) return job.finish ? job.finish() : cancel("Stopped. Draft unchanged.");
    cancel();
    if (!input || document.hidden) return;
    const j = (job = { input, profile, id: random(12), abort: new AbortController() });
    j.timer = setTimeout(() => {
      if (job === j) cancel("Microphone timed out. Draft unchanged.");
    }, 30000);
    report(input, "Checking local speech files…");
    paint();
    return start(j).catch((e) => {
      if (!valid(j)) return;
      if (["NotAllowedError", "NotFoundError", "NotReadableError", "SecurityError"].includes(e.name)) {
        cancel(discovery.fail("mic", e));
      } else cancel(e.message || "Cannot start local dictation.");
    });
  }
  function stopFor(id) {
    if (job?.input.id === id) cancel();
  }
  function busy(id) {
    return job?.input.id === id;
  }
  return { button, status, paint, toggle, cancel, stopFor, busy };
})();
