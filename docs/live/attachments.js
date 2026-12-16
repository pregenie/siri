"use strict";
// Only derived observations enter the chat. Never upload media to a remote node.
const ChatMedia = (() => {
  const extensions = ("pdf doc docx xls xlsx pptx htm html jpg jpeg png webp heic heif gif tif tiff " +
    "mp4 mov avi webm mkv wav mp3 m4a aac flac ogg opus").split(" ").map(x => "." + x);
  const formats = new RegExp("\\.(" + extensions.map(x => x.slice(1)).join("|") + ")$", "i");
  let current = null;
  function check() {
    assert(
      desktop || node || hosted?.files(),
      "Open Sifris on this computer with siri workspace or your local node for media and Office files.",
    );
  }
  async function decode(bytes, ext, signal) {
    check();
    if (hosted) return hosted.extract(bytes,ext,signal);
    const response = await fetch("/api/workspace/extract?format=" + encodeURIComponent(ext), {
      method: "POST",
      headers: { "Content-Type": "application/octet-stream", "X-SIRI-Workspace": "1" },
      redirect: "error",
      cache: "no-store",
      credentials: "omit",
      body: bytes,
      signal,
    });
    const data = await response.json();
    assert(response.ok && data.text, data.detail || "File processing failed.");
    return data;
  }
  function cancel() {
    const c = current;
    current = null;
    if (!c) return;
    c.stop?.();
    c.stream?.getTracks().forEach((track) => track.stop());
    c.controller.abort();
  }
  async function start(kind) {
    check();
    assert(!hosted, "Use Monitor for local previews or attach a recording after review.");
    assert(navigator.mediaDevices?.getUserMedia, "No capture device available.");
    const sound = kind === "sound",
      photo = kind === "photo";
    show(
      photo ? "Camera" : sound ? "Microphone" : "Video and sound",
      intro(
        "Allow capture on this device. Review the observations before attaching. Closing discards this capture.",
      ) +
        (sound
          ? ""
          : '<video id="watch" autoplay muted playsinline style="width:100%;max-height:32vh"></video>') +
        '<div role="status" id="streamStatus">Waiting for permission…</div><pre id="samples"></pre>' +
        '<div class="row wrap" id="streamActions"></div>',
      "activity",
      true,
    );
    const c = (current = { controller: new AbortController(), room: R });
    function cancelIfCurrent() {
      if (current === c) cancel();
    }
    const stream = await navigator.mediaDevices
      .getUserMedia({
        video: !sound && { width: { ideal: 640 }, height: { ideal: 360 } },
        audio: !photo,
      })
      .catch((e) => {
        cancelIfCurrent();
        throw e;
      });
    if (current !== c) {
      stream.getTracks().forEach((t) => t.stop());
      return;
    }
    c.stream = stream;
    const video = $("watch"),
      status = $("streamStatus"),
      panel = $("samples"),
      controls = $("streamActions");
    let recording = true,
      work = Promise.resolve(),
      pending = 0,
      rows = [],
      prev,
      timer,
      end,
      audio,
      processor,
      pcm = [],
      count = 0;
    const t0 = performance.now();
    const seconds = () => ((performance.now() - t0) / 1000).toFixed(1);
    function enqueue(label, blob, ext, extra = "") {
      if (pending >= 5) {
        rows.push(label + " · Sample missed while decoder busy.");
        return;
      }
      pending++;
      work = work.then(async () => {
        if (current !== c) return;
        try {
          const raw = await blob;
          assert(raw, "Unable to capture sample.");
          const result = await decode(raw, ext, c.controller.signal);
          rows.push(label + " · " + result.text + extra);
          c.usable = true;
        } catch (e) {
          rows.push(label + " · " + e.message);
        } finally {
          pending--;
        }
        if (current === c) panel.textContent = rows.join("\n");
      });
    }
    function frame() {
      if (!recording || !video?.videoWidth) return;
      const can = document.createElement("canvas");
      can.width = video.videoWidth;
      can.height = video.videoHeight;
      const ctx = can.getContext("2d");
      ctx.drawImage(video, 0, 0);
      const blob = new Promise((resolve) => can.toBlob(resolve, "image/jpeg", 0.88));
      const grid = document.createElement("canvas");
      grid.width = 16;
      grid.height = 12;
      const sample = grid.getContext("2d");
      sample.drawImage(can, 0, 0, 16, 12);
      const pixels = sample.getImageData(0, 0, 16, 12).data;
      const change = prev
        ? pixels.reduce((s, n, i) => s + Math.abs(n - prev[i]), 0) / (16 * 12 * 3 * 255)
        : null;
      prev = pixels;
      enqueue(
        seconds() + " s · Camera",
        blob,
        "jpg",
        change === null ? "" : " Visual change " + (change * 100).toFixed(1) + "%.",
      );
    }
    function flush() {
      if (!count) return;
      const header = new DataView(new ArrayBuffer(44));
      const set = (at, s) => [...s].forEach((ch, i) => header.setUint8(at + i, ch.charCodeAt(0)));
      set(0, "RIFF");
      set(8, "WAVEfmt ");
      set(36, "data");
      for (const [at, n] of [
        [4, 36 + 2 * count],
        [16, 16],
        [24, audio.sampleRate],
        [28, 2 * audio.sampleRate],
        [40, 2 * count],
      ])
        header.setUint32(at, n, true);
      for (const [at, n] of [
        [20, 1],
        [22, 1],
        [32, 2],
        [34, 16],
      ])
        header.setUint16(at, n, true);
      enqueue("Microphone ending at " + seconds() + " s", new Blob([header, ...pcm]), "wav");
      pcm = [];
      count = 0;
    }
    c.stop = () => {
      if (!recording) return;
      recording = false;
      clearInterval(timer);
      clearTimeout(end);
      if (audio) {
        processor?.disconnect();
        audio.close().catch(() => {});
      }
      stream.getTracks().forEach((t) => t.stop());
    };
    c.finish = async () => {
      if (!recording) return;
      if (photo) frame();
      flush();
      c.stop();
      controls.replaceChildren();
      status.textContent = "Finishing local analysis…";
      await work;
      if (current !== c) return;
      status.textContent = c.usable
        ? "Stopped. Review before attaching."
        : "No usable samples. Try a longer capture.";
      if (c.usable) controls.innerHTML = go("media:keep", "Attach observations", "paperclip");
    };
    c.keep = async () => {
      assert(c.room === R && c.usable, "Capture ended.");
      await attach([new File([rows.join("\n")], "Live-" + kind + "-" + Date.now() + ".txt")]);
      if (current === c) dismiss();
    };
    try {
      if (video) {
        video.srcObject = stream;
        await video.play();
      }
      if (current !== c) return;
      if (!photo) {
        audio = new AudioContext();
        await audio.resume();
        if (current !== c) return;
        processor = audio.createScriptProcessor(4096, 1, 1);
        processor.onaudioprocess = (event) => {
          if (!recording) return;
          const part = Int16Array.from(event.inputBuffer.getChannelData(0), (v) =>
            Math.max(-32768, Math.min(32767, v * 32768)),
          );
          pcm.push(part);
          count += part.length;
          if (count >= audio.sampleRate * 4) flush();
        };
        audio.createMediaStreamSource(stream).connect(processor);
        processor.connect(audio.destination);
        if (video) {
          frame();
          timer = setInterval(frame, 2000);
        }
        end = setTimeout(c.finish, 60000);
      } else
        end = setTimeout(() => {
          if (current === c) dismiss();
        }, 60000);
      stream.getTracks().forEach((t) => t.addEventListener("ended", c.finish));
      controls.innerHTML = go("media:finish", photo ? "Take photo" : "Stop and review", "square");
      status.textContent = photo
        ? "Camera on · one minute limit"
        : "Sampling locally · stops after one minute";
    } catch (e) {
      cancelIfCurrent();
      throw e;
    }
  }
  document.addEventListener("visibilitychange", () => {
    if (document.hidden && current) dismiss();
  });
  window.addEventListener("pagehide", cancel);
  return {
    extensions,
    formats,
    decode,
    cancel,
    act: (mode) => (["finish", "keep"].includes(mode) ? current?.[mode]?.() : start(mode)),
  };
})();
