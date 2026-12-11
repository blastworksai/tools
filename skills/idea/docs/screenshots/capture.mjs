#!/usr/bin/env node
// Retake (from skills/idea): node docs/screenshots/capture.mjs --chrome /usr/bin/google-chrome
// SKILLS-167: retake the nine README screenshots in ONE headless run with the
// plant-watering demo (Full Plan Up Front selected; BMAD visible unselected).
// Based on tests/browser_flow_smoke.mjs: headless Chrome over CDP, real input
// events, read-only page-script evaluation. Private store + runtime root under
// a fresh temp folder; writes 01-capture.png .. 09-review-planning-prompt.png
// into this folder (or --shots <dir>) at the old pixel sizes.
//
// The terminal side answers every automatic step request, so each shot is taken
// after the page has settled: Method gets a searched_no_preference memory fill
// (the memory box reads "Learning your preference"), and Assess gets a full
// WSJF assessment fill plus a proposed-position fill (the banner reads "Your
// terminal is guiding this step" with "2 answers filled").
import {spawn, spawnSync} from 'node:child_process';
import {mkdtempSync, mkdirSync, rmSync, writeFileSync, readFileSync, existsSync, chmodSync} from 'node:fs';
import {tmpdir, userInfo} from 'node:os';
import {join, resolve, dirname} from 'node:path';
import {fileURLToPath} from 'node:url';

const HERE = dirname(fileURLToPath(import.meta.url));
const argv = process.argv.slice(2);
const opt = (name, fallback) => { const i = argv.indexOf('--' + name); return i >= 0 ? argv[i + 1] : fallback; };
const SHOTS = resolve(opt('shots', HERE));
const SKILL = resolve(HERE, '..', '..');
const PYTHON = opt('python', 'python3');
const HELPER = opt('helper', join(SKILL, 'idea/scripts/idea.py'));
const CHROME = opt('chrome', existsSync('/usr/bin/google-chrome') ? '/usr/bin/google-chrome' : '/usr/bin/chromium');

const TARGETS = [
  ['01-capture.png', 900], ['02-priorities.png', 900], ['03-methods.png', 1050],
  ['04-discovery.png', 1900], ['05-exploration.png', 3200], ['06-visualize.png', 1000],
  ['07-assess.png', 3100], ['08-review.png', 1000], ['09-review-planning-prompt.png', 1000],
];
const WIDTH = 1280;

const secrets = new Set();
const redact = value => {
  let text = typeof value === 'string' ? value : JSON.stringify(value);
  for (const secret of secrets) if (secret) text = text.split(secret).join('<redacted>');
  return text;
};
const sleep = ms => new Promise(r => setTimeout(r, ms));

let tmp = null, storeDir = null, runtimeRoot = null, chrome = null, cleaned = false;
function serviceProcesses() {
  if (!runtimeRoot) return [];
  const out = spawnSync('ps', ['-u', userInfo().username, '-o', 'pid=,args='], {encoding: 'utf8'}).stdout ?? '';
  return out.split('\n').filter(line => line.includes(runtimeRoot) && line.includes('idea_launch'))
    .map(line => Number(line.trim().split(/\s+/)[0])).filter(Number.isInteger);
}
function cleanup() {
  if (cleaned) return; cleaned = true;
  try { cdp?.close(); } catch {}
  try { if (chrome?.pid) process.kill(-chrome.pid, 'SIGKILL'); } catch {}
  try { chrome?.kill('SIGKILL'); } catch {}
  for (const pid of serviceProcesses()) { try { process.kill(pid, 'SIGTERM'); } catch {} }
  spawnSync('sleep', ['1']);
  for (const pid of serviceProcesses()) { try { process.kill(pid, 'SIGKILL'); } catch {} }
  for (const dir of [tmp, runtimeRoot]) { try { if (dir) rmSync(dir, {recursive: true, force: true}); } catch {} }
}
process.on('exit', cleanup);
for (const signal of ['SIGINT', 'SIGTERM', 'SIGHUP']) process.on(signal, () => { cleanup(); process.exit(130); });

function idea(args, {expectOk = true} = {}) {
  const result = spawnSync(PYTHON, [HELPER, '--store', storeDir, ...args], {encoding: 'utf8', timeout: 60000});
  let json = null; try { json = JSON.parse(result.stdout); } catch {}
  if (expectOk && (result.status !== 0 || json?.ok === false)) throw new Error('helper ' + args[0] + ' failed: ' + redact((result.stdout || result.stderr).slice(0, 300)));
  return {status: result.status, json};
}
const getJson = async (url, init = {}) => (await fetch(url, {signal: AbortSignal.timeout(10000), ...init})).json();

