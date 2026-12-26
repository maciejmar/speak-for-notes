// Run like tests/session.cjs after npm run build:prod.
const assert = require('node:assert/strict');
const { chromium } = require('playwright');
const { default: binary } = require('@sparticuz/chromium');

async function check(browser) {
  const page = await browser.newPage({ serviceWorkers: 'block', viewport: { width: 360, height: 700 } });
  page.setDefaultTimeout(5000);
  const messages = [], errors = [];
  page.on('pageerror', e => errors.push(e.message));
  let socket;
  await page.routeWebSocket('**/ws', ws => {
    socket = ws;
    ws.onMessage(data => messages.push(typeof data === 'string' ? JSON.parse(data) : data));
  });
  await page.route('**/*', route => {
    const { origin, pathname } = new URL(route.request().url());
    if (origin !== 'https://test.local') return route.abort();
    if (pathname === '/api/auth/me') return route.fulfill({ json: { id: 1, email: 'test@example.org', is_admin: false } });
    if (pathname === '/api/vocabulary') return route.fulfill({json:{terms:['Planimetria']}});
    if (pathname === '/api/voice-settings') return route.fulfill({json:{server_audio:true}});
    if (pathname === '/api/calendar') return route.fulfill({json:[{id:'e', date:'2026-03-10', title:'Wizyta testowa'},
      {id:'t', date:'2026-03-10', title:'Telefon', time:'09:15', is_task:true}]});
    if (pathname === '/api/notes') return route.fulfill({json:{
      task:[{id:'n', created_at:'2026-03-10T12:00', content:'Zadanie testowe'}],
      thought:[{id:'m', created_at:'2026-03-10T12:10', content:'Myśl testowa'}],
    }});
    if (pathname.startsWith('/api/')) return route.fulfill({ json: [] });
    return route.fulfill({ path: 'dist/speak-for-notes/browser' + (pathname === '/' ? '/index.html' : pathname) });
  });
  await page.addInitScript(() => {
    localStorage.setItem('notebook.quickPause', 'true');
    window.sessions = [];
    window.MediaRecorder = class extends MediaRecorder {
      start(timeslice) {
        super.start(timeslice);
        window.timeslice = timeslice;
        // Silent Opus can be smaller than the application's minimum upload size.
        for (const byte of [1, 2]) {
          const data = new Blob([new Uint8Array(600).fill(byte)]);
          this.dispatchEvent(new BlobEvent('dataavailable', { data }));
        }
      }
    };
    window.SpeechRecognition = class {
      start(track) {
        this.track = track;
        sessions.push(this);
        if (window.failPreview && track) throw Error('busy');
      }
      abort() { this.aborted = true; }
      say(transcript, isFinal = false) { this.onresult({ results: [{ 0: { transcript }, isFinal }] }); }
    };
    // Real MediaRecorder with a silent synthetic track and controlled VAD samples.
    navigator.mediaDevices.getUserMedia = async () => {
      window.sourceContext ??= new AudioContext();
      window.stream = sourceContext.createMediaStreamDestination().stream;
      return stream;
    };
    AnalyserNode.prototype.getFloatTimeDomainData = data => data.fill(window.quiet ? 0 : 0.1);
  });
  await page.goto('https://test.local');
  const pause = page.locator('.pause-choice select');
  assert.equal(await pause.inputValue(), '1200');
  assert.deepEqual(await pause.locator('option').evaluateAll(opts => opts.map(o => o.value)), ['700', '1200', '2000']);
  await pause.selectOption('700');
  await page.reload();
  assert.equal(await pause.inputValue(), '700');
  const toggle = page.getByLabel('Podgląd na żywo');
  const mic = page.locator('.mic-btn');
  const send = page.locator('app-voice-recorder button').filter({ hasText: 'Wyślij' });
  const preview = page.locator('.live-preview');
  const wake = async () => {
    await page.waitForFunction(() => sessions.length && !sessions.at(-1).aborted && !sessions.at(-1).track);
    await page.evaluate(() => sessions.at(-1).say('Notatnik, zapisz', true));
    await send.waitFor();
    await page.locator('.recording .record-wave').waitFor();
  };
  assert.equal(await toggle.isChecked(), false);
  await page.getByText('Mój słownik', {exact:true}).click();
  await page.waitForFunction(() => document.querySelector('.vocabulary textarea')?.value === 'Planimetria');
  await page.getByText('Mój słownik', {exact:true}).click();
  await mic.click();
  await wake();
  assert.equal(await page.evaluate(() => sessions.length), 1);
  await mic.click();
  await send.waitFor({ state: 'hidden' });
  await toggle.check();
  await page.getByLabel('Lektor', { exact: true }).uncheck();
  await mic.click();
  await wake();
  await page.evaluate(() => {
    window.first = sessions.at(-1);
    first.say('wersja wstępna');
  });
  await preview.getByText(/wersja wstępna/).waitFor();
  await page.evaluate(() => first.say('Notatnik, usuń ' + 'x'.repeat(250), true));
  await preview.getByText(/Notatnik, usuń/).waitFor();
  assert(!(await preview.innerText()).includes('wstępna'));
  assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  assert.deepEqual(messages, []);
  assert.equal(await page.evaluate(() => timeslice), 100);
  await page.waitForTimeout(300);
  await page.evaluate(() => { window.quiet = true; });
  await send.waitFor({ state: 'hidden', timeout: 1600 });
  assert(await page.evaluate(() => first.aborted && first.track.readyState === 'ended'));
  assert.equal(await preview.count(), 0);
  await page.evaluate(() => first.say('spóźnione'));
  await page.waitForFunction(() => document.querySelector('.mic-btn').disabled);
  assert.equal(messages.length, 1);
  const [message] = messages;
  let audio;
  if (Buffer.isBuffer(message)) {
    assert.equal(message[0], 0); // save, speak=false
    audio = message.subarray(1);
  } else {
    assert.equal(message.type, 'audio');
    assert.equal(message.speak, false);
    assert.equal(message.wake_word, 'save');
    assert(Object.keys(message).every(key => ['data', 'speak', 'split_audio', 'type', 'wake_word'].includes(key)));
    audio = Buffer.from(message.data, 'base64');
  }
  assert.deepEqual(audio.subarray(0, 1200), Buffer.concat([Buffer.alloc(600, 1), Buffer.alloc(600, 2)]));
  socket.send(JSON.stringify({ type: 'status', transcription: 'Wynik serwera', message: 'Analizuję…' }));
  await page.getByText('Wynik serwera', { exact: false }).first().waitFor();
  await page.locator('app-voice-recorder h2', { hasText: 'Analizuję…' }).waitFor();
  assert.equal(await page.locator('app-voice-recorder p').count(), 0);
  socket.send(JSON.stringify({ type: 'result', message: 'OK', audio_pending: true }));
  await page.locator('app-voice-recorder h2', { hasText: 'Lektor…' }).waitFor();
  assert(await mic.isDisabled());
  assert.equal(await page.locator('app-voice-recorder p').count(), 0);
  socket.send(JSON.stringify({ type: 'speech' }));
  await page.evaluate(() => { window.quiet = false; });
  await wake();
  await page.evaluate(() => {
    first.say('stare');
    sessions.at(-1).say('nowe');
    sessions.at(-1).onerror({ error: 'network' });
  });
  await preview.waitFor({ state: 'hidden' });
  assert(await page.evaluate(() => sessions.at(-1).aborted && stream.active));
  assert(await send.isVisible());
  await mic.click();
  await send.waitFor({ state: 'hidden' });
  await page.evaluate(() => { window.failPreview = true; });
  await mic.click();
  await wake();
  assert(await page.evaluate(() => sessions.at(-1).aborted && stream.active));
  await mic.click();
  await send.waitFor({ state: 'hidden' });
  assert.equal(messages.length, 1);
  assert.deepEqual(errors, []);
  await mic.click();
  await page.waitForFunction(() => !sessions.at(-1).aborted && !sessions.at(-1).track);
  await page.evaluate(() => sessions.at(-1).say('Notatnik, zapisz'));
  await page.waitForTimeout(100);
  assert.equal(await send.count(), 0);
  await page.evaluate(() => sessions.at(-1).say('Notatnik, zapisz Kupić kawę', true));
  await page.locator('.heard').filter({hasText:'Kupić kawę'}).waitFor();
  assert.equal(messages.at(-1).text, 'Kupić kawę');
  assert.equal(messages.at(-1).wake_word, 'save');
  socket.send(JSON.stringify({type:'result',intent:'save_note',saved_id:'1',transcription:'Kupić kawę',response_text:'Zapisano.'}));
  await page.waitForFunction(() => !sessions.at(-1).aborted && !sessions.at(-1).track);
  await page.evaluate(() => sessions.at(-1).say('Notatnik, powiedz, znajdż kawę', true));
  await page.locator('.heard').filter({hasText:'znajdż kawę'}).waitFor();
  assert.equal(messages.at(-1).text, 'znajdż kawę');
  socket.send(JSON.stringify({type:'result',transcription:'znajdż kawę',open_view:'notes',search_query:'kawę',search_results:'Kupić kawę',response_text:'Znaleziono: Kupić kawę'}));
  await page.locator('.rag-results').filter({hasText:'Kupić kawę'}).waitFor();
  assert.equal(await page.locator('.search-field input').inputValue(), 'kawę');
  await page.waitForFunction(() => !sessions.at(-1).aborted && !sessions.at(-1).track);
  await page.evaluate(() => sessions.at(-1).say('Notatnik, otwórz kalendarz'));
  await page.waitForTimeout(100);
  assert(await page.evaluate(() => !sessions.at(-1).aborted), 'interim must not discard filter');
  await page.evaluate(() => sessions.at(-1).say('Notatnik, otwórz kalendarz na zakładce Wydarzenia', true));
  await page.locator('.heard').filter({hasText:'na zakładce Wydarzenia'}).waitFor();
  assert.equal(messages.at(-1).text, 'otwórz kalendarz na zakładce Wydarzenia');
  await page.setViewportSize({width:320,height:640});
  for (const [kind,label] of [['event','Wydarzenia'],['task','Zadania'],['note','Notatki'],['all','Wszystko']]) {
    socket.send(JSON.stringify({type:'result',open_view:'calendar',view_filter:kind}));
    const calendar = page.locator('app-calendar-view');
    await calendar.locator('.mat-button-toggle-checked').filter({hasText:label}).waitFor();
    await calendar.getByText('Wizyta testowa').waitFor({state:['note','task'].includes(kind)?'hidden':'visible'});
    await calendar.getByText('Myśl testowa').waitFor({state:['event','task'].includes(kind)?'hidden':'visible'});
    await calendar.getByText('Zadanie testowe').waitFor({state:kind==='event'?'hidden':'visible'});
    assert((await calendar.locator('.cal-filter').boundingBox()).y < 600);
  }
  const cal = page.locator('app-calendar-view');
  await cal.getByText('Zadania', {exact:true}).first().click();
  await cal.getByText('Myśl testowa').waitFor({state:'hidden'});
  assert.equal(await cal.getByText('Zadanie testowe').count(), 1);
  await cal.locator('.day-header').first().click();
  await cal.locator('.hour-row').first().waitFor({timeout:3000});
  assert.equal(await cal.locator('.hour-row').count(),24);
  await cal.locator('.hour-row').nth(9).getByText('Telefon').waitFor();
  await cal.locator('.untimed').getByText('Zadanie testowe').waitFor();
  await cal.getByLabel('Następny dzień').click();
  await cal.getByText('Telefon').waitFor({state:'hidden'});
  socket.send(JSON.stringify({type:'result',open_view:'calendar',view_date:'2026-03-10',view_filter:'all'}));
  await cal.locator('.untimed').getByText('Wizyta testowa').waitFor();
  await cal.locator('.hour-row').nth(12).getByText('Myśl testowa').waitFor();
  assert(await page.evaluate(() => [document.documentElement, document.querySelector('.mat-mdc-tab-body-active .mat-mdc-tab-body-content'),document.querySelector('.cal-filter')].every(e=>e.scrollWidth<=e.clientWidth)));
  socket.send(JSON.stringify({type:'result',open_view:'notes',view_filter:'task'}));
  await page.locator('.active-chip').filter({hasText:'Zadania'}).waitFor();
  assert.equal(await page.locator('.search-field input').inputValue(), '');
  socket.send(JSON.stringify({type:'result',ui_action:'dark'}));
  await page.waitForFunction(() => document.documentElement.classList.contains('dark'));
  socket.send(JSON.stringify({type:'result',ui_action:'pause_1200'}));
  await page.waitForFunction(() => document.querySelector('.pause-choice select').value === '1200');
  await page.setViewportSize({width:320,height:640});
  await page.getByLabel('Lektor', {exact:true}).check();
  await page.waitForFunction(() => !sessions.at(-1).aborted && !sessions.at(-1).track);
  await page.evaluate(() => {
    window.spoken = [];
    speechSynthesis.speak = u => { spoken.push(u.text); u.onend(); };
    sessions.at(-1).say('Notatnik, znajdź kawę', true);
  });
  await page.locator('.heard').filter({hasText:'znajdź kawę'}).waitFor();
  socket.send(JSON.stringify({type:'result',open_view:'notes',search_query:'kawę',search_results:'Kupić kawę '+ 'x'.repeat(250),speech_text:'Szukam: kawę. Kupić kawę',audio_pending:true}));
  socket.send(JSON.stringify({type:'speech',audio:null}));
  await page.waitForFunction(() => window.spoken?.length && !sessions.at(-1).aborted);
  assert.deepEqual(await page.evaluate(() => spoken), ['Szukam: kawę. Kupić kawę']);
  assert(await page.evaluate(() => [document.documentElement, document.querySelector('.mat-mdc-tab-body-active .mat-mdc-tab-body-content')].every(e=>e.scrollWidth<=e.clientWidth)));
  await page.evaluate(() => { window.quiet = true; sessions.at(-1).say('Notatnik, powiedz', true); });
  await page.waitForTimeout(2400);
  const wave = await page.locator('.record-wave').boundingBox();
  assert(wave && wave.y >= 0 && wave.y + wave.height < 640, 'recording visible after search and initial silence');
  const posts = [];
  await page.route('**/api/voice', route => {
    posts.push(route.request().postDataJSON());
    return route.fulfill({ json: {type:'result', response_text:'Odpowiedź przez HTTPS'} });
  });
  await socket.close();
  await page.locator('.connection:not(.online)').waitFor({state:'attached'});
  await send.click();
  await page.waitForTimeout(350);
  assert.equal(posts.length, 1, await page.locator('.heard').innerText());
  assert(posts[0].data && posts[0].wake_word === 'respond');
  await page.waitForFunction(() => !sessions.at(-1).aborted && !sessions.at(-1).track);
  await page.evaluate(() => sessions.at(-1).say('Notatnik, zapisz Kupić kawę', true));
  await page.waitForTimeout(350);
  assert.equal(posts.length, 2);
  assert.equal(posts[1].text, 'Kupić kawę');
  await page.locator('.heard').filter({hasText:'Odpowiedź przez HTTPS'}).waitFor();
  await page.getByRole('button',{name:'Dyktuj notatkę'}).click();
  await send.waitFor();
  await send.click();
  await page.waitForTimeout(350);
  assert.equal(posts[2].wake_word, 'save');
  assert(posts[2].data);
  assert.deepEqual(errors, []);
}

(async () => {
  const browser = await chromium.launch({ executablePath: await binary.executablePath(), args: binary.args });
  try { await check(browser); console.log('Voice preview checks passed'); }
  finally { await browser.close(); }
})();
