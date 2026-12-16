"use strict";
// Capabilities vary even between browsers on the same phone. Probe names without
// opening devices. Every started adapter owns its listeners and permission lifetime.
const deviceSensors = (() => {
  const byId = (id) => document.getElementById(id);
  const sources = [],
    active = new Map();
  const register = (name, title, api, start) => sources.push({ name, title, supported: !!api, start });
  async function request(type) {
    if (type?.requestPermission && (await type.requestPermission()) !== "granted")
      throw Error("Permission denied");
  }
  const axes = (v, unit, keys = ["x", "y", "z"]) => keys.map((k) => [k, v?.[k], unit]);
  const generic = (type, extract) => (c) => {
    const sensor = new window[type]({ frequency: 4 });
    c.on(sensor, "reading", () => c.emit(extract(sensor)));
    c.on(sensor, "error", (e) => c.fail(e.error));
    c.cleanup(() => sensor.stop());
    sensor.start();
  };
  const motion = (name, label, ctor, key, unit) => {
    const legacy = async (c) => {
      await request(window.DeviceMotionEvent);
      c.on(window, "devicemotion", (e) => {
        if (key === "gravity") {
          c.emit(
            ["x", "y", "z"].map((k) => {
              const a = e.accelerationIncludingGravity?.[k],
                b = e.acceleration?.[k];
              return [k, Number.isFinite(a) && Number.isFinite(b) ? a - b : null, unit];
            }),
          );
        } else c.emit(axes(e[key], unit, key === "rotationRate" ? ["alpha", "beta", "gamma"] : undefined));
      });
    };
    register(
      name,
      label,
      window[ctor] || window.DeviceMotionEvent,
      window[ctor] ? generic(ctor, (s) => axes(s, key === "rotationRate" ? "rad/s" : unit)) : legacy,
    );
  };
  motion(
    "acceleration",
    "Accelerometer with gravity",
    "Accelerometer",
    "accelerationIncludingGravity",
    "m/s2",
  );
  motion("linear", "Linear acceleration", "LinearAccelerationSensor", "acceleration", "m/s2");
  motion("gravity", "Gravity", "GravitySensor", "gravity", "m/s2");
  motion("rotation", "Gyroscope", "Gyroscope", "rotationRate", "deg/s");
  register("orientation", "Orientation and compass", window.DeviceOrientationEvent, async (c) => {
    await request(window.DeviceOrientationEvent);
    c.on(window, "deviceorientation", (e) =>
      c.emit([...axes(e, "deg", ["alpha", "beta", "gamma"]), ["compass", e.webkitCompassHeading, "deg"]]),
    );
  });
  for (const [type, label] of [
    ["Absolute", "Absolute orientation"],
    ["Relative", "Relative orientation"],
  ]) {
    const ctor = type + "OrientationSensor";
    register(
      type.toLowerCase(),
      label,
      window[ctor],
      generic(ctor, (s) => ["x", "y", "z", "w"].map((axis, i) => [axis, s.quaternion?.[i], "1"])),
    );
  }
  for (const [name, label, ctor, extract] of [
    ["magnetic", "Magnetic field", "Magnetometer", (s) => axes(s, "uT")],
    ["magneticRaw", "Uncalibrated magnetic field", "UncalibratedMagnetometer", (s) => axes(s, "uT")],
    ["light", "Ambient light", "AmbientLightSensor", (s) => [["", s.illuminance, "lux"]]],
    ["proximity", "Proximity", "ProximitySensor", (s) => [["", s.distance, "cm"]]],
    ["barometer", "Air pressure", "PressureSensor", (s) => [["", s.pressure, "hPa"]]],
  ])
    register(name, label, window[ctor], generic(ctor, extract));

  register("location", "Precise location and speed", navigator.geolocation, (c) => {
    const id = navigator.geolocation.watchPosition(
      ({ coords: v, timestamp }) => {
        if (Date.now() - timestamp > 15000) return;
        c.emit([
          ["latitude", v.latitude, "deg"],
          ["longitude", v.longitude, "deg"],
          ["accuracy", v.accuracy, "m"],
          ["altitude", v.altitude, "m"],
          ["altitudeAccuracy", v.altitudeAccuracy, "m"],
          ["heading", v.heading, "deg"],
          ["speed", v.speed, "m/s"],
        ]);
      },
      (e) => c.fail(e),
      { enableHighAccuracy: true, timeout: 15000, maximumAge: 0 },
    );
    c.cleanup(() => navigator.geolocation.clearWatch(id));
  });
  register("battery", "Battery level and charging", navigator.getBattery, async (c) => {
    const battery = await navigator.getBattery();
    const read = () =>
      c.emit([
        ["level", Math.round(battery.level * 100), "%"],
        ["charging", Number(battery.charging), "1"],
      ]);
    c.on(battery, "levelchange", read);
    c.on(battery, "chargingchange", read);
    c.interval(read, 30000);
    read();
  });
  register("display", "Screen rotation", screen.orientation, (c) => {
    const read = () => c.emit([["angle", screen.orientation.angle, "deg"]]);
    c.on(screen.orientation, "change", read);
    c.interval(read, 30000);
    read();
  });
  register("pen", "Pen pressure and tilt", window.PointerEvent, (c) => {
    c.on(document, "pointermove", (e) => {
      if (e.pointerType === "pen" && e.buttons)
        c.emit([
          ["pressure", e.pressure, "1"],
          ["tiltX", e.tiltX, "deg"],
          ["tiltY", e.tiltY, "deg"],
        ]);
    });
    c.status("Write with a pen on this page.");
  });
  register("heart", "Bluetooth heart rate", navigator.bluetooth?.requestDevice, async (c) => {
    const device = await navigator.bluetooth.requestDevice({ filters: [{ services: ["heart_rate"] }] });
    if (!c.running()) return;
    c.on(device, "gattserverdisconnected", () => c.fail(Error("Disconnected")));
    const server = await device.gatt.connect();
    c.cleanup(() => server.disconnect());
    if (!c.running()) return;
    const service = await server.getPrimaryService("heart_rate");
    const rate = await service.getCharacteristic("heart_rate_measurement");
    if (!c.running()) return;
    c.on(rate, "characteristicvaluechanged", (e) => {
      const v = e.target.value;
      if (v.byteLength < 2 || (v.getUint8(0) & 1 && v.byteLength < 3)) return;
      c.emit([["rate", v.getUint8(0) & 1 ? v.getUint16(1, true) : v.getUint8(1), "bpm"]]);
    });
    await rate.startNotifications();
  });
  register(
    "environment",
    "Bluetooth environmental sensor",
    navigator.bluetooth?.requestDevice,
    async (c) => {
      const device = await navigator.bluetooth.requestDevice({ filters: [{ services: [0x181a] }] });
      if (!c.running()) return;
      c.on(device, "gattserverdisconnected", () => c.fail(Error("Disconnected")));
      const server = await device.gatt.connect();
      c.cleanup(() => server.disconnect());
      if (!c.running()) return;
      const service = await server.getPrimaryService(0x181a);
      const formats = new Map([
        [0x2a6e, ["temperature", "C", (v) => v.getInt16(0, true) / 100]],
        [0x2a6f, ["humidity", "%", (v) => v.getUint16(0, true) / 100]],
        [0x2a6d, ["pressure", "Pa", (v) => v.getUint32(0, true) / 10]],
      ]);
      const fields = (await service.getCharacteristics()).filter(
        (ch) => ch.properties.read && formats.has(parseInt(ch.uuid.slice(0, 8), 16)),
      );
      if (!fields.length) throw Error("No readable temperature, humidity or pressure channel.");
      let pending = false;
      const read = async () => {
        if (pending || !c.running()) return;
        pending = true;
        try {
          for (const field of fields) {
            if (!c.running()) return;
            const [key, unit, decode] = formats.get(parseInt(field.uuid.slice(0, 8), 16));
            c.emit([[key, decode(await field.readValue()), unit]]);
          }
        } catch (error) {
          c.fail(error);
        } finally {
          pending = false;
        }
      };
      c.interval(read, 2000);
      await read();
    },
  );

  // The stream is input-only. A device/bridge supplies one JSON measurement per line.
  register("serial", "USB / serial · JSON lines at 115200", navigator.serial?.requestPort, async (c) => {
    const port = await navigator.serial.requestPort();
    if (!c.running()) return;
    await port.open({ baudRate: 115200 });
    if (!c.running()) {
      await port.close();
      return;
    }
    const reader = port.readable.getReader(),
      decoder = new TextDecoder();
    c.cleanup(() => reader.cancel().catch(() => {}));
    let buffer = "";
    try {
      while (c.running()) {
        const { done, value } = await reader.read();
        if (done) throw Error("Disconnected");
        buffer += decoder.decode(value, { stream: true });
        const lines = buffer.split("\n");
        buffer = lines.pop();
        if (buffer.length > 1024) throw Error("Expected newline-delimited readings.");
        for (const line of lines) {
          if (!line.trim()) continue;
          const x = JSON.parse(line);
          if (
            !/^[A-Za-z0-9][\w.-]{0,48}$/.test(x.source) ||
            typeof x.unit !== "string" ||
            !Number.isFinite(x.value)
          )
            throw Error("Expected source, value and unit.");
          c.emit([[x.source, x.value, x.unit]]);
        }
      }
    } finally {
      reader.releaseLock();
      await port.close();
    }
  });

  const media = [];
  for (const audio of [true, false]) {
    media.push({
      name: audio ? "mic" : "camera",
      title: audio ? "Microphone · sound level" : "Camera · mean brightness",
      supported:
        !!navigator.mediaDevices?.getUserMedia &&
        (!audio || (!!window.AudioContext && (!byId("audioToggle") || !!window.AudioWorkletNode))),
      start: async (c) => {
        // Resume audio inside the user gesture, including on mobile Safari.
        const ac = audio ? new AudioContext() : null;
        if (ac) {
          c.cleanup(() => ac.close().catch(() => {}));
          ac.resume().catch(c.fail);
        }
        const stream = await navigator.mediaDevices.getUserMedia({ audio, video: !audio });
        c.cleanup(() => stream.getTracks().forEach((t) => t.stop()));
        if (!c.running()) return;
        for (const t of stream.getTracks()) {
          c.on(t, "ended", () => c.fail(Error("Disconnected")));
          c.on(t, "mute", () => c.fail(new DOMException("Muted", "NotReadableError")));
        }
        if (ac) {
          const analyzer = ac.createAnalyser();
          ac.createMediaStreamSource(stream).connect(analyzer);
          const buf = new Float32Array(analyzer.fftSize);
          c.interval(() => {
            if (ac.state !== "running" || !stream.active) return;
            analyzer.getFloatTimeDomainData(buf);
            c.emit([["RMS", Math.sqrt(buf.reduce((a, x) => a + x * x, 0) / buf.length), "FS"]]);
          }, 250);
        } else {
          const video = document.createElement("video");
          video.muted = true;
          video.playsInline = true;
          video.srcObject = stream;
          c.cleanup(() => {
            video.pause();
            video.srcObject = null;
          });
          await video.play();
          const canvas = document.createElement("canvas");
          canvas.width = 32;
          canvas.height = 24;
          const ctx = canvas.getContext("2d", { willReadFrequently: true });
          c.interval(() => {
            if (video.readyState < 2) return;
            ctx.drawImage(video, 0, 0, 32, 24);
            const a = ctx.getImageData(0, 0, 32, 24).data;
            let sum = 0;
            for (let j = 0; j < a.length; j += 4) sum += a[j] + a[j + 1] + a[j + 2];
            c.emit([["brightness", sum / 2304, "RGB"]]);
          }, 500);
        }
      },
    });
  }

  const discovery = createSensorDiscovery([...sources, ...media]);
  function stopAll() {
    discovery.cancelAll();
    for (const c of [...active.values()]) c.stop();
  }
  function init(submit) {
    const rows = new Map();
    function render() {
      let count = 0;
      for (const [source, { row, button, note }] of rows) {
        const cap = discovery.state(source.name);
        if (active.has(source)) continue;
        const target = byId(cap.other ? "missing" : "instruments");
        if (row.parentElement !== target) {
          const focused = button === document.activeElement;
          target.append(row);
          if (focused) button.focus();
        }
        button.hidden = !cap.action;
        button.disabled = !cap.action;
        button.textContent = cap.action;
        button.setAttribute("aria-label", cap.action + " " + source.title);
        button.setAttribute("aria-pressed", "false");
        note.textContent = cap.group + " · " + cap.detail;
        if (cap.state === "ready") count++;
      }
      byId("discover").textContent = "Device sensors and instruments · " + count + " ready";
      byId("missingGroup").hidden = !byId("missing").childElementCount;
      liveMedia.refresh();
    }
    for (const source of sources) {
      const row = document.createElement("div"),
        info = document.createElement("div");
      const note = document.createElement("small"),
        button = document.createElement("button");
      row.className = "instrument";
      button.className = "tiny";
      info.append(source.title, note);
      row.append(info, button);
      rows.set(source, { row, button, note });
      row.dataset.source = source.name;
      note.setAttribute("role", "status");
      button.onclick = async () => {
        if (active.has(source)) {
          active.get(source).stop();
          return;
        }
        if (!discovery.canStart(source.name)) return discovery.check(source.name);
        if (document.hidden) return;
        const cleanups = [],
          session = crypto.randomUUID(),
          seq = new Map(),
          sent = new Map(),
          pending = new Set();
        const running = () => active.get(source) === context;
        const status = (msg) => {
          if (running()) note.textContent = msg;
        };
        const stop = (message = "Off") => {
          if (!running()) return;
          active.delete(source);
          for (const fn of cleanups) {
            try {
              fn();
            } catch {}
          }
          render();
          if (message !== "Off") note.textContent = message;
        };
        const cleanup = (fn) => (running() ? cleanups.push(fn) : fn());
        const fail = (error) => {
          if (running()) stop(discovery.fail(source.name, error));
        };
        const context = {
          running,
          stop,
          status,
          fail,
          cleanup,
          on(target, name, fn) {
            if (!running()) return;
            target.addEventListener(name, fn);
            cleanup(() => target.removeEventListener(name, fn));
          },
          interval(fn, ms) {
            const timer = setInterval(fn, ms);
            cleanup(() => clearInterval(timer));
          },
          emit(values) {
            for (const [key, value, unit] of values) {
              if (!running() || !Number.isFinite(value)) continue;
              const name = source.name + (key ? "." + key : "");
              const now = performance.now();
              if (now - (sent.get(name) ?? -Infinity) < 1000 || pending.has(name)) continue;
              if (seq.size >= 64 && !seq.has(name)) {
                fail(Error("Too many input channels."));
                return;
              }
              sent.set(name, now);
              const sequence = seq.get(name) || 0;
              seq.set(name, sequence + 1);
              pending.add(name);
              submit({ kind: "sensor", source: name, session, sequence, value, unit })
                .then(() => status("Live · " + new Date().toLocaleTimeString()))
                .catch((error) => stop(error.message || "Unable to save this reading."))
                .finally(() => pending.delete(name));
            }
          },
        };
        active.set(source, context);
        render();
        button.textContent = "Stop";
        button.setAttribute("aria-label", "Stop " + source.title);
        button.setAttribute("aria-pressed", "true");
        status("Waiting for readings…");
        const timer = setTimeout(() => {
          if (!seq.size) fail(Error("No readings"));
        }, 16000);
        cleanup(() => clearTimeout(timer));
        try {
          await source.start(context);
        } catch (error) {
          fail(error);
        }
      };
    }
    discovery.watch(render, (name, reason) => {
      const source = sources.find((s) => s.name === name);
      active.get(source)?.stop(reason);
      liveMedia.lost(name, reason);
    });
    byId("refreshDevices").onclick = () => discovery.refresh(true);
    byId("sources").ontoggle = () => {
      if (byId("sources").open) discovery.refresh();
      else discovery.cancelAll();
    };
    render();
    discovery.refresh();
    byId("stopInputs").onclick = () => {
      stopAll();
      liveMedia.stopAll();
    };
    window.addEventListener("pagehide", stopAll);
    document.addEventListener("visibilitychange", () => {
      if (document.hidden) stopAll();
    });
  }
  return { sources, media, discovery, init, stopAll, active: () => active.size };
})();
