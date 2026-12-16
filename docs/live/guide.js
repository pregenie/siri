// Read only the guide shipped with this workspace. No account data enters this index.
"use strict";
window.SiriGuide = (() => {
  let book, rules, index, weights, ready;
  // Match the new name and older saved questions against the same routing rules.
  const normalize = s => s.toLowerCase().replace(/\bsifris\b/g, "siri");
  const read = async (name) => {
    const res = await fetch("./live/" + name, {
      mode: "same-origin",
      redirect: "error",
      credentials: "omit",
    });
    if (!res.ok) throw Error("Guide unavailable");
    return res.json();
  };
  const words = (s) =>
    new Set(
      (normalize(s).match(/[a-z0-9]+/g) || [])
        .filter((w) => w.length > 1 && !rules.stop.has(w))
        .map((w) => w.replace(/s$/, "")),
    );
  async function init() {
    const [guide, routes] = await Promise.all([read("platform.json"), read("guide-rules.json")]);
    rules = {
      stop: new Set(routes.stop.split(" ")),
      topics: Object.entries(routes.topics).map(([id, rx]) => [id, new RegExp(rx)]),
      help: routes.help,
      personal: routes.personal.map(([name, ...tests]) => [
        name,
        tests.map((rx) => [rx.startsWith("!"), new RegExp(rx.replace(/^!/, ""))]),
      ]),
    };
    weights = new Map();
    index = guide.topics.map((t) => {
      const phrases = [t.title, ...t.questions].map(words);
      const unique = new Set(phrases.flatMap((p) => [...p]));
      for (const w of unique) weights.set(w, 1 + (weights.get(w) || 0));
      return { t, phrases };
    });
    for (const [w, n] of weights) weights.set(w, 1 + Math.log((index.length + 1) / (n + 1)));
    book = guide;
    return book;
  }
  function load() {
    return (ready ||= init().catch(() => {
      ready = null;
      return null;
    }));
  }
  function intent(question) {
    const q = normalize(question);
    return rules?.personal.find(([, tests]) =>
      tests.every(([negative, rx]) => rx.test(q) !== negative),
    )?.[0];
  }
  const topic = (id) => book?.topics.find((t) => t.id === id);
  const weight = (group) => [...group].reduce((acc, w) => acc + (weights.get(w) ?? 3), 0);
  function find(question) {
    const q = normalize(question.trim());
    if (
      !book ||
      (/\b(apple|iphone|homepod|ios shortcut)\b/.test(q) && !q.includes("siri platform"))
    )
      return;
    for (const [id, rx] of rules.topics) if (rx.test(q)) return topic(id);
    if (
      /^(?:hi[, ]+)?(?:who are you|what are you|what is siri|tell me about siri|what is this platform)[?!. ]*$/.test(
        q,
      )
    )
      return topic("identity");
    const tokens = words(q),
      explicit = /\b(siri|this platform)\b/.test(q);
    let score = 0,
      match;
    for (const { t, phrases } of index)
      for (const p of phrases) {
        const shared = [...tokens].filter((w) => p.has(w));
        if (
          !shared.length ||
          (shared.length < 2 &&
            !explicit &&
            (shared.length !== p.size || shared.length !== tokens.size))
        )
          continue;
        const value = (2 * weight(shared)) / (weight(tokens) + weight(p));
        if (value > score) {
          score = value;
          match = t;
        }
      }
    return score >= (explicit ? 0.47 : 0.69) ? match : undefined;
  }
  load();
  return {
    load,
    find,
    intent,
    help: (name) => rules?.help?.[name],
    topic,
    version: () => book?.version,
    about: (q) => /\b(siri|this platform)\b/.test(normalize(q)) && !/\b(apple|iphone|homepod)\b/i.test(q),
  };
})();
