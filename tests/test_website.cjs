// Browser check for the website: the song light, the handset, the prints, the room picker,
// the lights going down for the rooms, the pause key, reduced motion, links, images, phone layout
// and reading without JavaScript.
// npm install --prefix .staging/website-test-tools --no-save playwright
// node tests/test_website.cjs [https://deployment.example]
const {chromium} = require('playwright');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const http = require('node:http');

const TYPES = {'.html': 'text/html', '.css': 'text/css', '.js': 'text/javascript', '.svg': 'image/svg+xml',
  '.png': 'image/png', '.webp': 'image/webp', '.json': 'application/json'};

async function serve() {
  const root = path.resolve(process.env.HALO_WEBSITE_DIR || path.join(__dirname, '..', 'website'));
  const server = http.createServer((req, res) => {
    const name = decodeURIComponent(new URL(req.url, 'http://x').pathname);
    const file = path.resolve(root, '.' + (name === '/' ? '/index.html' : name));
    if (!file.startsWith(root + path.sep) || !fs.existsSync(file) || !fs.statSync(file).isFile()) {
      res.writeHead(404); res.end('not found'); return;
    }
    res.writeHead(200, {'content-type': TYPES[path.extname(file)] || 'application/octet-stream'});
    fs.createReadStream(file).pipe(res);
  });
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  return {server, base: `http://127.0.0.1:${server.address().port}/`};
}

