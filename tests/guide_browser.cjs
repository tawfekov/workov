// Optional real-browser checks. Run with WORKOV_TEST_GUIDE=1 node tests/headless.cjs
// and playwright-core on the module path. CHROME_BIN can select an installed Chromium.
const assert = require('node:assert/strict');
const { chromium } = require('playwright-core');

module.exports = async function checkGuide(url) {
  const browser = await chromium.launch({ executablePath: process.env.CHROME_BIN });
  try {
    const page = await browser.newPage({ viewport: { width: 1280, height: 800 } });
    page.setDefaultTimeout(5000);
    const writes = [], errors = [];
    page.on('pageerror', e => errors.push(e.message));
    await page.route('**/*', route => {
      const request = route.request();
      if (request.method() !== 'GET') writes.push(request.method() + ' ' + new URL(request.url()).pathname);
      if (request.method() !== 'GET' || new URL(request.url()).origin !== new URL(url).origin) return route.abort();
      return route.continue();
    });
    const guide = page.locator('#wv-guide');
    const start = page.locator('#wv-guide-start');
    const next = guide.locator('.wg-next');
    const sample = guide.locator('.wg-action');
    const step = async label => assert.equal(await guide.locator('[aria-current="step"] .wg-label').textContent(), label);
    const status = async label => assert.equal(await guide.locator('.wg-status').textContent(), label);
    const checkLayout = async () => {
      assert(await guide.evaluate(el => {
        const panel = el.querySelector('.wg-panel').getBoundingClientRect();
        return panel.left >= 0 && panel.right <= innerWidth && panel.top >= 0 && panel.bottom <= innerHeight &&
          ['header', 'nav', 'section', 'footer'].every(tag => {
            const node = el.querySelector(tag);
            return node.scrollWidth <= node.clientWidth + 1;
          });
      }), 'the guide fits the viewport without horizontal scrolling');
    };

    await page.goto(url);
    await start.click();
    await step('Projects');
    await sample.click();
    await status('Connected');
    await next.click();
    await step('Settings');
    await guide.locator('select').selectOption('1');
    await sample.click();
    await status('Saved');
    await next.click();
    await step('Dispatch');
    await sample.click();
    await status('Specifying');
    await next.click();
    await step('Pause & resume');
    await sample.click();
    await status('Paused');
    await guide.locator('.wg-exit').click();
    await page.reload();
    assert.equal(await start.textContent(), 'Resume tour');
    await start.click();
    await step('Pause & resume');
    await status('Paused');
    await sample.click();
    await status('Running');
    await next.click();
    await step('Review');
    await guide.locator('.wg-skip').click();
    await status('Draft kept');
    await sample.click();
    await sample.click();
    await status('Approved');
    await next.click();
    await step('Save & return');
    await page.keyboard.press('Control+s');
    await status('Saved');
    await guide.locator('.wg-back').click();
    await step('Review');
    await next.click();
    await next.click();
    assert.equal(await guide.isVisible(), false);
    await page.reload();
    assert.equal(await start.isVisible(), false);
    await page.locator('#system-btn').click();
    await page.locator('#wv-guide-system').click();
    await step('Projects');
    await status('Local Git repository');
    await page.keyboard.press('Escape');
    await guide.waitFor({ state: 'hidden' });
    assert.equal(await page.evaluate(() => document.activeElement.id), 'system-btn');

    await page.locator('#wv-guide-hide').click();
    await page.reload();
    assert.equal(await start.isVisible(), false);
    await page.locator('#wv-guide-open').click();
    for (const [width, height] of [[320, 620], [720, 390], [1200, 800]]) {
      await page.setViewportSize({ width, height });
      const links = guide.locator('nav button');
      for (let i = 0; i < 6; i++) {
        await links.nth(i).click();
        await checkLayout();
      }
    }
    await page.keyboard.press('Escape');
    await page.evaluate(() => localStorage.setItem('workov.quick-tour.v1', '{"step":-1}'));
    await page.reload();
    await start.click();
    await step('Projects');
    await page.evaluate(() => {
      const set = Storage.prototype.setItem;
      Storage.prototype.setItem = function (key, value) {
        if (key === 'workov.quick-tour.v1') throw new Error('Storage disabled');
        return set.call(this, key, value);
      };
    });
    await next.click();
    assert.equal(await guide.locator('.wg-exit').textContent(), 'Close tour');
    await guide.locator('.wg-close').click();
    await page.locator('#wv-guide-open').click();
    await step('Settings');
    assert.deepEqual(errors, [], 'no uncaught page errors');
    assert.deepEqual(writes, [], 'the tour never performs a live operation');
    console.log('Workov quick tour: browser checks passed');
  } finally {
    await browser.close();
  }
};