class Cdp {
  constructor(url) { this.id = 0; this.pending = new Map(); this.events = []; this.ws = new WebSocket(url); }
  open() {
    return new Promise((ok, bad) => {
      const timer = setTimeout(() => bad(new Error('cdp_ws_open_timeout')), 15000);
      this.ws.addEventListener('open', () => { clearTimeout(timer); ok(); });
      this.ws.addEventListener('error', () => { clearTimeout(timer); bad(new Error('cdp_ws_error')); });
      this.ws.addEventListener('message', ({data}) => {
        const msg = JSON.parse(data);
        if (msg.id && this.pending.has(msg.id)) {
          const {resolve: res, reject, method} = this.pending.get(msg.id); this.pending.delete(msg.id);
          msg.error ? reject(new Error('cdp_' + method + ': ' + msg.error.message)) : res(msg.result);
        } else if (msg.method) this.events.push(msg);
      });
    });
  }
  send(method, params = {}) {
    const id = ++this.id;
    return new Promise((res, reject) => {
      const timer = setTimeout(() => { this.pending.delete(id); reject(new Error('cdp_timeout ' + method)); }, 30000);
      this.pending.set(id, {method, resolve: v => { clearTimeout(timer); res(v); }, reject: e => { clearTimeout(timer); reject(e); }});
      this.ws.send(JSON.stringify({id, method, params}));
    });
  }
  close() { try { this.ws.close(); } catch {} }
}
let cdp = null;
const read = async expression => {
  const r = await cdp.send('Runtime.evaluate', {expression, returnByValue: true, awaitPromise: true});
  if (r.exceptionDetails) throw new Error('eval_failed: ' + expression.slice(0, 80));
  return r.result.value;
};
async function waitFor(expression, label, timeout = 20000) {
  const end = Date.now() + timeout; let last;
  while (Date.now() < end) { try { last = await read(expression); if (last) return last; } catch {} await sleep(150); }
  throw new Error('timeout waiting for ' + label);
}
async function center(selector) {
  // A page re-render between the DOM calls retires the node id; re-resolve it.
  for (let attempt = 0; ; attempt++) {
    try {
      const {root} = await cdp.send('DOM.getDocument', {depth: 0});
      const {nodeId} = await cdp.send('DOM.querySelector', {nodeId: root.nodeId, selector});
      if (!nodeId) throw new Error('missing element ' + selector);
      await read(`(document.querySelector(${JSON.stringify(selector)})?.scrollIntoView({block:'nearest',inline:'nearest'}),true)`);
      await sleep(40);
      const {model} = await cdp.send('DOM.getBoxModel', {nodeId});
      const q = model.content;
      return [(q[0] + q[2] + q[4] + q[6]) / 4, (q[1] + q[3] + q[5] + q[7]) / 4];
    } catch (error) {
      if (!/Could not find node/.test(error?.message ?? '') || attempt >= 4) throw error;
      await sleep(150);
    }
  }
}
async function click(selector) {
  await waitFor(`(()=>{const e=document.querySelector(${JSON.stringify(selector)});return !!e&&!e.disabled})()`, 'enabled ' + selector);
  const [x, y] = await center(selector);
  await cdp.send('Input.dispatchMouseEvent', {type: 'mouseMoved', x, y});
  await cdp.send('Input.dispatchMouseEvent', {type: 'mousePressed', x, y, button: 'left', clickCount: 1});
  await cdp.send('Input.dispatchMouseEvent', {type: 'mouseReleased', x, y, button: 'left', clickCount: 1});
  await sleep(80);
}
async function typeInto(selector, text) {
  await click(selector);
  await cdp.send('Input.insertText', {text});
  await sleep(60);
}
const setViewport = (width, height) => cdp.send('Emulation.setDeviceMetricsOverride', {width, height, deviceScaleFactor: 1, mobile: false});
async function shot(name, height, top = true, liftExpr = null) {
  await setViewport(WIDTH, height);
  await sleep(350);
  if (top) {
    await read(`(window.scrollTo(0,0),document.documentElement.scrollTop=0,document.body.scrollTop=0,document.querySelector('.panel-body')&&(document.querySelector('.panel-body').scrollTop=0),document.querySelector('.g-main')&&(document.querySelector('.g-main').scrollTop=0),document.getElementById('step-panel')?.scrollIntoView({block:'start'}),window.scrollTo(0,0),true)`);
  } else {
    await read(`(document.getElementById('review-prompt')?.scrollIntoView({block:'start'}),true)`);
  }
  if (liftExpr) {
    const lift = await read(liftExpr);
    if (lift > 0) await read(`(document.querySelector('.g-main')&&(document.querySelector('.g-main').scrollTop+=${Math.round(lift)}),true)`);
  }
  await sleep(250);
  const {data} = await cdp.send('Page.captureScreenshot', {format: 'png'});
  mkdirSync(SHOTS, {recursive: true});
  writeFileSync(join(SHOTS, name), Buffer.from(data, 'base64'));
  process.stderr.write('SHOT ' + name + ' ' + WIDTH + 'x' + height + '\n');
}
const currentStep = () => read(`document.querySelector('#compact-nav [aria-current="step"]')?.id?.replace('compact-','') ?? null`);
async function ensureStep(key) {
  if (await currentStep() !== key) await click('#compact-' + key);
  await waitFor(`document.querySelector('#compact-nav [aria-current="step"]')?.id==='compact-${key}'`, 'step ' + key);
}
async function settle(key) {
  await sleep(200);
  await waitFor(`!/^Sending/.test(document.getElementById('${key}-proposal-status')?.textContent ?? '')`, key + ' automatic request sent');
  await sleep(200);
}
async function accept(key, buttonId, okStates = ['saved']) {
  await waitFor(`(()=>{const e=document.getElementById(${JSON.stringify(buttonId)});return !!e&&!e.disabled})()`, 'enabled ' + buttonId);
  await click('#' + buttonId);
  await waitFor(`${JSON.stringify(okStates)}.includes(document.getElementById('compact-${key}')?.dataset.status)`, key + ' saved status');
}
// The terminal side polls the request the page sent on reaching the step; that
// delivery opens the conversation, so the banner flips from "Asking ..." to
// "Your terminal is guiding this step". Fill only afterwards (a fill needs a
// delivered request), then wait for the guided banner and the filled values.
async function conversationStarted(key) {
  await waitFor(`!!document.getElementById('${key}-proposal-status')||/Your terminal is guiding/.test(document.getElementById('${key}-conversation-status')?.textContent??'')`, key + ' conversation started');
}
async function guidedBanner(key, answers) {
  await waitFor(`/Your terminal is guiding/.test(document.getElementById('${key}-conversation-status')?.textContent??'')`, key + ' guided banner');
  await waitFor(`(document.getElementById('${key}-conversation-status')?.textContent??'').includes(${JSON.stringify(answers)})`, key + ' fills shown');
}
function agentFill(sid, event, fields) {
  const file = join(tmp, 'fill-' + event.operation + '-' + event.sequence + '.json');
  writeFileSync(file, JSON.stringify({request_id: event.request_id, session_id: event.session_id, idea_id: event.idea_id,
    accepted_revision: event.accepted_revision, draft_version: event.draft_version, operation: event.operation,
    source_digest: event.source_digest, fields}));
  const result = idea(['fill', '--session', sid, '--request', event.request_id, '--payload', file, '--runtime-root', runtimeRoot]).json;
  if (result?.ok !== true) throw new Error('fill for ' + event.operation + ' not acknowledged ok');
  return result.fill_sequence;
}
async function nextEvent(sid, ideaId, operation, cursor) {
  for (let attempt = 0; attempt < 8; attempt++) {
    const batch = idea(['events', '--session', sid, '--after', String(cursor.n), '--timeout', '5', '--runtime-root', runtimeRoot]).json;
    cursor.n = batch.sequence;
    const event = batch.events.find(item => item.idea_id === ideaId && item.operation === operation);
    if (event) return event;
  }
  throw new Error('the automatic ' + operation + ' request never reached the agent');
}

