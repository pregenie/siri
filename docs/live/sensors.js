"use strict";
// Capabilities vary even between browsers on the same phone. Probe names without
// opening devices. Every started adapter owns its listeners and permission lifetime.
const deviceSensors = (() => {
  const byId = (id) => document.getElementById(id);
  const sources = [],
    active = new Map();
  const register = (name, title, available, start) => sources.push({ name, title, available, start });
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

  function stopAll() {
    for (const c of [...active.values()]) c.stop();
  }
  function init(submit) {
    const missing = [];
    let count = 0;
    for (const source of sources) {
      if (!source.available) {
        missing.push(source.title);
        continue;
      }
      count++;
      const row = document.createElement("div"),
        info = document.createElement("div");
      const note = document.createElement("small"),
        button = document.createElement("button");
      row.className = "instrument";
      button.className = "tiny";
      info.append(source.title, note);
      row.append(info, button);
      byId("instruments").append(row);
      const reset = (msg) => {
        button.textContent = "Start";
        button.setAttribute("aria-label", "Start " + source.title);
        button.setAttribute("aria-pressed", "false");
        note.textContent = msg;
      };
      reset("Off");
      button.onclick = async () => {
        if (active.has(source)) {
          active.get(source).stop();
          return;
        }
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
          reset(message);
        };
        const cleanup = (fn) => (running() ? cleanups.push(fn) : fn());
        const fail = (error) => stop(error?.message || "Unavailable or blocked. Check permissions.");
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
                .catch(fail)
                .finally(() => pending.delete(name));
            }
          },
        };
        active.set(source, context);
        button.textContent = "Stop";
        button.setAttribute("aria-label", "Stop " + source.title);
        button.setAttribute("aria-pressed", "true");
        status("Waiting for readings…");
        const timer = setTimeout(() => {
          if (!seq.size) status("No readings yet. Check device support and permissions.");
        }, 6000);
        cleanup(() => clearTimeout(timer));
        try {
          await source.start(context);
        } catch (error) {
          fail(error);
        }
      };
    }
    byId("discover").textContent = "Device sensors and instruments · " + count + " options";
    byId("missing").textContent = missing.join(", ");
    byId("missingGroup").hidden = !missing.length;
    byId("stopInputs").onclick = () => {
      stopAll();
      liveMedia.stopAll();
    };
    window.addEventListener("pagehide", stopAll);
    document.addEventListener("visibilitychange", () => {
      if (document.hidden) stopAll();
    });
  }
  return { sources, init, stopAll, active: () => active.size };
})();
