// Captures one OpenAI-style request body to a file and replies with an error (no model run).
const http = require('http');
const fs = require('fs');
const out = process.argv[2];
http.createServer((req, res) => {
  let body = '';
  req.on('data', c => (body += c));
  req.on('end', () => {
    if (req.method === 'GET') {
      res.writeHead(200, { 'content-type': 'application/json' });
      return res.end(JSON.stringify({ object: 'list', data: [{ id: 'qwen3.6-35b-a3b', object: 'model' }] }));
    }
    fs.writeFileSync(out, body);
    console.log('captured', req.url, body.length, 'bytes');
    res.writeHead(400, { 'content-type': 'application/json' });
    res.end(JSON.stringify({ error: { message: 'captured by dump-server', type: 'invalid_request_error' } }));
  });
}).listen(8089, '127.0.0.1', () => console.log('dump server on 8089'));
