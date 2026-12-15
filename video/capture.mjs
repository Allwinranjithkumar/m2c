// Drives a headless Edge (or Chrome) over the DevTools protocol and saves screenshots of every page of the
// running m2c app into video/build/shots. Usage: node capture.mjs [baseUrl]
import { spawn } from 'node:child_process'
import { mkdirSync, writeFileSync, existsSync } from 'node:fs'
import { join, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'
import { tmpdir } from 'node:os'

const here = dirname(fileURLToPath(import.meta.url))
const BASE = process.argv[2] ?? 'http://127.0.0.1:8000'
const OUT = join(here, 'build', 'shots')
mkdirSync(OUT, { recursive: true })
const W = 1440, H = 900, SCALE = 1.25
const browsers = [
  'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
  'C:/Program Files/Google/Chrome/Application/chrome.exe',
]
const exe = browsers.find(existsSync)
const port = 9333
const profile = join(tmpdir(), 'm2c-capture-profile')
const proc = spawn(exe, [`--headless=new`, `--remote-debugging-port=${port}`, `--user-data-dir=${profile}`, '--no-first-run', '--disable-extensions', `--window-size=${W},${H}`, 'about:blank'], { stdio: 'ignore' })
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))

let ws, seq = 0
const pending = new Map()
async function connect() {
  for (let i = 0; i < 50; i++) {
    try {
      const list = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json()
      const page = list.find((t) => t.type === 'page')
      if (page) return page.webSocketDebuggerUrl
    } catch { /* not up yet */ }
    await sleep(200)
  }
  throw new Error('browser did not start')
}
function send(method, params = {}) {
  const id = ++seq
  ws.send(JSON.stringify({ id, method, params }))
  return new Promise((res, rej) => pending.set(id, { res, rej, method }))
}
async function js(expr) {
  const r = await send('Runtime.evaluate', { expression: expr, awaitPromise: true, returnByValue: true })
  if (r.exceptionDetails) throw new Error(`${expr}: ${r.exceptionDetails.exception?.description ?? r.exceptionDetails.text}`)
  return r.result.value
}
async function waitFor(expr, timeout = 20000) {
  const t0 = Date.now()
  while (Date.now() - t0 < timeout) {
    if (await js(`!!(${expr})`)) return
    await sleep(150)
  }
  throw new Error(`timeout waiting for ${expr}`)
}
async function metrics(h) {
  await send('Emulation.setDeviceMetricsOverride', { width: W, height: h, deviceScaleFactor: SCALE, mobile: false })
}
async function goto(path, ready) {
  await send('Page.navigate', { url: BASE + path })
  await sleep(400)
  await waitFor(`document.readyState === 'complete'`)
  if (ready) await waitFor(ready, 60000)
  await sleep(700)
}
// full: grow the viewport to the height of the scrolling main area so the whole page is in one image
async function shot(name, { full = true, max = 5200 } = {}) {
  let h = H
  if (full) {
    const sh = await js(`(() => { const m = document.querySelector('main'); return m ? m.scrollHeight + (window.innerWidth < 768 ? 50 : 0) : document.documentElement.scrollHeight })()`)
    h = Math.min(Math.max(H, Math.ceil(sh)), max)
    await metrics(h)
    await sleep(600)
  }
  const r = await send('Page.captureScreenshot', { format: 'png' })
  writeFileSync(join(OUT, `${name}.png`), Buffer.from(r.data, 'base64'))
  if (full) await metrics(H)
  console.log('saved', name, h)
}
const textSel = (sel, text) => `[...document.querySelectorAll(${JSON.stringify(sel)})].find((e) => e.textContent.trim().startsWith(${JSON.stringify(text)}))`
async function click(sel, text) {
  await waitFor(textSel(sel, text))
  await js(`${textSel(sel, text)}.click()`)
  await sleep(700)
}
async function mouseClickAt(expr) {
  const p = await js(`(() => { const e = ${expr}; e.scrollIntoView({block: 'center'}); const r = e.getBoundingClientRect(); return { x: r.left + 40, y: r.top + r.height / 2 } })()`)
  await sleep(300)
  for (const type of ['mousePressed', 'mouseReleased']) await send('Input.dispatchMouseEvent', { type, x: p.x, y: p.y, button: 'left', clickCount: 1 })
  await sleep(800)
}

