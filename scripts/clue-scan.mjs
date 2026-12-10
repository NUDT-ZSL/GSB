import { readFileSync, readdirSync, statSync } from 'node:fs';
import { join, relative } from 'node:path';

const TEXT_EXTENSIONS = new Set([
  '.html', '.js', '.mjs', '.cjs', '.css', '.json', '.svg', '.txt', '.map', '.xml', '.webmanifest',
]);

export function loadClueList(cluePath) {
  const document = JSON.parse(readFileSync(cluePath, 'utf8'));
  return {
    caseSensitive: Boolean(document.caseSensitive),
    clues: document.clues.map((clue) => ({ ...clue, needle: String(clue.needle) })),
  };
}

function walkFiles(root) {
  const files = [];
  const visit = (directory) => {
    let entries;
    try {
      entries = readdirSync(directory, { withFileTypes: true });
    } catch {
      return;
    }
    for (const entry of entries) {
      const absolute = join(directory, entry.name);
      if (entry.isDirectory()) {
        if (entry.name === '.git' || entry.name === 'node_modules') continue;
        visit(absolute);
      } else if (entry.isFile()) {
        files.push(absolute);
      }
    }
  };
  visit(root);
  return files;
}

function lineAndColumn(content, offset) {
  const lineStart = content.lastIndexOf('\n', offset - 1) + 1;
  const line = content.slice(0, offset).split('\n').length;
  const lineEnd = content.indexOf('\n', offset);
  const end = lineEnd === -1 ? content.length : lineEnd;
  return { line, column: offset - lineStart + 1, lineText: content.slice(lineStart, end).trim().slice(0, 220) };
}

export function scanPath(root, clueDocument, options = {}) {
  const includeAllText = options.includeAllText ?? false;
  const files = walkFiles(root);
  const hits = [];
  let scannedFiles = 0;
  let scannedBytes = 0;

  for (const file of files) {
    const extension = file.slice(file.lastIndexOf('.')).toLowerCase();
    const stats = statSync(file);
    if (!includeAllText && !TEXT_EXTENSIONS.has(extension) && stats.size > 2_000_000) continue;
    let content;
    try {
      content = readFileSync(file, 'utf8');
    } catch {
      continue;
    }
    if (content.includes('\u0000') && !includeAllText) continue;
    scannedFiles += 1;
    scannedBytes += stats.size;

    for (const clue of clueDocument.clues) {
      const haystack = clueDocument.caseSensitive ? content : content.toLowerCase();
      const needle = clueDocument.caseSensitive ? clue.needle : clue.needle.toLowerCase();
      let offset = haystack.indexOf(needle);
      while (offset !== -1) {
        hits.push({
          clueId: clue.id,
          category: clue.category,
          file: relative(root, file),
          offset,
          ...lineAndColumn(content, offset),
          snippet: content.slice(Math.max(0, offset - 32), Math.min(content.length, offset + clue.needle.length + 64)),
        });
        if (options.maxHitsPerClueFile && hits.length >= options.maxHitsPerClueFile) break;
        offset = haystack.indexOf(needle, offset + Math.max(1, needle.length));
      }
    }
  }

  return {
    root,
    clueCount: clueDocument.clues.length,
    scannedFiles,
    scannedBytes,
    hitCount: hits.length,
    hits,
  };
}

function parseArgs(argv) {
  const args = { root: 'dist', clues: 'data/debug-clue-list.json', json: false };
  for (const argument of argv.slice(2)) {
    if (argument.startsWith('--root=')) args.root = argument.slice(7);
    else if (argument.startsWith('--clues=')) args.clues = argument.slice(8);
    else if (argument === '--json') args.json = true;
  }
  return args;
}

if (import.meta.url === `file://${process.argv[1]}`) {
  const args = parseArgs(process.argv);
  const clueDocument = loadClueList(args.clues);
  const result = scanPath(args.root, clueDocument);
  if (args.json) {
    process.stdout.write(`${JSON.stringify(result, null, 2)}\n`);
  } else {
    console.log(`Clue scan: ${result.hitCount} hits across ${result.scannedFiles} files / ${result.scannedBytes} bytes`);
    for (const hit of result.hits) console.log(`${hit.clueId} ${hit.file}:${hit.line}:${hit.column} ${hit.snippet}`);
  }
  process.exit(result.hitCount === 0 ? 0 : 1);
}
