// A shortcut installed before the public introduction still starts at the site root.
if ((matchMedia("(display-mode: standalone)").matches || navigator.standalone) && !location.hash) {
  location.replace("./app.html");
}

const statusMode = document.body.dataset.service;
let installEvent;
window.addEventListener("beforeinstallprompt", event => {
  event.preventDefault();
  installEvent = event;
  renderChoices();
});
window.addEventListener("appinstalled", () => {
  installEvent = null;
  renderChoices();
  document.querySelector("#installResult").textContent = "Installed. Open the Sifris icon to start.";
});
if ("serviceWorker" in navigator && window.isSecureContext) {
  navigator.serviceWorker.register("./sw.js").catch(() => {});
}
const menu = document.querySelector("#menu");
const nav = document.querySelector("nav");
menu.hidden = false;
function toggleMenu(open) {
  menu.setAttribute("aria-expanded", String(open));
  nav.classList.toggle("expanded", open);
}
menu.addEventListener("click", () => toggleMenu(!nav.classList.contains("expanded")));
document.addEventListener("click", event => {
  if (!menu.contains(event.target)) toggleMenu(false);
});
document.addEventListener("keydown", event => {
  if (event.key === "Escape" && nav.classList.contains("expanded")) {
    toggleMenu(false);
    menu.focus();
  }
});

const links = [...nav.querySelectorAll("a")];
const sections = links.map(link => document.querySelector(link.hash));
function highlight() {
  const current = sections.findLastIndex(section => section.getBoundingClientRect().top < innerHeight * 0.4);
  const atEnd = scrollY + innerHeight >= document.documentElement.scrollHeight - 2;
  const active = atEnd ? links.at(-1) : links[current];
  for (const link of links) {
    if (link === active) link.setAttribute("aria-current", "location");
    else link.removeAttribute("aria-current");
  }
}
window.addEventListener("scroll", highlight, {passive:true});
window.addEventListener("resize", highlight);

const install = document.querySelector("#install");
const dialog = document.createElement("dialog");
dialog.setAttribute("aria-labelledby", "install-title");
if (dialog.showModal) {
  const close = document.createElement("button");
  close.id = "close";
  close.setAttribute("aria-label", "Close installation instructions");
  close.textContent = "×";
  close.onclick = () => dialog.close();
  dialog.append(close, install);
  document.body.append(dialog);
  dialog.addEventListener("click", event => {
    if (event.target !== dialog) return;
    const box = dialog.getBoundingClientRect();
    if (event.clientX < box.left || event.clientX > box.right || event.clientY < box.top || event.clientY > box.bottom) dialog.close();
  });
  document.querySelectorAll('a[href="#install"]').forEach(link => {
    link.addEventListener("click", event => {
      if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
      event.preventDefault();
      dialog.showModal();
      dialog.scrollTop = 0;
    });
  });
  dialog.addEventListener("close", () => {
    if (location.hash === "#install") history.replaceState(null, "", location.pathname + location.search);
  });
}
const select = document.querySelector("#device");
const ua = navigator.userAgent;
const apple = /iPhone|iPad|iPod/i.test(ua) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
const system = apple ? "ios" : /Android/.test(ua) ? "android" : /CrOS/.test(ua) ? "chromeos" :
  /Win/.test(ua) ? "windows" : /Mac/.test(ua) ? "mac" : /Linux/.test(ua) ? "linux" : "other";
