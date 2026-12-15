'use strict';

// Recognize only full CodeGraph function blocks. Never guess where source or diagnostics end.
function definitionPath(block, name) {
  const lines = block.split(/\r?\n/);
  const location = /^\*\*Location:\*\* ([^:\\]+):([1-9]\d*)$/.exec(lines[2]);
  if (!location || location[1].split('/').some(part => !part || part === '.' || part === '..')) return;
  if (lines[0] !== '**' + name + '** (function)' || lines[1] !== '' ||
      !/^\*\*Signature:\*\* `.+`$/.test(lines[3]) || lines[4] !== '' || !/^```\w+$/.test(lines[5])) return;

  const end = lines.indexOf('```', 6);
  if (end <= 6 || lines[end + 1] !== '**Trail — codegraph_node any of these to follow it (no Read needed)**') return;
  for (let i = 6; i < end; i++) {
    if (!lines[i].startsWith((Number(location[2]) + i - 6) + '\t')) return;
  }
  const trail = lines.slice(end + 2);
  if (!trail.length || !trail.every(line => /^\*\*(Calls →|Called by ←)\*\* .+$/.test(line))) return;
  return location[1];
}

function oneDefinition(text, name, file) {
  const header = /^\*\*(\d+) definitions named "([^"\r\n]+)"\*\*\r?\nReturning \1 in full — pick the one you need \(no Read required\)\.\r?\n\r?\n/.exec(text);
  if (!header || header[2] !== name || !file) return text;
  if (/⚠|stale|truncat|incomplete|\bwarnings?\b|changed on disk|out.of.date|not found|pending .*sync|\+\d+ more/i.test(text)) return text;
  const blocks = text.slice(header[0].length).replace(/\r?\n$/, '').split(/\r?\n\r?\n---\r?\n\r?\n/);
  if (blocks.length < 2 || blocks.length !== Number(header[1])) return text;

  const paths = blocks.map(block => definitionPath(block, name));
  if (paths.includes(undefined) || !paths.includes(file)) return text;
  if (new Set(paths.map(path => path.normalize().toLowerCase())).size !== blocks.length) return text;
  const eol = header[0].endsWith('\r\n') ? '\r\n' : '\n';
  return '**Exact path (1 of ' + blocks.length + ' definitions)**' + eol + eol + blocks[paths.indexOf(file)] + eol;
}

if (require.main === module) {
  const bytes = require('node:fs').readFileSync(0);
  const text = bytes.toString('utf8');
  if (bytes.length === 0) process.exitCode = 1;
  else if (process.argv.length !== 4 || text.includes('\uFFFD')) process.stdout.write(bytes);
  else process.stdout.write(oneDefinition(text, process.argv[2], process.argv[3]));
}

module.exports = oneDefinition;