const IDEA_TEXT = 'A plant-watering reminder that texts me when the soil is dry. A small soil sensor on each pot, a tiny hub, and a text message saying which plant needs water.';
const DISCOVERY = {
  problem: 'I forget to water my houseplants, and I only notice when they are already drooping.',
  audience: 'Me, and other people with a handful of houseplants who travel or work long days.',
  workaround: 'A weekly calendar reminder to water everything, whether it needs it or not.',
  evidence: 'Three plants lost in the last year; the calendar reminder is dismissed most weeks.',
  kill_criteria: 'If a sensor cannot tell dry from damp soil reliably, or the texts become noise I mute.',
  challenges: [{challenge: 'A fixed watering schedule might already be good enough.', response: 'It over-waters some plants and misses others, so measuring the soil is the point.'}],
  prior_art: [{name: 'Generic soil-moisture sensor kits', link: 'https://example.com/soil-sensor-kits', does: 'Measure soil moisture and show a reading on a small display.', differs: 'They show a number but never message you when a plant needs water.', licence: 'Not stated'}],
  prior_art_none: false, prior_art_searched: '',
};
const EXPLORATION = {
  outcome: 'A text message arrives within an hour of a plant getting dry soil, naming the plant.',
  alternatives: [{route: 'Use a phone app with manual check-ins', reason: 'Simpler, but it is the same forgetting problem in a new place.'},
    {route: 'Buy a self-watering planter', reason: 'Solves watering, but not for the plants I already own.'}],
  assumptions: ['A cheap soil sensor stays accurate for months', 'Sending a text message is easy and cheap enough for a hobby project'],
  scope: 'capability', scope_reason: 'One working sensor-to-text path is a useful capability by itself, before any app or multi-plant dashboard.',
  next_slice: 'One sensor in one pot, read every hour, sending a text when the reading crosses a dry threshold.',
  learning: ['How often the soil really needs water', 'Whether the sensor reading drifts over weeks'],
  sketch: [{title: 'One pot, one sensor, one text', why_next: 'It proves the whole path end to end with the smallest hardware.', done_when: 'A text arrives when I let the pot dry out on purpose.', method: null},
    {title: 'Name each plant in the message', why_next: 'A reminder is only useful if it says which plant.', done_when: 'Three sensors send three different, correctly named texts.', method: null}],
};
// What the demo store remembers: nothing yet, honestly reported as no preference.
const MEMORY_RATIONALE = 'No earlier ideas in this demo store, so there is no method preference to report.';
const ASSESSMENT = {
  method: 'wsjf', version: 'v1',
  basis: 'Demo estimates from the saved answers; cohort: this demo store.',
  provenance: "Assistant estimate from the idea's own answers.",
  confidence: 'low', assumptions: [],
  inputs: {value: 5, time_criticality: 2, enablement: 2, effort: 3},
};

