"use strict";

// Read browser metadata only. The composer asks for audio on an explicit tap.
function createSensorDiscovery(sources) {
  const media = navigator.mediaDevices;
  let permission, issue, listed = false, generation = 0;
  let change = () => {}, lost = () => {};
  function state(name) {
    const result = (state, detail) => ({ state, detail, listedByBrowser: listed });
    if (!sources.find((s) => s.name === name)?.supported)
      return result("unsupported", "Microphone unavailable in this browser.");
    const policy = document.permissionsPolicy || document.featurePolicy;
    if (permission?.state === "denied" ||
        (policy?.features?.().includes("microphone") && !policy.allowsFeature("microphone")))
      return result("blocked", "Microphone blocked. Review site permissions.");
    if (!listed || issue === "missing")
      return result("missing", "No microphone detected. Connect a microphone and refresh.");
    if (issue === "denied")
      return result("denied", "Microphone access denied. Check permissions and refresh.");
    if (issue === "busy")
      return result("busy", "Microphone busy. Close other apps and refresh.");
    return result("available", "Microphone detected.");
  }
  function fail(name, error) {
    if (error.name === "NotFoundError") issue = "missing";
    else if (error.name === "NotReadableError") issue = "busy";
    else issue = "denied";
    const detail = state(name).detail;
    change();
    return detail;
  }
  async function observePermission() {
    if (permission) return;
    try {
      const status = await navigator.permissions.query({ name: "microphone" });
      if (permission) return;
      permission = status;
      status.onchange = () => {
        if (status.state !== "granted") lost("mic", "Microphone permission changed.");
        refresh(true);
      };
    } catch {} // Browsers without permission queries can still list media inputs.
  }
  async function refresh(reset = false) {
    if (document.hidden) return;
    const id = ++generation;
    const enumerate = async () => {
      try {
        return (await media.enumerateDevices()).some((d) => d.kind === "audioinput");
      } catch {
        return false;
      }
    };
    const [present] = await Promise.all([enumerate(), observePermission()]);
    if (id !== generation || document.hidden) return;
    if (reset || present !== listed) issue = undefined;
    if (!present && listed) lost("mic", "Microphone disconnected. Draft unchanged.");
    listed = present;
    change();
  }
  function watch(onChange, onLost) {
    change = onChange;
    lost = onLost;
    const update = () => refresh(true);
    media?.addEventListener?.("devicechange", update);
    window.addEventListener("focus", update);
    document.addEventListener("visibilitychange", update);
  }
  return { state, fail, refresh, watch };
}
