import { createHash } from 'node:crypto';
import { createReadStream, readFileSync, writeFileSync } from 'node:fs';
import { layout } from './installer-manifest.mjs';

// makensis expands __LINE__ inside a macro as callLine.macroLine.
// Goto +2 in installer-hooks.nsh must skip exactly one host Delete.
const [, , template, location, host, output] = process.argv;
const text = readFileSync(template, 'utf8');
const lines = text.split(/\r?\n/).map(line => line.trim());
// Tiny guard probes contain just the two sections. Check full installer plans too.
if (lines.some(line => line.startsWith('!define PRODUCTNAME '))) {
  layout(text, lines.includes('!define MOKU_ISOLATED_BUILD 1'));
}
const call = Number(location.split('.')[0]) - 1;
const start = lines.indexOf('Section Uninstall');
const end = lines.indexOf('SectionEnd', start + 1);
const body = lines.slice(start + 1, end);
const check = '!insertmacro CheckIfAppIsRunning "$INSTDIR\\${MAINBINARYNAME}.exe" "${PRODUCTNAME}"';
const remove = 'Delete "$INSTDIR\\${MAINBINARYNAME}.exe"';
// A trailing backslash continues a comment onto the next physical line.
const next = lines.slice(call + 1, end).find(line => line && (!line.startsWith(';') || line.endsWith('\\')));
if (start < 0 || call <= start || call >= end || lines[call] !== check || next !== remove ||
    body.filter(line => line === check).length !== 1 ||
    body.filter(line => /^Delete\s+.*\$\{MAINBINARYNAME\}/i.test(line)).length !== 1) {
  throw new Error('Unexpected Tauri Uninstall layout. Review the host Delete after CheckIfAppIsRunning before building.');
}

// The layout tests also run this check without a payload. During packaging,
// embed the digest of the same input that Tauri passes to File.
if (host !== undefined || output !== undefined) {
  const hash = createHash('sha256');
  for await (const chunk of createReadStream(host)) hash.update(chunk);
  writeFileSync(output, hash.digest('hex'), 'ascii');
}
