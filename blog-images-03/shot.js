const { chromium } = require('playwright');
(async () => {
  const b = await chromium.launch({ args: ['--no-sandbox'] });
  const p = await b.newPage({ viewport: { width: 1200, height: 800 }, deviceScaleFactor: 1 });
  await p.goto('file://' + __dirname + '/cards.html');
  await p.waitForTimeout(600);
  const names = { c1: '01-cover.jpg', c2: '02-cause.jpg', c3: '03-habit.jpg', c4: '04-checklist.jpg' };
  for (const [id, file] of Object.entries(names)) {
    await p.locator('#' + id).screenshot({ path: __dirname + '/' + file, type: 'jpeg', quality: 88 });
    console.log('ok', file);
  }
  await b.close();
})();
