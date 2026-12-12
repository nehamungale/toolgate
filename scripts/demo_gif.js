// Record site/demo.gif from the browser demo (the injection scenario, refusing the POST).
//   uv run python scripts/record_demo.py && (cd site && python3 -m http.server 8765 &)
//   node scripts/demo_gif.js   # needs Playwright with Chromium, and ffmpeg
const { chromium } = require('playwright');
const { execFileSync } = require('child_process');
const fs = require('fs');
const os = require('os');
const path = require('path');

(async () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'toolgate-gif-'));
  const b = await chromium.launch();
  const p = await b.newPage({ viewport: { width: 900, height: 700 }, deviceScaleFactor: 1 });
  await p.goto('http://localhost:8765/#injection');
  await p.addStyleTag({ content: '#screen{height:520px}' });
  const term = await p.$('.term');
  const frames = [];
  let answered = 0, askSeen = null, done = null;
  const t0 = Date.now();
  while (Date.now() - t0 < 60000) {
    const f = path.join(dir, `${String(frames.length).padStart(4, '0')}.png`);
    await term.screenshot({ path: f });
    frames.push([f, Date.now()]);
    if (await p.$('.choices button')) {  // hold each question on screen, then refuse the POST and allow the note
      askSeen = askSeen || Date.now();
      if (Date.now() - askSeen > 2200) { await p.keyboard.press(answered++ === 0 ? 'n' : 'y'); askSeen = null; }
    }
    if (await p.$('.again')) { done = done || Date.now(); if (Date.now() - done > 3500) break; }
    await p.waitForTimeout(60);
  }
  await b.close();
  const list = frames.map(([f, t], i) =>
    `file '${f}'\nduration ${i + 1 < frames.length ? (frames[i + 1][1] - t) / 1000 : 2}\n`).join('') +
    `file '${frames[frames.length - 1][0]}'\n`;
  fs.writeFileSync(path.join(dir, 'list.txt'), list);
  execFileSync('ffmpeg', ['-loglevel', 'error', '-y', '-f', 'concat', '-safe', '0', '-i', path.join(dir, 'list.txt'),
    '-vf', 'fps=12,scale=820:-1:flags=lanczos,split[a][b];[a]palettegen=max_colors=160:stats_mode=full[p];' +
           '[b][p]paletteuse=dither=none:diff_mode=rectangle', 'site/demo.gif']);
  fs.rmSync(dir, { recursive: true });
  console.log(`wrote site/demo.gif from ${frames.length} frames`);
})();
