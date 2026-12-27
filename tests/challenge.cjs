// Offline smoke test for the static pages. Only Node's standard library is needed.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const docs = path.join(__dirname, '..', 'docs');

async function exercise(lang) {
  const es = lang === 'es';
  const dir = es ? path.join(docs, 'es') : docs;
  const html = fs.readFileSync(path.join(dir, 'index.html'), 'utf8');
  assert(html.includes(`<html lang="${lang}">`));
  assert(html.includes(es ? 'href="../" hreflang="en"' : 'href="es/" hreflang="es"'));
  const source = [...html.matchAll(/<script defer src="([^"]+)"/g)]
    .map(([, file]) => fs.readFileSync(path.resolve(dir, file), 'utf8')).join('\n');
  const element = () => ({
    addEventListener(name, handler) { this[name] = handler; },
    setAttribute(name, value) { this[name] = value; },
    focus() {},
  });
  const els = Object.fromEntries([...html.matchAll(/\bid="([^"]+)"/g)].map(([, id]) => [id, element()]));
  const cells = Array.from({length: 6}, element);
  const form = element(), cost = {...element(), value: '20'};
  const labels = [];
  const pen = new Proxy({fillText: text => labels.push(text)}, {get: (ctx, key) => ctx[key] || (() => {})});
  els.card.getContext = () => pen;
  els.card.toDataURL = type => 'data:' + type;
  els.chart.clientWidth = 290;
  els.chart.clientHeight = 136;
  const link = {click() { this.clicked = true; }};
  const document = {
    documentElement: {lang},
    getElementById: id => els[id],
    createElement: () => link,
    querySelector: q => q === 'form' ? form : cost,
    querySelectorAll: q => q === 'tbody td' ? cells : q === 'input[name="cost"]' ? [cost] : [],
  };
  let answer, copied, selected;
  const navigator = {clipboard: {writeText: text => { copied = text; }}};
  vm.runInNewContext(source, {
    document, navigator, window: {getSelection: () => ({selectAllChildren: el => { selected = el; }})},
    FormData: class {get() { return answer; }},
    ResizeObserver: class {observe() {}},
  });
  const submit = value => {
    answer = value;
    form.submit({preventDefault() {}, currentTarget: form});
  };
  const low = es ? '+13,97 %' : '+13.97%';
  const high = es ? '+6,93 %' : '+6.93%';
  assert.equal(cells[0].textContent, low);
  assert.equal(els.result.hidden, true);
  submit('0');
  assert.match(els.feedback.textContent, es ? /Inténtalo/ : /Try again/);
  submit('1');
  submit();
  cost.value = '40';
  cost.change();
  assert.equal(cells[0].textContent, high);
  submit('97');
  assert.match(els.feedback.textContent, /96/);
  submit('52');
  submit();
  submit('2');
  assert.equal(els.result.hidden, true);
  submit();
  assert.equal(els.result.hidden, false);
  assert.equal(els.card.hidden, false);
  assert(labels.includes(low) && labels.includes(high));
  assert.match(els.card['aria-label'], es ? /ficticia/ : /fictional/);
  els.download.click();
  assert.equal(link.clicked, true);
  assert.equal(link.href, 'data:image/png');
  await els.share.click();
  assert(copied.endsWith('https://dattadhebe.github.io/stocklab/' + (es ? 'es/' : '')));
  assert(copied.includes(low) && copied.includes(high));
  navigator.clipboard = undefined;
  await els.share.click();
  assert.equal(selected, els['share-text']);
  assert.equal(selected.hidden, false);
  els.reset.click();
  assert.equal(els.result.hidden, true);
}

Promise.all(['en', 'es'].map(exercise)).catch(error => {
  console.error(error);
  process.exitCode = 1;
});
