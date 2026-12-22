'use strict';

/**
 * Minimal Node.js bridge for Defuddle v0.19.3.
 *
 * Avoids the verified CLI pitfall where `dist/cli.js` leaves `url` undefined
 * for stdin/local files and breaks the 26 site-specific extractors.
 *
 * Usage:
 *   node defuddle_bridge.js --url <originalUrl> [--input <htmlFile>]
 *   (If --input is omitted, reads UTF-8 HTML from stdin.)
 */

const fs = require('fs');
const path = require('path');

const DEFAULT_DEFUDDLE_DIST = process.env.DEFUDDLE_DIST
  || path.resolve(__dirname, '../plugins/defuddle-skill/node_modules/defuddle/dist');

function parseArgs(argv) {
  const args = { url: '', input: '', defuddleDist: DEFAULT_DEFUDDLE_DIST };
  for (let i = 2; i < argv.length; i++) {
    const a = argv[i];
    if (a === '--url' && i + 1 < argv.length) {
      args.url = argv[++i];
    } else if (a === '--input' && i + 1 < argv.length) {
      args.input = argv[++i];
    } else if (a === '--dist' && i + 1 < argv.length) {
      args.defuddleDist = argv[++i];
    }
  }
  return args;
}

async function readStdin() {
  const chunks = [];
  for await (const chunk of process.stdin) {
    chunks.push(chunk);
  }
  return Buffer.concat(chunks).toString('utf8');
}

async function main() {
  const t0 = Date.now();
  const args = parseArgs(process.argv);
  if (!args.url) {
    process.stderr.write('defuddle_bridge: --url is required\n');
    process.exit(2);
  }

  const html = args.input ? fs.readFileSync(args.input, 'utf8') : await readStdin();
  if (!html || !html.trim()) {
    process.stderr.write('defuddle_bridge: empty HTML input\n');
    process.exit(3);
  }

  const { Defuddle } = require(path.join(args.defuddleDist, 'node.js'));
  const { parseLinkedomHTML } = require(path.join(args.defuddleDist, 'utils', 'linkedom-compat.js'));

  const doc = parseLinkedomHTML(html, args.url);

  let matchedExtractor = null;
  try {
    const { ExtractorRegistry } = require(path.join(args.defuddleDist, 'extractor-registry.js'));
    if (typeof ExtractorRegistry.findExtractor === 'function') {
      const ext = ExtractorRegistry.findExtractor(doc, args.url);
      if (ext) {
        matchedExtractor = (ext.constructor && ext.constructor.name) || 'matched';
      }
    }
  } catch (_) {
    // Non-fatal: observability hint only.
  }

  const result = await Defuddle(doc, args.url, { markdown: true });
  const content = (result && typeof result.content === 'string') ? result.content : '';
  const payload = {
    ok: true,
    url: args.url,
    title: (result && result.title) || '',
    author: (result && result.author) || '',
    site: (result && result.site) || '',
    published: (result && result.published) || '',
    extractor: matchedExtractor,
    content,
    contentLength: content.length,
    elapsedMs: Date.now() - t0,
  };

  process.stdout.write(JSON.stringify(payload));
}

main().catch((err) => {
  process.stderr.write(`defuddle_bridge error: ${err && err.stack ? err.stack : String(err)}\n`);
  process.exit(1);
});
