const assert = require('node:assert/strict');
const { chromium } = require('playwright');
const { default: binary } = require('@sparticuz/chromium');

async function check(browser, width) {
  const page = await browser.newPage({viewport:{width,height:700}, hasTouch:true, isMobile:true, serviceWorkers:'block'});
  page.setDefaultTimeout(5000);
  const errors = [], events = [], removed = [];
  const notes = ['A','B'].map(id => ({id,content:'Test '+id,created_at:'2028-02-29T12:15:00',category:'general'}));
  page.on('pageerror', e => errors.push(e.message));
  await page.routeWebSocket('**/ws', () => {});
  await page.route('**/*', route => {
    const req = route.request();
    const {origin,pathname} = new URL(req.url());
    if (origin !== 'https://test.local') return route.abort();
    if (!pathname.startsWith('/api/')) return route.fulfill({path:'dist/speak-for-notes/browser'+(pathname==='/'?'/index.html':pathname)});
    const reply = json => route.fulfill({json});
    if (pathname==='/api/auth/me') return reply({id:1,email:'test@example.org',is_admin:false});
    if (pathname==='/api/notes') return reply({general:notes.filter(n=>!removed.includes(n.id))});
    if (req.method()==='DELETE') { removed.push(pathname.split('/').pop()); return reply({}); }
    if (pathname==='/api/calendar') {
      if (req.method()==='POST') { events.push({...req.postDataJSON(),id:'e'}); return reply({}); }
      return reply(events);
    }
    return reply([]);
  });
  await page.goto('https://test.local');
  const del = name => page.locator('mat-card').filter({hasText:name}).getByRole('button',{name:/Usuń/});
  page.once('dialog',d=>d.dismiss());
  await del('Test A').tap();
  assert.deepEqual(removed,[]);
  page.on('dialog',d=>d.accept());
  await del('Test A').tap();
  await page.getByText('Test A',{exact:true}).waitFor({state:'hidden'});
  await page.getByRole('tab',{name:/Kalendarz/}).click();
  await del('Test B').click();
  await page.getByText('Test B',{exact:true}).waitFor({state:'hidden'});
  assert.deepEqual(removed,['A','B']);
  await page.getByRole('button',{name:/Dodaj wydarzenie/}).tap();
  const dialog = page.getByRole('dialog');
  await dialog.getByLabel('Tytuł').fill('Kino');
  await dialog.getByLabel('Data').fill('2028-02-29');
  await dialog.getByLabel('Godzina').fill('18:15');
  assert(await dialog.evaluate(el=>el.scrollWidth<=el.clientWidth));
  await dialog.getByText('Zapisz').tap();
  await page.locator('.hour-row').nth(18).getByText('Kino').waitFor();
  await page.locator('.hour-row').nth(9).getByRole('button').tap();
  assert.equal(await dialog.getByLabel('Godzina').inputValue(),'09:00');
  assert.equal(await dialog.getByLabel('Data').inputValue(),'2028-02-29');
  await dialog.getByText('Anuluj').click();
  assert.equal(events.length,1);
  assert.deepEqual(errors,[]);
  await page.close();
}
(async()=>{
  const browser=await chromium.launch({executablePath:await binary.executablePath(),args:binary.args});
  try { for(const w of [320,390,1280]) { await check(browser,w); console.log('Manual controls OK',w); } }
  finally {await browser.close();}
})();