async function main() {
  let server = null;
  let base = process.argv[2];
  if (!base) ({server, base} = await serve());
  const browser = await chromium.launch(process.env.HALO_BROWSER_CHANNEL ? {channel: process.env.HALO_BROWSER_CHANNEL} : {});
  const missing = [];
  const errors = [];
  try {
    const page = await browser.newPage({viewport: {width: 1440, height: 900}});
    page.on('response', (r) => { if (r.status() >= 400 && !r.url().includes('/_vercel/')) missing.push(r.status() + ' ' + r.url()); });
    page.on('pageerror', (e) => errors.push(e.message));
    await page.goto(base, {waitUntil: 'networkidle'});
    const songA = () => page.evaluate(() => getComputedStyle(document.documentElement).getPropertyValue('--song-a').trim());
    const shotOn = () => page.evaluate(() => [...document.querySelectorAll('.screen-shot')].findIndex((s) => s.classList.contains('is-on')));

    // Track 01: a print changes the song on the monitor and the light follows; autoplay stops.
    const night = () => page.evaluate(() => [document.documentElement.classList.contains('is-night'),
      getComputedStyle(document.querySelector('.night')).opacity]);
    assert.equal(await songA(), 'rgb(217, 76, 132)', 'starts in the Afterglow light');
    // The first view is left to the headline and the lit screen: the handset waits below it.
    const handsetShown = () => page.evaluate(() => getComputedStyle(document.querySelector('.handset')).opacity);
    assert.equal(await handsetShown(), '0', 'the handset waits below the first view');
    assert.deepEqual(await night(), [false, '0'], 'the gallery starts with its lights up');
    // The light really turns: its layer's angle moves on its own.
    const lightTurn = () => page.evaluate(() => getComputedStyle(document.querySelector('.edge-line'), '::before').transform);
    const turnA = await lightTurn();
    await page.waitForTimeout(400);
    assert.notEqual(await lightTurn(), turnA, 'the edge light turns');
    const lightColour = () => page.evaluate(() => getComputedStyle(document.querySelector('.edge-line'), '::before').getPropertyValue('--song-a').trim());
    await page.click('.print[data-print="2"]');
    await page.waitForTimeout(120);
    const midway = await lightColour();
    assert.ok(midway !== 'rgb(47, 95, 217)' && midway !== 'rgb(217, 76, 132)', `the light fades between songs (got ${midway})`);
    await page.waitForTimeout(1400);
    assert.equal(await lightColour(), 'rgb(47, 95, 217)', 'the light settles on the new song');
    assert.equal(await songA(), 'rgb(47, 95, 217)', 'Paper moons re-tints the light');
    assert.equal(await shotOn(), 1, 'the monitor shows the Paper moons capture');
    assert.equal(await page.getAttribute('.print[data-print="2"]', 'aria-pressed'), 'true');
    await page.waitForTimeout(7000);
    assert.equal(await shotOn(), 1, 'a chosen print is not replaced by autoplay');

    // Once the visitor has moved on, the handset has risen.
    await page.mouse.move(720, 300);
    await page.mouse.wheel(0, 420);
    await page.waitForTimeout(1200);
    assert.equal(await handsetShown(), '1', 'the handset rises once the visitor scrolls');

    // The handset: a chip goes to its track, the light follows the track, next steps on.
    await page.click('.tracks a[data-go="3"]');
    await page.waitForTimeout(1500);
    assert.equal(await page.evaluate(() => document.body.dataset.track), '3');
    assert.equal(await songA(), 'rgb(29, 217, 213)', 'the rooms track has the Low tide light');
    assert.equal(await page.getAttribute('.tracks a[data-go="3"]', 'aria-current'), 'true');
    assert.deepEqual(await night(), [true, '1'], 'the lights are down for the rooms');

    // Track 03: the room picker, by click and by arrow key; Flow lyrics is first and new.
    assert.equal(await page.evaluate(() => document.querySelector('.room-key').dataset.room), 'flow-lyrics');
    assert.equal(await page.evaluate(() => document.querySelectorAll('.room-key').length), 8, 'eight rooms');
    await page.click('.room-key[data-room="vinyl"]');
    await page.waitForTimeout(500);
    assert.deepEqual(await page.evaluate(() => [document.getElementById('room-img').getAttribute('src'), document.getElementById('room-name').textContent]),
      ['assets/rooms/vinyl.webp', 'Vinyl']);
    assert.equal(await page.evaluate(() => document.getElementById('room-spill').getAttribute('src')), 'assets/rooms/vinyl.webp',
      'the room casts its own light');
    assert.equal(await page.evaluate(() => document.querySelectorAll('.room-stage .room-panel').length), 8, 'the rooms stand in a ring');
    assert.match(await page.evaluate(() => document.querySelector('.room-panel.is-front img').getAttribute('src')), /vinyl\.webp$/,
      'the ring turns the chosen room to the front');
    await page.keyboard.press('ArrowDown');
    await page.waitForTimeout(500);
    assert.equal(await page.evaluate(() => document.getElementById('room-img').getAttribute('src')), 'assets/rooms/horizon.webp');
    assert.equal(await page.evaluate(() => document.activeElement.dataset.room), 'horizon');

    // The play key pauses and resumes the page's motion.
    await page.click('.key-play');
    assert.equal(await page.evaluate(() => document.body.classList.contains('is-still')), true);
    assert.equal(await page.evaluate(() => getComputedStyle(document.querySelector('.edge'), '::before').animationPlayState), 'paused');
    assert.equal(await page.getAttribute('.key-play', 'aria-label'), "Play the page's motion");
    await page.click('.key-play');
    assert.equal(await page.evaluate(() => document.body.classList.contains('is-still')), false);
    await page.click('.key[data-step="next"]');
    await page.waitForTimeout(1500);
    assert.equal(await page.evaluate(() => document.body.dataset.track), '4');
    assert.deepEqual(await night(), [false, '0'], 'the lights come back up after the rooms');

    // Links come from site-config.js; every image decodes.
    const site = await page.evaluate(() => window.HALO_SITE);
    const downloads = await page.evaluate(() => [...new Set([...document.querySelectorAll('[data-download]')].map((a) => a.href))]);
    assert.deepEqual(downloads, [site.downloadUrl]);
    assert.ok(/\/releases\/latest\/download\/Halo-Windows-x64\.zip$/.test(site.downloadUrl), 'download points at a release asset');
    const repos = await page.evaluate(() => [...new Set([...document.querySelectorAll('[data-repository]')].map((a) => a.href.replace(/\/$/, '')))]);
    assert.deepEqual(repos, [site.repositoryUrl.replace(/\/$/, '')]);
    const broken = await page.evaluate(async () => {
      const imgs = [...document.images];
      imgs.forEach((i) => { i.loading = 'eager'; });
      await Promise.all(imgs.map((i) => i.decode().catch(() => null)));
      return imgs.filter((i) => i.naturalWidth === 0).map((i) => i.src);
    });
    assert.deepEqual(broken, [], 'all images decode');
    for (const key of ['flow-lyrics', 'flow', 'vinyl', 'horizon', 'lyrics', 'studio', 'cinema', 'orbit']) {
      const status = await page.evaluate(async (k) => (await fetch('assets/rooms/' + k + '.webp')).status, key);
      assert.equal(status, 200, 'room capture ' + key);
    }
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth), 0, 'no sideways scroll on desktop');

    // The wheel of rooms: it turns on by itself while in view, and a drag spins it like a wheel.
    const wheelPage = await browser.newPage({viewport: {width: 1440, height: 900}});
    await wheelPage.goto(base, {waitUntil: 'networkidle'});
    await wheelPage.evaluate(() => { const s = document.querySelector('.room-stage'); scrollTo({top: s.getBoundingClientRect().top + scrollY - 160, behavior: 'instant'}); });
    const frontRoom = () => wheelPage.evaluate(() => document.querySelector('.room-panel.is-front img').getAttribute('src').replace(/^.*\/|\.webp$/g, ''));
    assert.equal(await frontRoom(), 'flow-lyrics');
    await wheelPage.waitForTimeout(5200);
    assert.equal(await frontRoom(), 'flow', 'the wheel turns on to the next room by itself');
    assert.equal(await wheelPage.evaluate(() => document.querySelector('.room-key.is-on').dataset.room), 'flow', 'the room list follows the wheel');
    assert.equal(await wheelPage.evaluate(() => document.querySelector('.room-panel img').draggable), false, 'grabbing the wheel never lifts a picture');
    const stageBox = await wheelPage.evaluate(() => { const r = document.querySelector('.room-ring').getBoundingClientRect(); return {x: r.left + r.width / 2, y: r.top + r.height / 2, w: r.width}; });
    await wheelPage.mouse.move(stageBox.x + stageBox.w * 0.3, stageBox.y);
    await wheelPage.mouse.down();
    for (let i = 1; i <= 12; i++) { await wheelPage.mouse.move(stageBox.x + stageBox.w * 0.3 - (stageBox.w * 1.05 * i) / 12, stageBox.y); await wheelPage.waitForTimeout(16); }
    await wheelPage.waitForTimeout(120);
    await wheelPage.mouse.up();
    await wheelPage.waitForTimeout(1200);
    assert.equal(await frontRoom(), 'vinyl', 'dragging the wheel left by a room width turns it on one room');
    assert.equal(await wheelPage.evaluate(() => document.getElementById('room-name').textContent), 'Vinyl', 'the label names the room the wheel settled on');
    await wheelPage.waitForTimeout(5000);
    assert.equal(await frontRoom(), 'vinyl', 'after a drag the wheel waits before turning on by itself again');
    await wheelPage.close();

    // Reduced motion: the light holds still and there is no autoplay.
    const calm = await browser.newPage({viewport: {width: 1440, height: 900}, reducedMotion: 'reduce'});
    await calm.goto(base, {waitUntil: 'networkidle'});
    assert.equal(await calm.evaluate(() => document.body.classList.contains('is-still')), true);
    assert.equal(await calm.evaluate(() => getComputedStyle(document.querySelector('.edge'), '::before').animationName), 'none');
    assert.equal(await calm.evaluate(() => document.querySelectorAll('.is-waiting, .sung .w').length), 0,
      'nothing waits to swing in or be sung');
    await calm.waitForTimeout(7000);
    assert.equal(await calm.evaluate(() => [...document.querySelectorAll('.screen-shot')].findIndex((s) => s.classList.contains('is-on'))), 0);

    // Phone: no sideways scroll; the handset shows only the current track.
    const phone = await browser.newPage({viewport: {width: 390, height: 844}, isMobile: true, hasTouch: true});
    await phone.goto(base, {waitUntil: 'networkidle'});
    assert.equal(await phone.evaluate(() => document.documentElement.scrollWidth - innerWidth), 0, 'no sideways scroll on a phone');
    assert.equal(await phone.evaluate(() => [...document.querySelectorAll('.tracks li')].filter((li) => getComputedStyle(li).display !== 'none').length), 1);

    // Without JavaScript the page still reads and downloads.
    const plain = await browser.newContext({javaScriptEnabled: false, viewport: {width: 390, height: 844}});
    const nojs = await plain.newPage();
    await nojs.goto(base, {waitUntil: 'load'});
    assert.ok((await nojs.evaluate(() => document.querySelector('[data-download]').href)).endsWith('Halo-Windows-x64.zip'));
    assert.equal(await nojs.evaluate(() => document.querySelector('.key-play').hidden), true, 'the pause key needs JavaScript, so it stays hidden');
    assert.ok((await nojs.evaluate(() => document.body.innerText)).includes('Before you download'));
    assert.equal(await nojs.evaluate(() => getComputedStyle(document.getElementById('rooms')).backgroundColor), 'rgb(20, 27, 24)',
      'without scripts the rooms are simply dark');

    assert.deepEqual(missing, [], 'no missing files');
    assert.deepEqual(errors, [], 'no page errors');
    console.log('website check passed: ' + base);
  } finally {
    await browser.close();
    if (server) server.close();
  }
}

main().catch((error) => { console.error(error); process.exit(1); });
