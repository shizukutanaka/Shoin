const assert = require("node:assert/strict");
const {readFileSync} = require("node:fs");

const {app, typo, correction, miss, hit} = JSON.parse(readFileSync(0, "utf8"));
const block = app.split("/* ---------- global search ---------- */")[1]
  .split("wireGlobalSearch($(")[0];

function el(tag, className, textContent){
  return {
    tag, className, textContent, dataset: {}, children: [],
    append(...nodes){ this.children.push(...nodes); },
    replaceChildren(){ this.children.length = 0; },
  };
}

async function run(){
  const queries = [];
  const responses = [miss, hit, {hits: [], suggestions: []}];
  const api = async (path, options) => {
    assert.equal(path, "/api/search");
    assert.equal(options.method, "POST");
    queries.push(JSON.parse(options.body).question);
    return {json: async () => responses.shift()};
  };
  const wire = new Function("el", "t", "api", block + "\nreturn wireGlobalSearch;");
  const results = el("ul");
  const status = el("p");
  const input = {value: typo, focus(){ this.focused = true; }};
  const form = {requestSubmit(){ return this.onsubmit({preventDefault(){}}); }};
  wire(el, key => key, api)({open: true, addEventListener(){}}, {}, {}, form, input,
    status, results);

  await form.requestSubmit();
  assert.equal(status.textContent, "search.empty");
  assert.deepEqual(queries, [typo]);
  const button = results.children.flatMap(row => row.children)
    .find(node => node.tag === "button" && node.textContent === correction);
  assert.ok(button, `no correction button for ${typo} → ${correction}`);
  assert.equal(button.type, "button");
  await button.onclick();
  assert.deepEqual(queries, [typo, correction]);
  assert.equal(input.value, correction);
  assert.equal(input.focused, true);
  assert.equal(status.textContent, "");
  assert.equal(results.children.length, hit.hits.length);
  assert.ok(results.children.every(row => row.children[0].className === "search-preview"));

  input.value = typo;
  await form.requestSubmit();
  assert.equal(status.textContent, "search.empty");
  assert.equal(results.children.length, 0);
  console.log(`${typo} → ${correction}: displayed and re-searched`);
}

run().catch(error => { console.error(error); process.exitCode = 1; });
