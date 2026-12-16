// Fresh local verification and protected negative cases. No node, account or model needed.
const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const { runInNewContext } = require("node:vm");
const { webcrypto } = require("node:crypto");
const { i, a } = runInNewContext(
  ["analysis", "reasoning"]
    .map((n) => readFileSync(__dirname + "/../../docs/live/" + n + ".js", "utf8"))
    .join("\n") + ";({i:Inquiry,a:SiriAnalysis})",
  { URL },
);
const file = {
  name: "Meal.csv",
  digest: "meal",
  text: "date,food,protein (g)\n2026-12-10,eggs,6\n2026-12-10,bread,9\n2026-12-11,nuts,2",
};
const subtotal = i.column(file, "total protein on 2026-12-10");
assert.equal(subtotal.total, 15);
assert.equal(subtotal.lines.join(","), "2,3");
assert.equal(i.validate(15, 20, "g", subtotal), "Refuted");
assert.equal(i.validate(15, 15, "g", subtotal), "Supported");
assert.equal(i.validate(15, 15, "mg", subtotal), "Unresolved");
assert.equal(i.validate(15, 15, "g", null), "Unresolved");
assert.equal(
  i.column({ ...file, text: file.text.replace("bread,9", "bread,9 mg") }, "total protein"),
  null,
);
assert.equal(i.column({ ...file, text: file.text.replace("bread,9", "bread,") }, "total protein"), null);
const excel = {
  name: "log.xlsx",
  digest: "x",
  text: "Daily · A1=Food | B1=Protein (g)\nDaily · A2=Egg | B2=6.0\nDaily · A3=Bread | B3=9.0",
};
assert.equal(i.column(excel, "total protein").total, 15);
const freight = (text) =>
  a.passages({ text, name: "costs.txt", digest: "freight" }, "What is the total freight in this document?")
    .refs;
const refs = freight(
  "introductory material\n".repeat(1500) + "Freight: $12.10\nFreight: $7.20\nTax: $1.99",
);
assert.equal(i.checkedAnswer("The total freight in this document is $12.10.", refs).total, 19.3);
assert.equal(i.checkedAnswer("The total freight in this document is $19.30.", refs), null);
const score = i.qualify(freight, webcrypto.getRandomValues(new Uint32Array(24)));
assert.ok(score.pass);
assert.ok(!i.qualify(() => [], new Uint32Array(24)).pass);
const shared = "https://doi.org/10.1000/report";
const results = i
  .compare([
    { url: "https://example.com/a", original: shared, published: "2026-01-01", text: "Protein 15 g" },
    { url: "https://example.org/b", original: shared, published: "", text: "Protein 20 g" },
    { url: "https://example.edu/c", published: "", text: "Protein 20 g" },
  ])
  .join(" ");
assert.match(results, /Count once/);
assert.match(results, /disagree/);
assert.match(results, /no usable publication date/);
assert.match(results, /distinct hosts/);
assert.match(
  i.audit("The record contains 20 g [9]", [subtotal]).join(" "),
  /Untraced quantity.*No matching source/,
);
const room = { files: [file], sensors: [] },
  plan = {
    state: "Active",
    watch: true,
    next: 90,
    seen: [],
    steps: [],
    start: 9,
    target: 15,
    unit: "g",
    budget: 10,
  };
assert.match(i.due(plan, room, 50), /New evidence/);
plan.seen.push(file.digest);
assert.equal(i.due(plan, room, 50), "");
assert.equal(i.due(plan, room, 100), "Check-in due");
for (const state of ["Suspended", "Resolved", "Retired"])
  assert.equal(i.due({ ...plan, state }, room, 100), "");
assert.match(i.progress(plan, 12), /gap 3/);
assert.match(i.progress(plan, 15), /target reached/);
assert.match(i.progress({ ...plan, target: 6 }, 5), /target reached/);
plan.options = [
  { expected: 15, meets: true, cost: 11 },
  { expected: 15, meets: true, cost: 4 },
  { expected: 13, meets: true, cost: 8, test: { verdict: "Supported" } },
];
assert.equal(
  i
    .rank(plan)
    .map((o) => o.index)
    .join(","),
  "2,1,0",
);
console.log("Arithmetic, provenance, conflict, review and ranking checks passed", score);

const foods = i.compare([
  {kind:"food",url:"https://fdc.nal.usda.gov/food-details/1",text:"Protein 6 G"},
  {kind:"food",url:"https://fdc.nal.usda.gov/food-details/2",text:"Protein 12 G"},
]).join("\n");
assert.match(foods,/different records/);
assert.doesNotMatch(foods,/disagree/);

// An unknown budget cannot turn into a requirement that every option be free.
assert(i.rank({ ...plan, budget: "" }).every((o) => o.fits));
assert(i.rank({ ...plan, budget: "0" }).every((o) => !o.fits));
assert.equal(i.due({ ...plan, horizon: null, selected: 0 }, room, 50), "");
