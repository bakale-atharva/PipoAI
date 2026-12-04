// Token cost of each part of a captured OpenClaw request, using llama-server /tokenize.
const fs = require('fs');
const req = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
const tok = async (s) => {
  const r = await fetch('http://127.0.0.1:8080/tokenize', {
    method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ content: s }) });
  return (await r.json()).tokens.length;
};
(async () => {
  const rows = [];
  for (const [i, m] of (req.messages || []).entries()) {
    const text = typeof m.content === 'string' ? m.content : JSON.stringify(m.content);
    rows.push([`message[${i}] ${m.role}`, await tok(text)]);
  }
  let toolTotal = 0;
  const toolRows = [];
  for (const t of req.tools || []) {
    const n = await tok(JSON.stringify(t));
    toolTotal += n;
    toolRows.push([`tool ${t.function?.name ?? t.name}`, n]);
  }
  toolRows.sort((a, b) => b[1] - a[1]);
  console.log('keys:', Object.keys(req).join(', '));
  for (const [k, v] of rows) console.log(String(v).padStart(7), k);
  console.log(String(toolTotal).padStart(7), `TOOLS TOTAL (${toolRows.length} tools)`);
  for (const [k, v] of toolRows) console.log(String(v).padStart(7), '  ', k);
  // Split the system prompt by markdown headings to see big sections.
  const sys = (req.messages || []).find(m => m.role === 'system' || m.role === 'developer');
  if (sys) {
    const text = typeof sys.content === 'string' ? sys.content : sys.content.map(c => c.text || '').join('');
    const parts = text.split(/\n(?=#{1,3} )/);
    const secs = [];
    for (const p of parts) secs.push([p.split('\n')[0].slice(0, 70), await tok(p)]);
    secs.sort((a, b) => b[1] - a[1]);
    console.log('\nSYSTEM PROMPT SECTIONS (top 25):');
    for (const [k, v] of secs.slice(0, 25)) console.log(String(v).padStart(7), '  ', k);
  }
})();
