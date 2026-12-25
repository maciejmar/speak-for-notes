// Run from frontend after build:prod, with the same NODE_PATH as session.cjs.
const assert = require('node:assert/strict');
const { chromium } = require('playwright');
const { default: binary } = require('@sparticuz/chromium');

async function check(browser) {
  const page = await browser.newPage({isMobile: true, hasTouch: true, serviceWorkers: 'block',
    viewport: {width: 320, height: 700}});
  page.setDefaultTimeout(15000);
  const settings = {stt: 'a', simple: 'cheap', analysis: 'deep', correction: true, original: false,
    context: true, recurrence: false, show_cost: true, server_audio: true};
  const stt = ['Alpha', 'Beta', 'Gamma', 'Offline'].map((label, i) => ({
    id: 'abcd'[i], label, available: i !== 3, usd_hour: 0.12 + i,
  }));
  const llm = ['cheap', 'deep'].map(id => ({id, label: id, available: true, input: 0.2, output: 1.5}));
  const errors = [], comparisons = [], saves = [];
  let loads = 0;
  page.on('pageerror', e => errors.push(e.message));
  await page.routeWebSocket('**/ws', () => {});
  await page.route('**/*', route => {
    const req = route.request();
    const {origin, pathname} = new URL(req.url());
    if (origin !== 'https://test.local') return route.abort();
    if (!pathname.startsWith('/api/')) return route.fulfill({path: 'dist/speak-for-notes/browser' +
      (pathname === '/' ? '/index.html' : pathname)});
    const reply = json => route.fulfill({json});
    if (pathname === '/api/auth/me') return reply({id: 1, email: 'admin@example.org', is_admin: true});
    if (pathname === '/api/admin/models') {
      if (req.method() === 'PUT') { saves.push(req.postDataJSON()); return reply({}); }
      loads++;
      return reply({settings, stt, llm});
    }
    if (pathname === '/api/admin/compare') {
      comparisons.push([req.method(), req.postDataJSON()]);
      return reply({results: [{id: 'a', text: 'Wynik ' + 'x'.repeat(250), ms: 425, usd: 0.000123},
        {id: 'c', text: '', ms: 999, usd: 0, error: 'Limit zapytań'}]});
    }
    return reply([]);
  });
  await page.goto('https://test.local');
  await page.getByRole('tab', {name: /Admin/}).click();
  await page.getByText('Brak użytkowników.').waitFor();
  await page.evaluate(() => Promise.all(document.getAnimations().filter(a => a.effect.getTiming().iterations !== Infinity).map(a => a.finished.catch(() => {}))));
  assert.equal(loads, 0);
  const panel = page.locator('app-admin');
  const toggle = panel.getByRole('button', {name: 'Modele AI'});
  await toggle.click();
  const labels = {stt: 'Transkrypcja', simple: 'Prosta korekta', analysis: 'Złożone zapytania',
    correction: 'Automatyczna korekta', original: 'Zachowuj oryginalną', context: 'Uwzględniaj kontekst',
    recurrence: 'Rozpoznawaj cykliczne', show_cost: 'Pokazuj szacowany', server_audio: 'Przetwarzaj dźwięk'};
  const select = name => panel.getByRole('combobox', {name: labels[name]});
  await select('stt').waitFor();
  await toggle.click();
  await toggle.click();
  assert.equal(loads, 1);
  assert(await select('stt').locator('[value=d]').isDisabled());
  await select('stt').selectOption('b');
  await select('simple').selectOption('deep');
  await select('analysis').selectOption('cheap');
  const expected = {...settings, stt: 'b', simple: 'deep', analysis: 'cheap'};
  for (const [name, value] of Object.entries(settings)) {
    if (typeof value !== 'boolean') continue;
    const option = panel.getByRole('checkbox', {name: labels[name]});
    assert.equal(await option.isChecked(), value);
    await option.click();
    expected[name] = !value;
  }
  await panel.getByRole('button', {name: 'Zapisz ustawienia'}).click();
  await panel.getByText('Zapisano ustawienia.').waitFor();
  assert.deepEqual(saves, [expected]);
  const file = panel.locator('input[type=file]');
  const audio = {name: 'sample.webm', mimeType: 'audio/webm', buffer: Buffer.from([0, 1, 200, 255])};
  await file.setInputFiles(audio);
  const consent = panel.getByRole('checkbox', {name: /Zgadzam się/});
  const send = panel.getByRole('button', {name: 'Wyślij i porównaj'});
  assert(await panel.getByRole('checkbox', {name: /Offline/}).isDisabled());
  await panel.getByRole('checkbox', {name: /Alpha/}).check();
  await panel.getByRole('checkbox', {name: /Gamma/}).check();
  assert(await send.isDisabled());
  await consent.check();
  await file.setInputFiles({...audio, name: 'new.webm'});
  await panel.getByText('new.webm').waitFor();
  assert(!await consent.isChecked());
  await consent.check();
  assert.deepEqual(comparisons, []);
  await send.click();
  await panel.getByText(/Wynik x/).waitFor();
  assert.deepEqual(comparisons, [['POST', {models: ['a', 'c'], data: audio.buffer.toString('base64')}] ]);
  assert(await send.isDisabled());
  const result = await panel.innerText();
  for (const value of ['425 ms', '0,000123 USD', 'Limit zapytań']) assert(result.includes(value), value);
  for (const width of [320, 390, 768, 1280]) {
    await page.setViewportSize({width, height: 700});
    const overflow = await page.locator('html, .mat-mdc-tab-body-active, .mat-mdc-tab-body-active .mat-mdc-tab-body-content, app-models')
      .evaluateAll(nodes => nodes.map(n => n.scrollWidth - n.clientWidth));
    assert(overflow.every(n => n <= 1), `${width}: ${overflow}`);
  }
  assert.deepEqual(errors, []);
}

(async () => {
  const browser = await chromium.launch({executablePath: await binary.executablePath(), args: binary.args});
  try { await check(browser); console.log('Model checks passed'); }
  finally { await browser.close(); }
})();