async function main() {
  const url = await connect()
  ws = new WebSocket(url)
  await new Promise((r) => (ws.onopen = r))
  ws.onmessage = (m) => {
    const d = JSON.parse(m.data)
    if (d.id && pending.has(d.id)) {
      const p = pending.get(d.id)
      pending.delete(d.id)
      d.error ? p.rej(new Error(`${p.method}: ${d.error.message}`)) : p.res(d.result)
    }
  }
  await send('Page.enable')
  await send('Runtime.enable')
  await metrics(H)

  const P = 4, BAD = 8
  const main = `document.querySelector('main h1')`
  await goto('/', `document.querySelector('h1')`); await shot('01_landing')
  await goto('/app', `${main} && document.querySelector('table.data tbody tr')`); await shot('02_dashboard')
  await goto('/app/new', main); await shot('03_new')
  await goto(`/app/p/${P}`, `${main} && document.body.innerText.includes('Sources')`); await shot('04_overview')

  await goto(`/app/p/${P}/analysis`, `${main} && document.body.innerText.includes('Functions')`); await shot('05_analysis_summary')
  await click('button', 'Diagnostics'); await shot('05_analysis_diagnostics')
  await click('button', 'Variables and types'); await shot('05_analysis_variables')
  await click('button', 'MATLAB functions'); await shot('05_analysis_builtins')

  await goto(`/app/p/${P}/code`, `document.querySelector('.monaco-editor .view-line')`); await sleep(1200); await shot('06_codegen')

  await goto(`/app/p/${P}/compare`, `document.querySelectorAll('.monaco-editor').length >= 2 && document.querySelector('.monaco-editor .view-line')`)
  await sleep(1000); await shot('07_compare', { full: false })
  await mouseClickAt(`[...document.querySelectorAll('.monaco-editor')[0].querySelectorAll('.view-line')].find((e) => e.textContent.replace(/\u00a0/g, ' ').includes('acc = acc +'))`)
  await sleep(800); await shot('07_compare_trace', { full: false })

  await goto(`/app/p/${P}/tests`, `${main} && document.querySelector('table.data tbody tr')`); await shot('08_tests')

  await goto(`/app/p/${P}/validation`, `${main} && document.body.innerText.includes('Results') && document.querySelector('table.data tbody tr.clickable')`); await sleep(800); await shot('09_validation')
  await js(`document.querySelectorAll('table.data tbody tr.clickable')[3].click()`); await sleep(900); await shot('09_validation_case')

  await goto(`/app/p/${P}/optimization`, `${main} && document.body.innerText.includes('Findings (')`); await sleep(600); await shot('10_opt_findings')
  await click('button', 'Regression'); await shot('10_opt_regression')
  await click('button', 'Time, size and stack'); await shot('10_opt_measure')
  await click('button', 'Code changes'); await sleep(1500); await shot('10_opt_diff')

  await goto(`/app/p/${P}/reports`, `document.querySelector('iframe')`); await sleep(1500); await shot('11_reports', { full: false })
  await js(`document.querySelectorAll('table.data tbody tr.clickable')[3].click()`); await waitFor(`document.querySelector('iframe')`); await sleep(2000); await shot('11_reports_validation', { full: false })

  await goto('/app/settings', `${main} && document.body.innerText.includes('Execution safeguards')`); await shot('12_settings')

  await goto(`/app/p/${BAD}/analysis`, `${main} && document.body.innerText.includes('Diagnostics')`); await shot('13_unsupported_summary')
  await click('button', 'Diagnostics'); await shot('13_unsupported_diagnostics')

  ws.close()
}
main().then(() => proc.kill(), (e) => { console.error(e); proc.kill(); process.exit(1) })
