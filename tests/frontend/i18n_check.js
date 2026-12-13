// Checks the frontend: every literal T('…') / t('…') text in index.html and js/*.js has an English translation.
// Usage: node i18n_check.js <frontend dir>   -> prints JSON {checked, missing:[...]}
const fs = require('fs'), path = require('path'), vm = require('vm');
const dir = process.argv[2];
const store = {};
const sandbox = { window: {}, document: { documentElement: {}, addEventListener() {} }, navigator: { language: 'en' },
  localStorage: { getItem: k => store[k] ?? null, setItem: (k, v) => { store[k] = v } } };
sandbox.window = sandbox;
vm.createContext(sandbox);
vm.runInContext(fs.readFileSync(path.join(dir, 'js/i18n.js'), 'utf8'), sandbox);
sandbox.i18n.set('en');
const files = ['index.html', ...fs.readdirSync(path.join(dir, 'js')).filter(f => f.endsWith('.js') && f !== 'i18n.js').map(f => 'js/' + f)];
const rx = /\b[Tt]\(\s*(['"])((?:\\.|(?!\1).)*?)\1\s*[,)]/g;
const seen = new Map();
for (const f of files) {
  const src = fs.readFileSync(path.join(dir, f), 'utf8');
  for (const m of src.matchAll(rx)) {
    let text = m[2].replace(/\\n/g, '\n').replace(/\\t/g, '\t').replace(/\\(['"\\])/g, '$1');
    if (f.endsWith('.html')) text = text.replace(/&amp;/g, '&').replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&quot;/g, '"').replace(/&#39;/g, "'");
    if (!seen.has(text)) seen.set(text, f);
  }
}
const missing = [];
for (const [text, f] of seen) {
  if (!/[A-Za-zÄÖÜäöüß]/.test(text)) continue;
  if (sandbox.T(text) === text.split('|')[0]) missing.push({ text, file: f });
}
console.log(JSON.stringify({ checked: seen.size, missing }, null, 1));
