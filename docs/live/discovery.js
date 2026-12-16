"use strict";

// Discovery reads metadata only. A capability check is a separate user gesture and
// discards the sample before it reaches either the workspace or the live journal.
function createSensorDiscovery(sources) {
  const media = { mic: "audioinput", camera: "videoinput" };
  const external = new Set(["heart", "environment", "serial"]);
  const derived = new Set(["linear", "gravity", "orientation", "absolute", "relative"]);
  const permissions = {
    mic: ["microphone"],
    camera: ["camera"],
    location: ["geolocation"],
    acceleration: ["accelerometer"],
    linear: ["accelerometer"],
    gravity: ["accelerometer"],
    rotation: ["gyroscope"],
    magnetic: ["magnetometer"],
    magneticRaw: ["magnetometer"],
    light: ["ambient-light-sensor"],
    orientation: ["accelerometer", "gyroscope"],
    relative: ["accelerometer", "gyroscope"],
    absolute: ["accelerometer", "gyroscope", "magnetometer"],
  };
  const permissionStatus = new Map(),
    results = new Map(),
    probes = new Map();
  let bluetoothAvailable = null,
    devices = null,
    detected = new Set(),
    generation = 0,
    initialized = false,
    scanned = false;
  let change = () => {},
    lost = () => {};
  function group(name) {
    if (external.has(name)) return "External devices";
    if (derived.has(name)) return "Derived readings";
    if (["display", "battery", "location"].includes(name)) return "Device information";
    return "Physical sensors";
  }
  function state(name) {
    const source = sources.find((s) => s.name === name);
    const listed = media[name] && devices?.some((d) => d.kind === media[name]);
    const known = listed || detected.has(name) || name === "location";
    const result = (state, detail, action = "", other = false) => ({
      state,
      detail,
      action,
      other,
      group: group(name),
      detectedByOS: detected.has(name),
      listedByBrowser: !!listed,
    });
    if (!source?.supported) return result("unsupported", "Unsupported in this browser", "", true);
    if (!scanned && name !== "display") return result("scanning", "Checking devices…", "", true);
    if (["heart", "environment"].includes(name) && bluetoothAvailable === false)
      return result("unavailable", "Bluetooth unavailable · Turn on Bluetooth and refresh", "", true);
    const keys = permissions[name] || [];
    const policy = document.permissionsPolicy || document.featurePolicy;
    const features = external.has(name) ? [name === "serial" ? "serial" : "bluetooth"] : keys;
    if (
      keys.some((key) => permissionStatus.get(key)?.state === "denied") ||
      features.some((key) => policy?.features?.().includes(key) && !policy.allowsFeature(key))
    )
      return result("blocked", "Blocked · Review site permissions", "", !known);
    if (probes.has(name))
      return result(
        "checking",
        name === "pen" ? "Write with a pen on this page" : "Checking…",
        "Cancel",
        !known,
      );
    if (external.has(name)) {
      const issue = results.get(name);
      return result(
        "external",
        issue === "disconnected"
          ? "Disconnected · Choose a device"
          : issue === "silent"
            ? "No reading received · Check the connection"
            : "Choose a device to begin",
        "Connect",
      );
    }
    const status = results.get(name);
    if (status === "denied")
      return result(status, "Access denied · Check permissions, then refresh", "", !known);
    if (status === "disconnected") return result(status, "Disconnected · Reconnect and refresh");
    if (status === "busy")
      return result(status, "Busy or unavailable · Close other apps and refresh", "", !known);
    if (status === "missing")
      return result(status, "No device found · Connect a device and refresh", "", true);
    if (status === "silent")
      return result(status, "No reading received · Refresh to check again", "", !known);
    if (status === "ready" || (name === "display" && Number.isFinite(screen.orientation?.angle)))
      return result("ready", "Ready", "Start");
    const granted = keys.length && keys.every((k) => permissionStatus.get(k)?.state === "granted");
    if (media[name] && devices && !listed && granted)
      return result("missing", "No accessible device", "", true);
    if (known && !granted && keys.length)
      return result("permission", "Permission required to check", "Allow access");
    return result(
      "unknown",
      known ? "Detected · Needs a reading" : "Unverified on this device",
      "Check availability",
      !known,
    );
  }
  function fail(name, error) {
    let status = "silent";
    if (
      error?.name === "NotAllowedError" ||
      error?.name === "SecurityError" ||
      (name === "location" && error?.code === 1) ||
      error?.message === "Permission denied"
    )
      status = "denied";
    else if (error?.message === "Disconnected") status = "disconnected";
    else if (error?.name === "NotFoundError") status = "missing";
    else if (media[name] && ["NotReadableError", "AbortError"].includes(error?.name)) status = "busy";
    results.set(name, status);
    change();
    return state(name).detail;
  }
  function cancelAll() {
    for (const cancel of [...probes.values()]) cancel();
  }
  function check(name) {
    if (probes.has(name)) return probes.get(name)();
    if (document.hidden || !["unknown", "permission"].includes(state(name).state)) return;
    const source = sources.find((s) => s.name === name);
    const cleanups = [];
    const running = () => probes.get(name) === cancel;
    const cleanup = (fn) => (running() ? cleanups.push(fn) : fn());
    function finish(status, error) {
      if (!running()) return;
      probes.delete(name);
      for (const fn of cleanups) {
        try {
          fn();
        } catch {}
      }
      if (error) return fail(name, error);
      if (status) results.set(name, status);
      change();
    }
    const cancel = () => finish();
    probes.set(name, cancel);
    change();
    const timeout = media[name] || name === "location" ? 30000 : 8000;
    const timer = setTimeout(() => finish("silent"), timeout);
    cleanup(() => clearTimeout(timer));
    const context = {
      running,
      cleanup,
      status() {},
      stop: () => finish("disconnected"),
      fail: (error) => finish("silent", error),
      on(target, type, fn) {
        if (!running()) return;
        target.addEventListener(type, fn);
        cleanup(() => target.removeEventListener(type, fn));
      },
      interval(fn, ms) {
        const timer = setInterval(fn, ms);
        cleanup(() => clearInterval(timer));
      },
      emit(values) {
        if (!document.hidden && values.some(([, value]) => Number.isFinite(value))) finish("ready");
      },
    };
    try {
      Promise.resolve(source.start(context)).catch(context.fail);
    } catch (error) {
      context.fail(error);
    }
  }
  async function inventory() {
    if (
      document.body.dataset.desktop !== "1" ||
      !["127.0.0.1", "localhost", "[::1]"].includes(location.hostname)
    )
      return [];
    try {
      const response = await fetch("/api/desktop/sensors", {
        mode: "same-origin",
        redirect: "error",
        cache: "no-store",
        credentials: "omit",
        headers: { "X-SIRI-Workspace": "1" },
      });
      if (response.ok) return (await response.json()).detected;
    } catch {}
    return [];
  }
  async function observePermission(key) {
    if (permissionStatus.has(key)) return;
    try {
      const status = await navigator.permissions.query({ name: key });
      if (permissionStatus.has(key)) return;
      permissionStatus.set(key, status);
      status.onchange = () => {
        for (const [name, keys] of Object.entries(permissions)) {
          if (!keys.includes(key)) continue;
          results.delete(name);
          if (status.state !== "granted") {
            probes.get(name)?.();
            lost(name, "Permission changed");
          }
        }
        change();
      };
    } catch {} // Unsupported permission names are unknown, not a denial.
  }
  async function refresh(reset = false) {
    if (document.hidden) return;
    initialized = true;
    const id = ++generation;
    if (reset) {
      for (const [name, value] of results) if (value !== "ready") results.delete(name);
    }
    const enumerate = async () => {
      try {
        return (await navigator.mediaDevices.enumerateDevices())
          .filter((d) => Object.values(media).includes(d.kind))
          .map(({ kind, deviceId }) => ({ kind, deviceId }));
      } catch {
        return null;
      }
    };
    const bluetooth = async () => {
      try {
        return await navigator.bluetooth?.getAvailability?.();
      } catch {
        return null;
      }
    };
    const [inputs, hardware, available] = await Promise.all([
      enumerate(),
      inventory(),
      bluetooth(),
      ...[...new Set(Object.values(permissions).flat())].map(observePermission),
    ]);
    if (id !== generation || document.hidden) return;
    scanned = true;
    bluetoothAvailable = available;
    const previousOS = detected;
    detected = new Set(hardware);
    for (const name of detected) {
      if (!previousOS.has(name) && results.get(name) === "disconnected") results.delete(name);
    }
    for (const name of previousOS) {
      if (detected.has(name) || (media[name] && inputs?.some((d) => d.kind === media[name]))) continue;
      if (results.get(name) === "ready") {
        results.set(name, "disconnected");
        lost(name, "Disconnected");
      }
    }
    const previous = devices;
    devices = inputs;
    if (inputs && previous) {
      for (const [name, kind] of Object.entries(media)) {
        const ids = (list) =>
          list
            .filter((d) => d.kind === kind)
            .map((d) => d.deviceId)
            .sort();
        const before = ids(previous),
          after = ids(inputs);
        if (JSON.stringify(before) === JSON.stringify(after)) continue;
        // Permission can reveal previously redacted IDs without replacing the device.
        if (before.some(Boolean) || results.get(name) !== "ready") results.delete(name);
        if (!after.length) {
          results.set(name, "disconnected");
          probes.get(name)?.();
          lost(name, "Disconnected");
        }
      }
    }
    change();
  }
  function watch(onChange, onLost) {
    change = onChange;
    lost = onLost;
    const update = () => {
      if (initialized && !document.hidden) refresh();
    };
    navigator.mediaDevices?.addEventListener?.("devicechange", update);
    navigator.bluetooth?.addEventListener?.("availabilitychanged", update);
    navigator.serial?.addEventListener?.("connect", update);
    navigator.serial?.addEventListener?.("disconnect", update);
    window.addEventListener("focus", update);
    window.addEventListener("pagehide", cancelAll);
    document.addEventListener("visibilitychange", () => (document.hidden ? cancelAll() : update()));
  }
  return {
    state,
    check,
    fail,
    refresh,
    watch,
    cancelAll,
    // A user may explicitly start a temporary stream from a detected input. Metadata
    // alone never marks it ready, nor does this grant access for retained capture.
    canPreview(name) {
      const cap = state(name);
      return ["permission","unknown"].includes(cap.state) &&
        (cap.listedByBrowser || cap.detectedByOS || name === "location");
    },
    observed(name) {
      if (results.get(name) !== "ready" && !external.has(name)) {
        results.set(name,"ready");
        change();
      }
    },
    canStart: (name) => ["ready", "external"].includes(state(name).state),
  };
}
