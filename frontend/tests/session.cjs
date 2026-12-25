// Run from frontend after build:prod with playwright and @sparticuz/chromium on NODE_PATH.
const assert = require('node:assert/strict');
const { chromium } = require('playwright');
const {default: chromiumBinary} = require('@sparticuz/chromium');

async function check(browser) {
  const page = await browser.newPage({ isMobile: true, hasTouch: true, serviceWorkers: 'block',
    viewport: { width: 320, height: 700 } });
  page.setDefaultTimeout(15000);
  const calls = [], errors = [];
  let user = null;
  let saved, expired = false;
  const billing = {price_grosz: 1234, paid_grosz: 0, balance_grosz: 1234, period_start: '2026-01-01', period_end: '2026-01-31'};
  const costs = {total_cost_usd: 0.1234, total_calls: 27, total_input_tokens: 144, total_output_tokens: 78};
  page.on('pageerror', e => errors.push(e.message));
  await page.addInitScript(() => {
    window.microphone = false;
    navigator.mediaDevices.getUserMedia = async () => { window.microphone = true; throw Error('mic'); };
  });
  let connection;
  await page.routeWebSocket('**/ws', ws => { connection = ws; calls.push('ws'); });
  await page.route('**/*', route => {
    const request = route.request();
    const { origin, pathname } = new URL(request.url());
    if (origin !== 'https://test.local') return route.abort();
    if (!pathname.startsWith('/api/')) return route.fulfill({ path: 'dist/speak-for-notes/browser' + (pathname === '/' ? '/index.html' : pathname) });
    if (request.headers()['ngsw-bypass'] !== 'true') errors.push('cached: ' + pathname);
    calls.push(request.method() + ' ' + pathname);
    const reply = (json, status = 200) => route.fulfill({json, status});
    if (pathname === '/api/auth/me') return reply(user, user ? 200 : 401);
    if (pathname === '/api/auth/logout') { user = null; return reply({}); }
    if (pathname.startsWith('/api/auth/')) {
      const body = request.postDataJSON();
      if (body.password === 'bad-password') return reply({}, 401);
      if (pathname.endsWith('/activate') && body.code !== 'test-code') return reply({}, 403);
      user = {id: 1, email: body.email, is_admin: pathname.endsWith('/activate')};
      return reply(user);
    }
    if (pathname === '/api/costs') return reply({...costs, recent: [], by_agent: {}});
    if (pathname === '/api/calendar') return reply([]);
    if (pathname === '/api/admin/users') {
      if (expired) { user = null; return reply({}, 401); }
      return reply([{...user, email: 'a'.repeat(60) + '@example.org', billing, costs}]);
    }
    if (pathname === '/api/admin/users/1/billing' && request.method() === 'PUT') {
      saved = request.postDataJSON();
      Object.assign(billing, saved, {balance_grosz: saved.price_grosz - saved.paid_grosz});
      return reply({});
    }
    return reply({});
  });
  const button = name => page.getByRole('button', {name, exact: true});
  const submit = async name => {
    await page.locator('input[type=email]').fill('user@example.org');
    await page.locator('input[type=password]').fill('private-passphrase');
    await button(name).click();
    await page.locator('app-voice-recorder').waitFor();
  };
  await page.goto('https://test.local');
  await button('Zaloguj się').waitFor();
  assert.deepEqual(calls, ['GET /api/auth/me']);
  await page.locator('input[type=email]').fill('user@example.org');
  await page.locator('input[type=password]').fill('bad-password');
  await button('Zaloguj się').click();
  await page.getByRole('alert').waitFor();
  assert.equal(await page.evaluate(() => window.microphone), false);
  assert.deepEqual(calls, ['GET /api/auth/me', 'POST /api/auth/login']);
  await submit('Zaloguj się');
  assert.equal(await page.getByRole('tab').count(), 3);
  await page.locator('.connection.online').waitFor({state: 'attached'});
  connection.send(JSON.stringify({type: 'result', response_text: 'Test lektora',
    audio_pending: true, timings: {transcribe_audio: 900, classify_intent: 250}}));
  await page.locator('.heard').getByText('Test lektora', {exact: true}).waitFor();
  await page.locator('app-conversation').getByText('Test lektora', {exact: true}).waitFor();
  connection.send(JSON.stringify({type: 'speech', audio: null, timings: {text_to_speech: 1250}}));
  await page.locator('.conversation-panel details').click();
  await page.getByText(/Lektor: 1,25 s/).waitFor();
  assert.equal(await page.locator('.entry').count(), 1);
  connection.send(JSON.stringify({type: 'result', response_text: 'Test zapisu',
    intent: 'save_note', saved_id: 'a123', audio_pending: true}));
  await page.getByText('Zapisano notatkę', {exact: true}).waitFor();
  connection.send(JSON.stringify({type: 'speech', audio: null}));
  assert.equal(await page.locator('.entry').count(), 2);
  await page.reload();
  await button('Wyloguj').click();
  await button('Zaloguj się').waitFor();
  assert.deepEqual(calls.slice(-2), ['POST /api/auth/logout', 'GET /api/auth/me']);
  await button('Rejestracja').click();
  await submit('Załóż konto');
  assert(calls.includes('POST /api/auth/register'));
  assert(calls.includes('ws'));
  assert(!calls.some(c => c.includes('/admin/')));
  await button('Wyloguj').click();
  await button('Aktywacja').click();
  await page.locator('[name=code]').fill('test-code');
  await submit('Aktywuj konto');
  await page.getByRole('tab', {name: /Admin/}).click();
  await page.getByText(/0,1234 USD/).waitFor();
  await button('Edytuj abonament').click();
  for (const width of [320, 360, 390, 768, 1280]) {
    await page.setViewportSize({width, height: 700});
    await page.waitForTimeout(300);
    const overflow = await page.evaluate(() => [document.documentElement, ...document.querySelectorAll('.mat-mdc-tab-body-active, .mat-mdc-tab-body-active .mat-mdc-tab-body-content')].map(e => e.scrollWidth - e.clientWidth));
    assert(overflow.every(n => n <= 1), `${width}: ${overflow}`);
  }
  await page.getByLabel('Cena (PLN)').fill('29,99');
  await page.getByLabel('Wpłacono (PLN)').fill('30.01');
  await button('Zapisz').click();
  await page.getByText(/Nadpłata: 0,02/).waitFor();
  assert.deepEqual(saved, {price_grosz: 2999, paid_grosz: 3001, period_start: '2026-01-01', period_end: '2026-01-31'});
  expired = true;
  await button('Odśwież listę').click();
  await button('Zaloguj się').waitFor();
  assert.deepEqual(errors, []);
}

(async () => {
  const browser = await chromium.launch({executablePath: await chromiumBinary.executablePath(), args: chromiumBinary.args});
  try { await check(browser); console.log('Session checks passed'); }
  finally { await browser.close(); }
})();