select.value = system;
const promptButton = document.querySelector("#installPrompt");
const steps = document.querySelector("#installSteps");
const browser = document.querySelector("#installMethod");
const result = document.querySelector("#installResult");
const build = document.querySelector("#nativeBuild");
let packages = [];
const desktop = ["Open this page in Chrome.", "In the ⋮ menu choose Cast, save, and share, then Install page as app. Confirm Install."];
const advice = {
  mac: ["Open this page in Safari on macOS Sonoma or newer.", "Choose File → Add to Dock and click Add. In Chrome, use the install icon in the address bar."],
  windows: desktop, linux: desktop, chromeos: desktop,
  ios: ["Open this page in Safari.", "Tap Share → Add to Home Screen. Turn on Open as Web App if shown, then tap Add."],
  android: ["Open this page in Chrome.", "Tap ⋮ → Add to Home screen → Install. If only a shortcut is available, choose Add."],
  other: ["Open this page in a browser with app installation support.", "Choose Install app or Add to Home Screen, if available. Otherwise bookmark the local workspace."]
};
const binaries = {
  "SIRI-Mac-arm64.dmg":["mac","Mac with Apple silicon","Open the disk image, drag Sifris into Applications, then double-click Sifris."],
  "SIRI-Mac-x86_64.dmg":["mac","Intel Mac","Open the disk image, drag Sifris into Applications, then double-click Sifris."],
  "SIRI-Windows-x64.exe":["windows","Windows x64","Open the downloaded installer, select Install, then Open Sifris."],
  "SIRI-Linux-amd64.deb":["linux","Ubuntu or Debian x64","Open the downloaded package, click Install and open Sifris from Applications."]
};
function renderChoices() {
  const os = select.value;
  const current = system === os;
  document.querySelector("#starterDownload").hidden = !current || !document.body.hasAttribute("data-starter") ||
    !window.isSecureContext || !navigator.serviceWorker || !navigator.locks || !window.caches || !window.WebAssembly;
  build.replaceChildren();
  for (const entry of packages) {
    const info = Object.hasOwn(binaries,entry.file) && binaries[entry.file];
    if (!info || info[0] !== os || !/^[0-9a-f]{64}$/.test(entry.sha256) ||
        !Number.isSafeInteger(entry.size) || entry.size < 1 ||
        (entry.channel !== "release" && !(entry.channel === "test" && statusMode === "trial"))) continue;
    const title = document.createElement("h3");
    title.textContent = info[1] + (entry.channel === "test" ? " · Local test build" : "");
    const summary = document.createElement("p");
    summary.textContent = entry.channel === "test" ?
      "This build has no distribution signature. Your system may block it. Use the web app below for everyday use." : info[2];
    const a = document.createElement("a");
    a.textContent = "Download " + entry.file.slice(entry.file.lastIndexOf(".")) + " · " + Math.ceil(entry.size/1e6) + " MB";
    a.href = "./downloads/" + entry.file;
    a.download = entry.file;
    a.className = "button";
    build.append(title,summary,a);
  }
  build.hidden = !build.childElementCount;
  result.textContent = "";
  browser.textContent = build.hidden ? "Install the free web app" : "Or install the web app";
  promptButton.hidden = !(current && installEvent);
  let list = !promptButton.hidden ? ["Choose Install in your browser when prompted."] : [...advice[os]];
  if (!current) list.unshift("Visit this page on your " + select.selectedOptions[0].textContent + ".");
  list.push("Open the Sifris icon and ask a question. Choose the starter AI if prompted.");
  steps.replaceChildren(...list.map(text => {const li = document.createElement("li"); li.textContent = text; return li;}));
}
const starterButton = document.querySelector("#starterButton");
const starterStatus = document.querySelector("#starterStatus");
let download;
function cancelDownload() {
  if (download) download.abort();
}
dialog.addEventListener("close",cancelDownload);
select.addEventListener("change",()=>{cancelDownload(); renderChoices();});
starterButton.onclick = async () => {
  if (download) return cancelDownload();
  const controller = download = new AbortController();
  starterButton.textContent = "Cancel download";
  starterStatus.textContent = "Checking available storage…";
  try {
    if (navigator.deviceMemory && navigator.deviceMemory < 2)
      throw Error("Your device reports too little memory. Use the guide or online access instead.");
    await Promise.race([navigator.serviceWorker.ready, new Promise((_, reject) =>
      setTimeout(() => reject(Error("Offline storage is unavailable. You can still open Sifris.")), 12000))]);
    let downloaded = 0;
    await SiriCapabilities.importFiles("language", [], {
      signal:controller.signal,
      progress:bytes=>{
        downloaded += bytes;
        starterStatus.textContent = "Downloading and checking files · " + SiriCapabilities.mb(downloaded);
      }
    });
    if (controller.signal.aborted) throw Error();
    starterStatus.textContent = "Local AI is ready. Opening Sifris…";
    location.assign("./app.html");
  } catch (e) {
    starterStatus.textContent = controller.signal.aborted ? "Canceled. You can restart the download." : e.message;
  } finally {
    download = null;
    starterButton.textContent = "Download local AI & open · 162 MB";
  }
};
promptButton.onclick = async () => {
  const prompt = installEvent;
  if (!prompt || system !== select.value) return;
  installEvent = null;
  promptButton.hidden = true;
  try {
    await prompt.prompt();
    const {outcome} = await prompt.userChoice;
    renderChoices();
    result.textContent = outcome === "accepted" ? "Open Sifris from your apps to get started." : "Installation canceled. You can still open Sifris here.";
  } catch {
    renderChoices();
    result.textContent = "Follow your browser’s steps above to install.";
  }
};
renderChoices();
const message = document.querySelector(".service-note");
const availability = document.querySelector("#availability");
if (statusMode === "trial") {
  message.textContent = "Online preview on this computer · No real charges or payouts";
  message.hidden = false;
  availability.textContent = "Private trial · 1,000 trial units per new account. Spending starts at zero. No real payments or rewards.";
} else if (statusMode === "preview") {
  const plan = document.querySelector("#public-plan");
  plan.querySelector("h3").textContent = "Free preview";
  plan.querySelector("h3 + p").textContent = "Create an account and ask a question. No download or payment details needed.";
  plan.querySelector("ul").innerHTML = "<li>Use Qwen2.5 on the Sifris server</li><li>Ask up to 20 questions per day while capacity lasts</li><li>Move work between Public and Local</li>";
  availability.textContent = "The preview resets at midnight UTC. Paid models and contribution rewards are unavailable in the preview.";
  document.querySelector("#public-access p + p").textContent = "Public runs on the Sifris server. Sign in for free to ask short questions. Your browser encrypts saved chats. You can back them up to your account or move a chat to Local.";
  document.querySelector("#privacy div + div p").textContent = "Local work stays on your device unless you share it. The Sifris server processes each question you send in Public and the context you approve. Account backup is optional.";
  document.querySelector("#earn .fine").textContent = "Contribution rewards require separate approval and funded work. Enrollment is closed in the free preview.";
} else if (statusMode === "public") {
  availability.textContent = "After account approval, compare model prices before sending. A zero spending limit allows free models only.";
} else {
  message.textContent = "Public sign-in is pending. Sifris Local is available now.";
  message.hidden = false;
  document.querySelector(".account").textContent = "Public access";
}
async function getPackages() {
  try {
    const response = await fetch("./downloads/catalog.json",{credentials:"omit",redirect:"error",cache:"no-store"});
    if (!response.ok) return;
    const catalog = await response.json();
    if (!Array.isArray(catalog.packages)) return;
    packages = catalog.packages;
    if (!download) renderChoices();
  } catch { /* Browser installation is independent of optional native builds. */ }
}
if (document.body.hasAttribute("data-downloads")) getPackages();
function deepLink() {
  const target = document.getElementById(location.hash.slice(1));
  if (target === install && dialog.showModal) dialog.showModal();
  if (target instanceof HTMLDetailsElement) {
    target.open = true;
    target.scrollIntoView();
  }
}
window.addEventListener("hashchange", deepLink);
document.querySelectorAll(".scope a").forEach(link => link.addEventListener("click", () => {
  const detail = document.querySelector(link.hash);
  if (detail instanceof HTMLDetailsElement) detail.open = true;
}));
deepLink();
highlight();

