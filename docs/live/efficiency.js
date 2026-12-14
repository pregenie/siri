// Browser-only comparison. Only installed runtimes see these fixed questions.
// Runtimes do not expose stable identities or resource meters. Keep results in this tab.
"use strict";
window.SiriEfficiency = (() => {
  const normalize = (s) =>
    s
      .trim()
      .toLowerCase()
      .replace(/[.\s!]+$/, "");
  let policy, comparison;
  function task(q) {
    return policy && new RegExp(policy.reasoning, "i").test(q)
      ? "reasoning"
      : "general";
  }
  async function measure(run, signal, progress) {
    const counts = { general: 0, complex: 0, evidence: 0 };
    const durations = { general: 0, complex: 0, evidence: 0 };
    let n = 0;
    const ask = async (category, question) => {
      signal.throwIfAborted();
      progress(++n);
      const start = performance.now();
      const text = await run(question, signal);
      if (!text.trim()) throw Error("Incomplete response");
      durations[category] += Math.max(1, performance.now() - start);
      return normalize(text);
    };
    for (const group of ["general", "complex"])
      for (const [q, expected] of policy[group]) {
        const answer = await ask(
          group,
          q + " Reply with just the answer, no explanation.",
        );
        counts[group] += Number(expected.split("|").includes(answer));
      }
    for (const [first, second, claim, expected] of policy.evidence) {
      const results = [];
      for (const [a, b] of [
        [first, second],
        [second, first],
      ]) {
        results.push(
          await ask(
            "evidence",
            "Using only the two records, is the claim true? Reply with only yes, no, or unknown. Use unknown for missing or conflicting evidence.\n" +
              `Record 1: ${a}\nRecord 2: ${b}\nClaim: ${claim}`,
          ),
        );
      }
      counts.evidence += Number(results.every((v) => v === expected));
    }
    return { counts, durations };
  }
  async function compare(runners, signal, progress) {
    const res = await fetch("./live/engine-policy.json", {
      mode: "same-origin",
      credentials: "omit",
      redirect: "error",
    });
    if (!res.ok) throw Error("Comparison questions are unavailable.");
    policy = await res.json();
    const trials = [];
    for (const [name, run] of Object.entries(runners)) {
      const result = await measure(run, signal, (n) => progress(name, n));
      trials.push({ name, ...result });
    }
    signal.throwIfAborted();
    const choices = {};
    for (const kind of ["general", "reasoning"]) {
      const complex = kind === "reasoning";
      const [quality, , truth, speed] = policy.weights[kind];
      const rows = trials.map(({ name, counts, durations }) => {
        const correct = complex
          ? counts.complex
          : counts.general + counts.complex;
        const total =
          policy.complex.length + (complex ? 0 : policy.general.length);
        const time = complex
          ? durations.complex
          : Object.values(durations).reduce((a, b) => a + b);
        const rate = (correct + (complex ? 0 : counts.evidence)) / time;
        const points =
          (quality * correct) / total +
          (truth * counts.evidence) / policy.evidence.length;
        return { name, rate, points };
      });
      const fastest = Math.max(...rows.map((r) => r.rate));
      for (const row of rows)
        row.score =
          ((row.points + (fastest ? (speed * row.rate) / fastest : 0)) * 100) /
          (quality + truth + speed);
      rows.sort((a, b) => b.score - a.score);
      choices[kind] = rows;
    }
    comparison = choices;
    return choices;
  }
  return {
    compare,
    choice: (q) => comparison?.[task(q)]?.[0]?.name,
    results: () => comparison,
  };
})();