async function main() {
  // The packet in Review prints store paths, so the store lives where a normal
  // store reads: a private temp folder whose last parts are ideas/store.
  tmp = mkdtempSync(join(tmpdir(), 'plant-demo-'));
  storeDir = join(tmp, 'ideas', 'store');
  mkdirSync(storeDir, {recursive: true});
  runtimeRoot = join(tmp, 'ideas', 'rt');
  mkdirSync(runtimeRoot, {mode: 0o700}); chmodSync(runtimeRoot, 0o700);
  const workspace = '/tmp/plant-reminder';
  mkdirSync(workspace, {recursive: true});

  const opened = idea(['session-open', '--runtime-root', runtimeRoot]).json;
  secrets.add(opened.pairing_code); secrets.add(opened.binding_id); secrets.add(opened.session_id);
  const origin = opened.origin, agentSession = opened.session_id;
  process.stderr.write('service opened\n');

  const profile = join(tmp, 'chrome-profile');
  chrome = spawn(CHROME, ['--headless=new', '--remote-debugging-port=0', '--user-data-dir=' + profile, '--no-first-run',
    '--no-default-browser-check', '--disable-gpu', '--disable-extensions', 'about:blank'], {stdio: 'ignore', detached: true});
  const portFile = join(profile, 'DevToolsActivePort');
  const t0 = Date.now(); let port = null;
  while (Date.now() - t0 < 20000 && !port) { if (existsSync(portFile)) port = readFileSync(portFile, 'utf8').split('\n')[0]; else await sleep(100); }
  if (!port) throw new Error('chrome did not publish a debugging port');
  const version = await getJson(`http://127.0.0.1:${port}/json/version`);
  const rawTarget = await fetch(`http://127.0.0.1:${port}/json/new?about:blank`, {signal: AbortSignal.timeout(10000), method: 'PUT'});
  const rawText = await rawTarget.text();
  const target = rawText ? JSON.parse(rawText) : undefined;
  cdp = new Cdp(target.webSocketDebuggerUrl); await cdp.open();
  for (const domain of ['Page', 'Runtime', 'DOM']) await cdp.send(domain + '.enable');
  process.stderr.write('chrome ready\n');
  await setViewport(WIDTH, 900);
  await cdp.send('Page.navigate', {url: origin + '#pair=' + opened.pairing_code});
  await waitFor(`document.getElementById('save-status')?.textContent==='Saved state loaded'`, 'paired and loaded');
  const hash = await read('location.hash'), href = await read('location.href');
  if (hash !== '') throw new Error('location.hash not cleared after pairing');
  if (href.includes(opened.pairing_code)) throw new Error('href still contains the pairing code');

  const cursor = {n: 0};
  const ideaIdOf = async () => (await read(`document.getElementById('identity').title`)).match(/idea_[0-9a-f]{32}/)?.[0];

  await ensureStep('capture');
  await typeInto('#idea-text', IDEA_TEXT);
  await typeInto('#workspace-name', 'plant-reminder');
  await typeInto('#workspace-path', workspace);
  await click('#workspace-confirmed');
  await shot('01-capture.png', 900);
  await accept('capture', 'capture-accept');
  const demoId = await ideaIdOf();
  process.stderr.write('idea captured\n');

  await ensureStep('priorities');
  await click('#urgency-6'); await click('#importance-7');
  await shot('02-priorities.png', 900);
  await accept('priorities', 'priorities-accept');

  await ensureStep('method');
  await conversationStarted('method');
  const memEvent = await nextEvent(agentSession, demoId, 'method', cursor);
  agentFill(agentSession, memEvent, {memory: {status: 'searched_no_preference', sources: [], rationale: MEMORY_RATIONALE}});
  await guidedBanner('method', '1 answer filled');
  await waitFor(`document.querySelector('#method-memory p')?.textContent==='Learning your preference — a few more ideas.'`, 'memory line settled');
  await click('#method-choice-bounded-plan');
  const cards = await read(`[...document.querySelectorAll('#method-cards .method-card-name')].map(n => n.textContent)`);
  if (cards.join('|') !== 'Full Plan Up Front|BMAD (Roles and Stories)|Fixed Budget, Build what Fits|Experiment First') throw new Error('method cards wrong: ' + cards.join('|'));
  const pressed = await read(`document.querySelector('#method-cards [aria-pressed="true"]')?.id ?? null`);
  if (pressed !== 'method-choice-bounded-plan') throw new Error('Full Plan Up Front is not the selected card: ' + pressed);
  const bmadText = await read(`document.querySelector('#method-choice-bmad .method-card-commit')?.textContent ?? ''`);
  if (!/Best for big builds/.test(bmadText)) throw new Error('BMAD card text changed: ' + bmadText.slice(0, 120));
  await typeInto('#method-reason', 'I understand the whole build: one sensor, one hub, one text.');
  await read(`(document.activeElement?.blur?.(),true)`);
  // The taller method cards push the reason helper line under the sticky step
  // footer; lift the panel just enough to clear it, keeping the 1280x1050 frame.
  await shot('03-methods.png', 1050, true, `(() => { const helper = [...document.querySelectorAll('p.help')].find(e => /understand the choice/.test(e.textContent));
    const foot = document.querySelector('.panel-foot');
    if (!helper || !foot) return 0;
    const need = helper.getBoundingClientRect().bottom + 8 - foot.getBoundingClientRect().top; return need > 0 ? need : 0; })()`);
  await accept('method', 'method-accept');

  await ensureStep('discovery');
  await waitFor(`!!document.getElementById('discovery-proposal-status')||/Your terminal is/.test(document.getElementById('discovery-conversation-status')?.textContent??'')`, 'discovery conversation started');
  const dEvent = await nextEvent(agentSession, demoId, 'discovery', cursor);
  agentFill(agentSession, dEvent, {problem: DISCOVERY.problem});
  await waitFor(`document.getElementById('discovery-problem')?.value===${JSON.stringify(DISCOVERY.problem)}`, 'discovery problem shown');
  agentFill(agentSession, dEvent, {audience: DISCOVERY.audience, workaround: DISCOVERY.workaround, evidence: DISCOVERY.evidence,
    kill_criteria: DISCOVERY.kill_criteria, challenges: DISCOVERY.challenges, prior_art: DISCOVERY.prior_art,
    prior_art_none: false, prior_art_searched: ''});
  await waitFor(`document.getElementById('discovery-prior-art-0-name')?.value===${JSON.stringify(DISCOVERY.prior_art[0].name)}`, 'discovery prior art shown');
  await shot('04-discovery.png', 1900);
  await accept('discovery', 'discovery-accept');

  await ensureStep('exploration');
  await waitFor(`!!document.getElementById('exploration-proposal-status')||/Your terminal is/.test(document.getElementById('exploration-conversation-status')?.textContent??'')`, 'exploration conversation started');
  const xEvent = await nextEvent(agentSession, demoId, 'exploration', cursor);
  agentFill(agentSession, xEvent, {outcome: EXPLORATION.outcome});
  await waitFor(`document.getElementById('exploration-outcome')?.value===${JSON.stringify(EXPLORATION.outcome)}`, 'exploration outcome shown');
  agentFill(agentSession, xEvent, {scope: 'capability', scope_reason: EXPLORATION.scope_reason});
  await waitFor(`document.getElementById('exploration-scope-reason')?.value===${JSON.stringify(EXPLORATION.scope_reason)}`, 'exploration scope shown');
  agentFill(agentSession, xEvent, {alternatives: EXPLORATION.alternatives, assumptions: EXPLORATION.assumptions, learning: EXPLORATION.learning});
  await waitFor(`document.getElementById('exploration-alternative-1-route')?.value===${JSON.stringify(EXPLORATION.alternatives[1].route)}`, 'exploration alternatives shown');
  agentFill(agentSession, xEvent, {next_slice: EXPLORATION.next_slice, sketch: EXPLORATION.sketch});
  await waitFor(`document.querySelectorAll('#exploration-sketch .sketch-card').length===2`, 'exploration sketch shown');
  const banner = await read(`document.getElementById('step-body')?.textContent ?? ''`);
  if (!/Full Plan Up Front/.test(banner)) throw new Error('exploration banner does not name Full Plan Up Front');
  await shot('05-exploration.png', 3200);
  await accept('exploration', 'exploration-accept');

  await ensureStep('visualize');
  await click('#visualize-skipped');
  await waitFor(`['skipped'].includes(document.getElementById('compact-visualize')?.dataset.status)`, 'visualize skipped');
  // Saving auto-advances to Assess; come back so the shot shows the Visualize panel.
  await sleep(1500);
  let back = false;
  for (let i = 0; i < 5 && !back; i++) {
    await click('#compact-visualize');
    try {
      await waitFor(`document.querySelector('#compact-nav [aria-current="step"]')?.id==='compact-visualize'`, 'step visualize', 4000);
      back = true;
    } catch {}
  }
  if (!back) throw new Error('could not navigate back to the skipped Visualize step');
  await sleep(200);
  await shot('06-visualize.png', 1000);
  try { await accept('visualize', 'visualize-accept', ['saved', 'skipped']); } catch {}

  // The terminal fills the whole WSJF assessment and the proposed position (2
  // answers, as in the demo); the human's own place decision follows the fill.
  await ensureStep('assess');
  await conversationStarted('assess');
  const asEvent = await nextEvent(agentSession, demoId, 'assessment', cursor);
  agentFill(agentSession, asEvent, {assessment: ASSESSMENT, proposed_position: 1});
  await guidedBanner('assess', '2 answers filled');
  await waitFor(`document.querySelector('#assess-method-wsjf')?.getAttribute('aria-pressed')==='true'`, 'assess method shown');
  await waitFor(`(document.getElementById('assess-proposed-position')?.textContent??'').includes('AI proposed position: 1')`, 'assess position shown');
  await waitFor(`(document.getElementById('assess-score-status')?.textContent??'').includes('Score: 3 = (5 + 2 + 2) / 3')`, 'assess score shown');
  await shot('07-assess.png', 3100);
  await accept('assess', 'assess-accept');

  await ensureStep('review');
  await click('#review-generate');
  await waitFor(`!!document.getElementById('review-prompt')`, 'generated prompt');
  const summary = await read(`document.getElementById('review-summary').textContent`);
  if (!/Full Plan Up Front/.test(summary)) throw new Error('review summary does not show Full Plan Up Front');
  if (/Vertical Slicing/.test(summary)) throw new Error('review summary still names the retired method');
  await shot('08-review.png', 1000);
  await shot('09-review-planning-prompt.png', 1000, false);
  process.stderr.write('all nine shots written\n');
}

main().then(() => process.exit(0), error => { process.stderr.write('FAIL ' + redact(String(error?.message ?? error)) + '\n'); process.exit(1); });