// Draw the threads once at print resolution. No animation loop, tracking or remote assets.
function weave(canvas) {
  const pen = canvas.getContext("2d");
  if (!pen) return;
  const {sin, cos, PI} = Math;
  const turn = PI * 2;
  pen.scale(2,2);
  pen.translate(360,305);
  function dot(x, y, radius, color) {
    pen.beginPath();
    pen.arc(x, y, radius, 0, turn);
    pen.fillStyle = color;
    pen.fill();
  }
  function orbit(rx, ry, tilt, points) {
    pen.save();
    pen.rotate(tilt);
    pen.beginPath();
    pen.ellipse(0, 0, rx, ry, 0, 0, turn);
    pen.strokeStyle = "#527fff48";
    pen.lineWidth = .8;
    pen.stroke();
    for (const [t, r] of points) {
      const x = rx*cos(t), y = ry*sin(t);
      dot(x,y,r+5,"#7286ff25");
      dot(x,y,r+1.3,"#f5f9ff");
      dot(x,y,r,"#4f71fa");
    }
    pen.restore();
  }
  orbit(338,154,-.49,[[3.48,4.2],[.47,3]]);
  orbit(305,224,.56,[[4.01,3],[.46,4.2]]);
  orbit(267,260,-.81,[[2.79,2.5],[5.85,4.5]]);

  const ink = pen.createLinearGradient(-235,-155,245,155);
  for (const [offset,color] of [[0,"#30c1f9"],[.25,"#297fff"],[.5,"#154bfa"],[.73,"#3d41f6"],[1,"#a373ff"]]) {
    ink.addColorStop(offset,color);
  }
  pen.rotate(-.35);
  function point(t, a) {
    const u = a + 2*t + .45*sin(3*t);
    const r = 82 + 17*cos(3*u - 4*t + .8*sin(t*2));
    const distance = 171 + 19*cos(3*t) + r*cos(u);
    const height = 70*sin(3*t+.6) + r*sin(u);
    return [distance*cos(t), .84*distance*sin(t) + .55*height];
  }
  pen.strokeStyle = ink;
  pen.fillStyle = ink;
  for (let i = 0; i < 152; i++) {
    const a = turn*i/152;
    pen.beginPath();
    for (let j = 0; j < 520; j++) {
      const [x,y] = point(turn*j/520,a);
      pen.lineTo(x,y);
      if (j % 3 === 0) pen.fillRect(x-.6, y-.6, 1.2,1.2);
    }
    pen.closePath();
    pen.globalAlpha = .32+.23*cos(4*a);
    pen.lineWidth = .92;
    pen.stroke();
  }
}
weave(document.querySelector("canvas"));
