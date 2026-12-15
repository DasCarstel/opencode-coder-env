<script>
import { api, setPassword, getPassword } from './lib/api.js'
import { onDestroy } from 'svelte'

let health = $state(null)
let config = $state(null)
let catalog = $state({ models: [] })
let suggestResult = $state(null)
let analyzeInfo = $state(null)
let suggestElapsed = $state(0)
let liveStatus = $state(null)
let analysisModel = $state('')
let analysisVariant = $state('(keine)')
let buildSel = $state({ model: '', variant: '(keine)' })
let planSel = $state({ model: '', variant: '(keine)' })
let primary = $state(null)
let useFree = $state({ fast: false, medium: false })
// Ausfall-Modelle je Tier: {model, variant, disabled:true} = bewusst keines
let fallbacks = $state({
  fast: { model: '', variant: '(keine)', disabled: true },
  medium: { model: '', variant: '(keine)', disabled: true },
  heavy: { model: '', variant: '(keine)', disabled: true },
})
// true = vom Nutzer manuell gesetzt → Auto-Vorschlag (paidCounterpart) überschreibt nicht mehr
let fbManual = $state({ fast: false, medium: false, heavy: false })
let foStatus = $state(null)
let foBusy = $state(false)
// DCP-Schwellenwerte (Kontext-Kompaktierung)
let dcpStatus = $state(null)
let dcpSaveBusy = $state(false)
let dcpSaveResult = $state(null)
let dcpForm = $state({ enabled: true, maxContextLimit: 100000, minContextLimit: 50000 })
// Auto-Failover-Einstellungen (POST /api/failover/settings)
let foSettings = $state({ enabled: true, threshold: 3, intervalSeconds: 300, timeoutSeconds: 30, quarantineHours: 6 })
let foSaveBusy = $state(false)
let foSaveResult = $state(null)
let accStatus = $state(null)
let accBusy = $state(false)
// Wardrobe-Tab (GET /api/wardrobe/costs): Tokenpreise + Go-Monatslimits
let wardrobeCosts = $state(null)
let wardrobeError = $state(null)

// Tab-Schaltung OpenCode ↔ Hermes ↔ Wardrobe ↔ KI-Gateway ↔ Knowledge (Auswahl persistiert in localStorage, Default: opencode)
const LS_TAB = 'hestia.tab'
let tab = $state(['hermes', 'wardrobe', 'gateway', 'knowledge'].includes(localStorage.getItem(LS_TAB))
  ? localStorage.getItem(LS_TAB) : 'opencode')
function setTab(t) {
  tab = t
  try { localStorage.setItem(LS_TAB, t) } catch { /* ignore */ }
}

// Phasen des Kontowechsels (accStatus.switchPending.phase) für die Fortschritts-Anzeige
const SWITCH_PHASES = ['dispatch', 'ci', 'verify', 'done']
// Phasen des Modell-/Tier-Rollouts (rolloutState.pending.phase)
const ROLLOUT_PHASES = ['wait-run', 'running', 'done']
// Ereignis-Feed: Typ-Badge-Klasse (switch-ok / switch / switch-error / switch-skipped …)
function evtBadgeClass(kind) {
  if (/ok|success|done/i.test(kind)) return 'active'
  if (/error|fail/i.test(kind)) return 'err'
  if (/skip|cooldown/i.test(kind)) return 'warn'
  return ''
}
// Zeit im Ereignis-Feed: unix-Sekunden → HH:MM, sonst ISO/Zeitstempel → lokale Zeit
function evtTime(ev) {
  const v = ev?.ts ?? ev?.time ?? ev?.at
  if (v == null) return '—'
  if (typeof v === 'number') return fmtTime(v)
  const d = new Date(v)
  return Number.isNaN(d.getTime())
    ? String(v)
    : d.toLocaleString('de-DE', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' })
}

// Hermes-Agent (Nous Research): primäres Modell + Fallback-Kette aus der SOT
let hermesStatus = $state(null)
let hermesError = $state('')
let hermesBusy = $state(false)
let hermesSel = $state('')
let hermesFb1 = $state('')
let hermesFb2 = $state('')
let hermesPool = $state(false)
// API-Server von Hermes (ENV in /opt/data/.env; API_SERVER_KEY bleibt Secret)
let hermesApiEnabled = $state(true)
let hermesApiPort = $state(8642)
let hermesApiHost = $state('0.0.0.0')
// auxiliary.vision: globales Vision-Modell ("provider/model"), '' = "— keiner —"
let hermesVision = $state('')
// Hermes Voice/Speed (Phase 2): Kandidaten-Benchmark + O19-Telemetrie
let speed = $state(null)
let speedError = $state('')
let speedBusy = $state(false)
let speedSel = $state('')
// Rohlauf-Details (aufklappbar, lazy via GET /api/hermes/speed/runs?ref=…)
let speedRunsOpen = $state('')
let speedRunsLoaded = $state({})
let speedRunsBusy = $state('')
let speedRunsError = $state('')

const VARIANT_RANK = { minimal: 1, none: 2, low: 3, medium: 4, thinking: 4, high: 5, xhigh: 6, max: 7 }
function highestVariantOf(ref) {
  const m = modelOf(ref)
  const vs = (m?.variants || []).filter(v => v in VARIANT_RANK)
  return vs.sort((a, b) => VARIANT_RANK[a] - VARIANT_RANK[b]).pop() || ''
}
function refOf(sel, fallback) {
  if (!sel.model) return fallback
  const v = sel.variant && sel.variant !== '(keine)' ? sel.variant : ''
  return sel.model + (v ? '#' + v : '')
}
const derivedBuild = $derived(medium.model ? medium.model + (medium.variant && medium.variant !== '(keine)' ? '#' + medium.variant : '') : '')
const derivedPlan = $derived(medium.model ? medium.model + (highestVariantOf(medium.model) ? '#' + highestVariantOf(medium.model) : '') : '')
const effBuild = $derived(refOf(buildSel, derivedBuild))
const effPlan = $derived(refOf(planSel, derivedPlan))
function onAnalysisModelChange() {
  const [m, v] = (analysisModel || '').split('#')
  analysisModel = m
  analysisVariant = v || '(keine)'
}
let suggestBusy = $state(false)
let applyBusy = $state(false)
let applyResult = $state(null)
let rolloutResult = $state(null)
// Live-Fortschritt des Rollouts (GET /api/rollout/status): pending (Phasen
// wait-run/running/done/failed) + last + events; dieselbe Antwort enthält die
// Abwärtskompatibilitätsfelder des letzten Laufs (run_number/status/conclusion/
// html_url/event/created_at) — die ersetzen das alte rolloutStatus-Objekt.
let rolloutState = $state(null)
// Läuft gerade ein Rollout (pending aktiv, noch nicht done/failed)?
const rolloutPendingActive = $derived(!!rolloutState?.pending
  && rolloutState.pending.phase !== 'done' && rolloutState.pending.phase !== 'failed')
let error = $state(null)
let pwOpen = $state(false)
let pwInput = $state(getPassword())
let catFilterOpenGoOnly = $state(true)
let priceTableShowAll = $state(false)

// ── Benchmarks (Quelle: GET /api/catalog → benchmarks + benchmarksStatus) ──
// KEINE fest verdrahtete Spaltenliste: Reihenfolge, Keys und Labels kommen
// vollständig aus benchmarksStatus.fields + benchmarksStatus.fieldLabels.
const LS_BM = 'hestia-show-benchmarks'
let showBenchmarks = $state(localStorage.getItem(LS_BM) !== '0')
let bmBusy = $state(false)
let bmResult = $state(null)
let bmSort = $state(null)   // { key, dir: 'asc'|'desc' }
// Auswahl der Kennzahlen-Spalten (max. 3) – in localStorage gemerkt
const LS_BMSEL = 'hestia-bm-selected'
let bmSelected = $state(readBmSelected())
// aufgeklappte Detailzeilen (Refs); mehrere gleichzeitig erlaubt
let bmOpen = $state([])

function readBmSelected() {
  try {
    const raw = localStorage.getItem(LS_BMSEL)
    if (!raw) return []
    const a = JSON.parse(raw)
    return Array.isArray(a) ? a.filter(k => typeof k === 'string' && k) : []
  } catch { return [] }
}
function writeBmSelected(list) {
  try { localStorage.setItem(LS_BMSEL, JSON.stringify(list)) } catch { /* ignore */ }
}
const BM_MAX_COLS = 3

const SOURCE_LABEL = { openrouter: 'OpenRouter', 'artificial-analysis': 'Artificial Analysis' }
function sourceLabel(s) {
  const raw = String(s || '').trim()
  if (!raw) return 'Benchmark-Quelle'
  return SOURCE_LABEL[raw.toLowerCase()] || raw.charAt(0).toUpperCase() + raw.slice(1)
}

const bmStatus = $derived(catalog.benchmarksStatus || null)
// Alle verfügbaren Kennzahlen-Schlüssel: fieldLabels ist die vollständige Menge,
// fields ist nur die konfigurierte Vorauswahl (Reihenfolge = Default-Reihenfolge).
const bmFieldKeys = $derived(
  Array.isArray(bmStatus?.fields) ? bmStatus.fields.filter(k => typeof k === 'string' && k) : []
)
// Chips/Spalten dynamisch: erst die konfigurierten Felder, danach alle weiteren
// Schlüssel aus fieldLabels (die Detailzeile zeigt sie vollständig).
const bmCols = $derived.by(() => {
  const s = bmStatus
  const labels = (s && typeof s.fieldLabels === 'object' && s.fieldLabels) || {}
  const keys = []
  for (const k of [...bmFieldKeys, ...Object.keys(labels)]) {
    if (typeof k === 'string' && k && !keys.includes(k)) keys.push(k)
  }
  return keys.map(key => ({ key, label: labels[key] || key }))
})
// Gewählte Kennzahlen-Spalten (max. 3). Ungültige/verwaiste Keys fallen weg,
// ist danach nichts übrig, gilt der Default: die ersten zwei Felder aus fields.
const bmSelKeys = $derived.by(() => {
  const valid = bmCols.map(c => c.key)
  const sel = bmSelected.filter(k => valid.includes(k)).slice(0, BM_MAX_COLS)
  return sel.length ? sel : valid.slice(0, 2)
})
const bmSelCols = $derived(bmCols.filter(c => bmSelKeys.includes(c.key)))
function toggleMetric(key) {
  const cur = bmSelKeys
  const next = cur.includes(key)
    ? cur.filter(k => k !== key)
    : (cur.length >= BM_MAX_COLS ? [...cur.slice(1), key] : [...cur, key])
  bmSelected = next
  writeBmSelected(next)
}
// Maximum je Feld über die aktuell sichtbaren Zeilen → Normierung der Mini-Balken
const bmMax = $derived.by(() => {
  const keys = bmCols.map(c => c.key)
  for (const mo of shownModels) {
    const b = bmOf(mo.ref)
    for (const k of Object.keys(b || {})) if (!keys.includes(k) && typeof b[k] === 'number') keys.push(k)
  }
  const out = {}
  for (const key of keys) {
    let m = 0
    for (const mo of shownModels) {
      const v = bmNum(bmOf(mo.ref), key)
      if (v != null && v > m) m = v
    }
    out[key] = m
  }
  return out
})
function barPct(v, max) {
  if (v == null || !(max > 0)) return 0
  return Math.max(2, Math.min(100, Math.round((v / max) * 100)))
}
function bmIsOpen(ref) { return bmOpen.includes(ref) }
function toggleRow(ref) {
  bmOpen = bmIsOpen(ref) ? bmOpen.filter(r => r !== ref) : [...bmOpen, ref]
}
function rowKeydown(e, ref) {
  if (e.key === 'Enter' || e.key === ' ' || e.key === 'Spacebar') {
    e.preventDefault()
    toggleRow(ref)
  }
}
// Detailzeile: alle Zahlenfelder des Modells — bevorzugt die aus fieldLabels
// bekannten, danach jede weitere im Datensatz vorhandene Kennzahl (neue Felder
// des Backends erscheinen so automatisch).
function bmFilledCols(b) {
  if (!b) return []
  const keys = []
  for (const c of bmCols) if (bmNum(b, c.key) != null) keys.push(c.key)
  for (const k of Object.keys(b)) {
    if (keys.includes(k) || typeof b[k] !== 'number' || !Number.isFinite(b[k])) continue
    keys.push(k)
  }
  return keys.map(key => ({ key, label: bmLabelOf(key) }))
}
function bmLabelOf(key) {
  const c = bmCols.find(x => x.key === key)
  return c ? c.label : key.replace(/_/g, ' ')
}
function modelMaxOut(m) {
  const l = m?.limit || {}
  const v = l.output ?? l.maxOutput ?? l.output_tokens ?? null
  return v == null ? null : Number(v)
}
function fmtCount(n) {
  const v = Number(n)
  if (!Number.isFinite(v) || v <= 0) return '—'
  return v >= 1000 ? `${Math.round(v / 1000)}k` : String(Math.round(v))
}
const bmSource = $derived(
  (bmStatus?.attribution || '').trim() || sourceLabel(bmStatus?.source)
)
// Quellen-Badges (AA / OR) inkl. Trefferzahl
const bmSources = $derived.by(() => {
  const s = bmStatus?.sources || {}
  const out = []
  for (const [key, tag] of [['aa', 'AA'], ['or', 'OR']]) {
    const e = s[key]
    if (!e) continue
    out.push({ tag, ok: !!e.ok, count: Number(e.count) || 0 })
  }
  return out
})
function bmOf(ref) { return (catalog.benchmarks || {})[ref] || null }
function bmNum(b, key) {
  const v = b?.[key]
  return typeof v === 'number' && Number.isFinite(v) ? v : null
}
function bmText(b, key) {
  const v = bmNum(b, key)
  if (v == null) return '—'
  if (key === 'code_elo') {
    const rank = bmNum(b, 'code_rank')
    return rank == null ? v.toFixed(1) : `${v.toFixed(1)} (#${Math.round(rank)})`
  }
  return v.toFixed(1)
}
// Zellen-Tooltip: Feld-Label + Quelle + Quell-ID des Modells (aa_id / or_id)
function bmCellSrc(b) {
  if (!b) return null
  if (b.aa_id) return { name: 'artificialanalysis.ai', id: b.aa_id }
  if (b.or_id) return { name: 'OpenRouter', id: b.or_id }
  if (b.source_id) return { name: bmSource, id: b.source_id }
  return null
}
function bmTitle(b, key) {
  const col = bmCols.find(c => c.key === key)
  const what = col ? col.label : key
  if (!b) return `${what} — keine Daten`
  const src = bmCellSrc(b)
  return src ? `${what} — ${src.name} (${src.id})` : `${what} — Quelle unbekannt`
}
const bmStatusText = $derived.by(() => {
  const s = bmStatus
  if (!s || !s.fetchedAt) return `${bmSource} · noch keine Daten`
  let age = Number(s.ageDays)
  if (!Number.isFinite(age)) {
    age = Math.max(0, Math.round((Date.now() / 1000 - Number(s.fetchedAt)) / 86400))
  }
  return `${bmSource} · Stand: ${stampText(s.fetchedAt)} (${age} ${age === 1 ? 'Tag' : 'Tage'} alt) · ${s.count ?? 0} Modelle`
})

// Sortierung per Klick auf den Spaltenkopf; fehlende Werte (null) immer ans Ende.
function sortVal(m, key) {
  switch (key) {
    case 'input': return Number(effPrice(m)?.input ?? 0)
    case 'output': return Number(effPrice(m)?.output ?? 0)
    case 'context': return Number(m.limit?.context ?? 0)
    // Budget: Monatslimit des Go-Abos. "∞" (unbegrenzt) sortiert als größter Wert,
    // Modelle ganz ohne Abo-Limit liefern null und stehen damit immer am Ende.
    case 'budget': {
      const b = m.budget
      if (!b) return null
      if (b.unlimited) return Number.POSITIVE_INFINITY
      return Number(b.month ?? 0)
    }
    case 'released': return m.released ? Number(m.released) : null
    case 'variants': return (m.variants || []).length
    default:
      if (bmCols.some(c => c.key === key)) return bmNum(bmOf(m.ref), key)
      return String(m[key] ?? '')
  }
}
function sortBy(key) {
  if (bmSort?.key === key) bmSort = { key, dir: bmSort.dir === 'asc' ? 'desc' : 'asc' }
  else bmSort = { key, dir: 'desc' }
}
function sortMark(key) {
  if (bmSort?.key !== key) return ''
  return bmSort.dir === 'asc' ? ' ▲' : ' ▼'
}
const sortedModels = $derived.by(() => {
  const rows = [...tableModels]
  if (!bmSort) return rows
  const { key, dir } = bmSort
  const mult = dir === 'asc' ? 1 : -1
  rows.sort((a, b) => {
    const va = sortVal(a, key)
    const vb = sortVal(b, key)
    const na = va == null || va === ''
    const nb = vb == null || vb === ''
    if (na && nb) return 0
    if (na) return 1
    if (nb) return -1
    const r = (typeof va === 'number' && typeof vb === 'number')
      ? va - vb
      : String(va).localeCompare(String(vb), 'de')
    return mult * r
  })
  return rows
})
const shownModels = $derived(priceTableShowAll ? sortedModels : sortedModels.slice(0, 40))

function onBmToggle() {
  localStorage.setItem(LS_BM, showBenchmarks ? '1' : '0')
}

async function refreshBenchmarks() {
  bmBusy = true
  bmResult = null
  try {
    const res = await api('/api/benchmarks/refresh', { method: 'POST', body: {} })
    if (res?.refreshed) {
      bmResult = { ok: true, text: `${res.count ?? 0} Modelle aktualisiert (${stampText(res.fetchedAt)})` }
    } else {
      const msg = res?.error || (Array.isArray(res?.errors) ? res.errors.join('; ') : 'kein Ergebnis')
      bmResult = { ok: false, text: msg }
    }
    await load()
  } catch (e) {
    bmResult = { ok: false, text: e.message }
  } finally {
    bmBusy = false
  }
}

// ── Automatik des KI-Vorschlags (GET /api/suggest/status, POST /api/suggest/settings) ──
let suggestStatus = $state(null)
let autoSaveBusy = $state(false)
let autoSaveResult = $state(null)
// Formular in Stunden (die API rechnet in Sekunden)
let autoForm = $state({ enabled: false, intervalHours: 24, cooldownHours: 24, analysisModel: '' })

const hoursToSec = (h) => Math.max(0, Math.round((Number(h) || 0) * 3600))
const secToHours = (s) => {
  const n = Number(s)
  if (!Number.isFinite(n) || n <= 0) return 0
  return Math.round((n / 3600) * 100) / 100
}

async function loadSuggestStatus() {
  try {
    const st = await api('/api/suggest/status')
    suggestStatus = st
    const a = st?.auto
    if (a) {
      autoForm = {
        enabled: !!a.enabled,
        intervalHours: secToHours(a.checkIntervalSeconds) || autoForm.intervalHours,
        cooldownHours: secToHours(a.cooldownSeconds) || autoForm.cooldownHours,
        analysisModel: typeof a.analysisModel === 'string' ? a.analysisModel : '',
      }
    }
  } catch { /* ignore */ }
}

async function saveAutoSettings() {
  autoSaveBusy = true
  autoSaveResult = null
  error = null
  try {
    const res = await api('/api/suggest/settings', {
      method: 'POST',
      body: {
        enabled: !!autoForm.enabled,
        checkIntervalSeconds: Math.max(900, hoursToSec(autoForm.intervalHours)),   // min 0,25 h
        cooldownSeconds: Math.max(3600, hoursToSec(autoForm.cooldownHours)),       // min 1 h
        analysisModel: autoForm.analysisModel || '',
      },
    })
    autoSaveResult = res
    await loadSuggestStatus()
  } catch (e) {
    autoSaveResult = { error: e.message }
    error = 'Automatik-Einstellungen: ' + e.message
  } finally {
    autoSaveBusy = false
  }
}

// Zeit-Hilfen für die Statuszeile
function agoText(ts) {
  if (!ts) return '—'
  const s = Math.max(0, Math.round(Date.now() / 1000 - Number(ts)))
  if (s < 90) return `vor ${s} s`
  if (s < 5400) return `vor ${Math.round(s / 60)} min`
  if (s < 172800) return `vor ${Math.round(s / 3600)} h`
  return fmtTime(ts)
}
function durText(sec) {
  const n = Number(sec)
  if (!Number.isFinite(n) || n <= 0) return '—'
  if (n < 90) return `${Math.round(n)} s`
  if (n < 5400) return `${Math.round(n / 60)} min`
  if (n % 3600 === 0) return `${Math.round(n / 3600)} h`
  return `${Math.floor(n / 3600)} h ${Math.round((n % 3600) / 60)} min`
}
function stampText(ts) {
  if (!ts) return '—'
  const d = new Date(Number(ts) * 1000)
  return Number.isNaN(d.getTime())
    ? '—'
    : d.toLocaleString('de-DE', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' })
}

// Formular-Zustand (Tier-Editor)
let fast = $state({ model: '', variant: '' })
let medium = $state({ model: '', variant: '' })
let heavy = $state({ model: '', variant: '' })

const TIER_INFO = {
  fast: { title: '@fast', role: 'Nur-lesende Exploration, Suche, Grep — viele kleine Dispatches' },
  medium: { title: '@medium', role: 'Implementation, Refactoring, Tests — Arbeitspferd' },
  heavy: { title: '@heavy', role: 'Architektur, Debugging (nach Fehlschlägen), Security-Review' },
}

const allowed = $derived(catalog.providers || ['opencode-go'])
const goModels = $derived(catalog.models.filter(m => allowed.includes(m.providerID) && m.status === 'active'))
// Nur vision-fähige Modelle (catalog.capabilities.input mit "image") für auxiliary.vision
const visionModels = $derived(goModels.filter(m => m.vision))
const tableModels = $derived(catFilterOpenGoOnly ? goModels : catalog.models.filter(m => m.status === 'active'))
function isFree(ref) { const m = modelOf(ref); return !!m && !m.cost.input && !m.cost.output }

async function load() {
  error = null
  try {
    ;[health, config, catalog] = await Promise.all([
      api('/api/health'),
      api('/api/config'),
      api('/api/catalog'),
    ])
    primary = config.primaryAgents || null
    for (const [key, sel] of [['build', buildSel], ['plan', planSel]]) {
      const p = primary?.[key]
      if (p?.manual) {
        sel.model = p.model || ''
        sel.variant = p.variant || '(keine)'
      } else {
        sel.model = ''
        sel.variant = '(keine)'
      }
    }
    const t = config.tiers || {}
    for (const tier of ['fast', 'medium', 'heavy']) {
      const cur = t[tier] || {}
      const src = { fast, medium, heavy }[tier]
      src.model = cur.model || ''
      src.variant = cur.variant || ''
    }
    // Persistierte Ausfall-Modelle aus dem Repository in den Editor spiegeln.
    // Ohne gespeichertes Fallback gilt "bewusst kein Ausfall-Modell" (disabled).
    // heavy eingeschlossen: der Vorschlag liefert das Ausweich-Modell, das sonst
    // beim nächsten Apply stillschweigend abgewiesen werden würde.
    const fb = config.fallbacks || {}
    for (const tier of ['fast', 'medium', 'heavy']) {
      const c = fb[tier]
      fallbacks[tier] = c?.model
        ? { model: c.model, variant: c.variant || '(keine)', disabled: false }
        : { model: '', variant: '(keine)', disabled: true }
      fbManual[tier] = false
    }
  } catch (e) {
    error = e.message
  }
}

function modelOf(ref) {
  return catalog.models.find(m => m.ref === ref) || null
}

// Bezahltes Gegenstück zu einem Gratis-Modell — gleiche Heuristik wie im Backend:
// modelID ohne Suffix "-free", bevorzugt gleicher Provider, sonst "opencode-go".
function paidCounterpart(ref) {
  const m = modelOf(ref)
  if (!m || !isFree(ref)) return null
  const base = (m.modelID || '').replace(/-free$/, '')
  if (base === m.modelID) return null   // kein "-free"-Suffix → keine Ableitung
  const cands = catalog.models.filter(c => c.modelID === base && (c.cost.input || c.cost.output))
  if (!cands.length) return null
  return cands.find(c => c.providerID === m.providerID)
    || cands.find(c => c.providerID === 'opencode-go')
    || cands[0]
}

// Manuelle Modellwahl im Tier-Editor: bei einem Gratis-Modell (fast/medium)
// wird das bezahlte Gegenstück als Ausfall-Modell vorgeschlagen (sofern der
// Nutzer nicht selbst schon eines gewählt hat), sonst geräumt.
function onModelChange(tier, src) {
  src.variant = src.variant || '(keine)'
  if (tier !== 'fast' && tier !== 'medium') return
  if (fbManual[tier]) return
  if (isFree(src.model)) {
    const c = paidCounterpart(src.model)
    fallbacks[tier] = c
      ? { model: c.ref, variant: '(keine)', disabled: false }
      : { model: '', variant: '(keine)', disabled: true }
  } else {
    fallbacks[tier] = { model: '', variant: '(keine)', disabled: true }
  }
}

// Ausfall-Modell manuell wählen ("— kein Ausfall-Modell —" ⇒ disabled)
function onFallbackModelChange(tier) {
  fbManual[tier] = true
  const fb = fallbacks[tier]
  if (!fb.model) {
    fb.variant = '(keine)'
    fb.disabled = true
  } else {
    fb.disabled = false
    if (!(variantOptions(fb.model) || []).includes(fb.variant)) fb.variant = '(keine)'
  }
}

function onFallbackVariantChange(tier) {
  fbManual[tier] = true
  const fb = fallbacks[tier]
  fb.variant = fb.variant || '(keine)'
  fb.disabled = !fb.model
}

// Für /api/apply: leere Auswahl ⇒ bewusst kein Ausfall-Modell (disabled: true)
function fallbackNorm(tier) {
  const fb = fallbacks[tier] || {}
  if (!fb.model) return { model: '', variant: '', disabled: true }
  return {
    model: fb.model,
    variant: !fb.variant || fb.variant === '(keine)' ? '' : fb.variant,
    disabled: false,
  }
}

function variantOptions(ref) {
  const m = modelOf(ref)
  return ['(keine)', ...(m?.variants || [])]
}

// GÜLTIGER Preis: der Kontext-Tarif, in dem unsere Läufe praktisch immer liegen
// (Backend-Feld `price` aus gobudget.py — inkl. Tarifstufe und DeepSeek-Zeitfaktor).
// Ohne Stufe ist er identisch mit dem Listenpreis (`cost`).
function effPrice(m) {
  if (!m) return null
  if (m.price && (m.price.input || m.price.output)) return m.price
  return m.costEffective || m.cost || null
}

function priceText(ref) {
  const m = modelOf(ref)
  if (!m || !m.cost) return ''
  if (!m.cost.input && !m.cost.output) return 'free'
  const e = effPrice(m)
  const p = `$${e?.input ?? '?'}/${e?.output ?? '?'}`
  return (m.price?.peak ? `${p} ⚡` : p) + (e?.from ? ` (ab ${fmtCount(e.from)})` : '')
}

// Wardrobe-Tab: Preis-/Limit-Anzeige (—" bei fehlenden Daten)
function wcPrice(v) {
  return v == null ? '—' : `$${v}`
}
function wcLimit(v) {
  if (v == null) return '—'
  return v === 'unlimited' ? 'unbegrenzt' : `$${v}/Mon.`  /* Go-Abo-Monatslimit */
}

// Budget je Modell (Go-Abo, Monatslimit); '—' heißt: nicht im Budget-Block der SOT.
function budgetText(m) {
  const b = m?.budget
  if (!b) return '—'
  if (b.unlimited) return '∞'
  return `$${b.month}/Mon · 5h $${b.h5}`
}

// Verbrauchsampel (Backend-Feld `usage` aus usage.py): Prozente des engsten
// Fensters gegen das Budget DIESES Modells. Ohne Abo-Limit gibt es keine Prozente,
// dann zeigen wir die Kosten aus den eigenen Sitzungen.
const AMPEL_LABEL = { h5: '5 h', week: 'Woche', month: '30 Tage' }

function ampelText(m) {
  const u = m?.usage
  if (!u || u.tightest == null) return ''
  return `${AMPEL_LABEL[u.window] || u.window} ${Math.round(u.tightest)} %`
}

function ampelWidth(m) {
  const t = m?.usage?.tightest
  return t == null ? 0 : Math.min(100, Math.max(2, Math.round(t)))
}

function costText(m) {
  const c = m?.usage?.cost
  if (!c) return ''
  return `5 h $${c.h5.toFixed(2)} · 30 T $${c.month.toFixed(2)}`
}

function tierNorm(tier) {
  const src = { fast, medium, heavy }[tier]
  return { model: src.model, variant: src.variant === '(keine)' ? '' : src.variant }
}

const committedHeavy = $derived(config?.tiers?.heavy?.model || '')
const committedHeavyLabel = $derived(
  config?.tiers?.heavy?.model
    ? config.tiers.heavy.model + (config.tiers.heavy.variant ? '#' + config.tiers.heavy.variant : '')
    : '—'
)
const editorHeavyLabel = $derived(
  heavy.model ? heavy.model + (heavy.variant && heavy.variant !== '(keine)' ? '#' + heavy.variant : '') : ''
)
const editorHeavyDiffers = $derived(
  !!heavy.model && (heavy.model !== committedHeavy || (heavy.variant !== '(keine)' && heavy.variant !== '' && heavy.variant !== (config?.tiers?.heavy?.variant || '')))
)

// ── gespeicherter Automatik-Vorschlag ──
const autoProposal = $derived(suggestStatus?.proposal || null)
// STATE speichert {decision, session, analyzedWith} — die Tabelle will die
// Decision selbst (inkl. "warnings"/heavy-"fallback").
const autoProposalResult = $derived(autoProposal?.result?.decision || autoProposal?.result || null)

function tierChoiceOf(res, tier) {
  const d = res?.[tier]
  if (!d) return null
  return (useFree[tier] && d.free) ? (d.free || d.paid) : (d.paid || d.free || null)
}

// Weicht der Vorschlag von der aktiven (geladenen) Konfiguration ab?
const proposalDiffers = $derived.by(() => {
  const res = autoProposalResult
  if (!res) return false
  const cfg = config?.tiers || {}
  let seen = false
  for (const tier of ['fast', 'medium', 'heavy']) {
    const c = tierChoiceOf(res, tier)
    if (!c?.model) continue
    seen = true
    const cur = cfg[tier] || {}
    const curRef = (cur.model || '') + (cur.variant ? '#' + cur.variant : '')
    const newRef = c.model + (c.variant ? '#' + c.variant : '')
    if (curRef !== newRef) return true
  }
  return seen ? false : false
})

async function runSuggest() {
  suggestBusy = true
  suggestResult = null
  analyzeInfo = null
  error = null
  suggestElapsed = 0
  liveStatus = null
  const timer = setInterval(() => { suggestElapsed += 1 }, 1000)
  const poll = setInterval(async () => {
    try { liveStatus = await api('/api/suggest/status') } catch { /* ignore */ }
  }, 4000)
  try {
    const body = {}
    if (analysisModel) {
      body.model = analysisModel
      if (analysisVariant && analysisVariant !== '(keine)') body.variant = analysisVariant
    }
    const r = await api('/api/suggest', { body, method: 'POST' })
    if (!r || !r.decision) throw new Error('Unerwartete Antwort vom Server (kein Vorschlag enthalten)')
    suggestResult = r.decision
    analyzeInfo = r.analyzedWith || null
  } catch (e) {
    error = 'KI-Vorschlag: ' + e.message
  } finally {
    clearInterval(timer)
    clearInterval(poll)
    suggestBusy = false
    liveStatus = null
    loadSuggestStatus()
  }
}

function acceptSuggestion(res = suggestResult) {
  for (const tier of ['fast', 'medium', 'heavy']) {
    const d = res?.[tier]
    if (!d) continue
    const chosen = (useFree[tier] && d.free) ? d.free : (d.paid || d.free || null)
    const other = (useFree[tier] && d.free) ? d.paid :
      (tier === 'heavy' ? d.fallback : d.free)
    if (!chosen) continue
    const src = { fast, medium, heavy }[tier]
    src.model = chosen.model
    src.variant = chosen.variant || '(keine)'
    // die nicht gewählte Variante als Ausfall-Modell hinterlegen (fast/medium);
    // heavy: "fallback" aus dem Vorschlag (Ausfall-Modell des Ausfallschutzes)
    if (tier === 'heavy') {
      const fb = d.fallback
      if (fb?.model) {
        fallbacks[tier] = { model: fb.model, variant: fb.variant || '(keine)', disabled: false }
        fbManual[tier] = true
      } else {
        fallbacks[tier] = { model: '', variant: '(keine)', disabled: true }
      }
    } else if (other?.model) {
      fallbacks[tier] = { model: other.model, variant: other.variant || '(keine)', disabled: false }
    } else {
      fallbacks[tier] = { model: '', variant: '(keine)', disabled: true }
    }
  }
}

async function runApply() {
  applyBusy = true
  applyResult = null
  error = null
  try {
    const body = {
      tiers: { fast: tierNorm('fast'), medium: tierNorm('medium'), heavy: tierNorm('heavy') },
      primaryAgents: {
        build: { model: buildSel.model, variant: buildSel.variant === '(keine)' ? '' : buildSel.variant },
        plan: { model: planSel.model, variant: planSel.variant === '(keine)' ? '' : planSel.variant },
      },
      fallbacks: {
        fast: fallbackNorm('fast'),
        medium: fallbackNorm('medium'),
        heavy: fallbackNorm('heavy'),
      },
    }
    applyResult = await api('/api/apply', { body })
    await load()
    // Live-Begleitung: Apply committet → Rollout-Run kommt vom Push;
    // rollout.pending schnell anzeigen und auf 3-s-Polling schalten.
    const ro = applyResult?.rollout
    if (ro?.pending) {
      rolloutState = { ...(rolloutState || {}), pending: ro.pending }
      startRolloutPoll()
    } else if (ro && ro.started === false) {
      error = 'Anwenden: Rollout nicht gestartet — ' + (ro.error || ro.note || 'unbekannt')
    } else {
      await loadRolloutStatus()
    }
  } catch (e) {
    error = 'Anwenden: ' + e.message
  } finally {
    applyBusy = false
  }
}

async function runRollout() {
  rolloutResult = null
  clearRolloutPoll()
  try {
    rolloutResult = await api('/api/rollout', { body: {} })
    if (rolloutResult?.started && rolloutResult?.pending) {
      rolloutState = { ...(rolloutState || {}), pending: rolloutResult.pending,
                       workflow: rolloutResult.workflow }
      startRolloutPoll()
    }
  } catch (e) {
    // 409: es läuft bereits ein Rollout — Fehlermeldung zeigen; den laufenden
    // pending-Stand holt das finally über loadRolloutStatus().
    error = 'Rollout: ' + e.message
  } finally {
    await loadRolloutStatus()
  }
}

// Polling des Rollout-Fortschritts: 3-s-Takt (klassische setTimeout-Rekursion,
// Muster wie beim Kontowechsel). Endet von selbst, sobald pending leer oder
// done/failed ist — Timer wird bei erneutem Start und beim Unmount geleert.
let rolloutPendingTimer = null
function clearRolloutPoll() {
  if (rolloutPendingTimer) {
    clearTimeout(rolloutPendingTimer)
    rolloutPendingTimer = null
  }
}
function startRolloutPoll() {
  if (rolloutPendingTimer) return
  rolloutPendingTimer = setTimeout(async () => {
    rolloutPendingTimer = null
    const p = rolloutState?.pending
    if (!p || p.phase === 'done' || p.phase === 'failed') return
    await loadRolloutStatus()
  }, 3000)
}

async function loadRolloutStatus() {
  try {
    rolloutState = await api('/api/rollout/status')
    const p = rolloutState?.pending
    if (p && p.phase !== 'done' && p.phase !== 'failed') startRolloutPoll()
  } catch { /* ignore */ }
}

onDestroy(clearRolloutPoll)

async function loadFailover() {
  try {
    const st = await api('/api/failover/status')
    foStatus = st
    // Formular aus dem Server-Stand vorbefüllen
    foSettings = {
      enabled: !!st?.autoFailover,
      threshold: Number(st?.threshold) || foSettings.threshold,
      intervalSeconds: Number(st?.interval) || foSettings.intervalSeconds,
      timeoutSeconds: Number(st?.timeout) || foSettings.timeoutSeconds,
      quarantineHours: Number.isFinite(Number(st?.quarantineHours)) ? Number(st.quarantineHours) : foSettings.quarantineHours,
    }
  } catch { /* ignore */ }
}

// DCP-Schwellenwerte (Kontext-Kompaktierung) laden/speichern
async function loadDcp() {
  try {
    const st = await api('/api/dcp')
    dcpStatus = st
    const s = st?.settings || {}
    dcpForm = {
      enabled: (typeof s.enabled === 'boolean') ? s.enabled : true,
      maxContextLimit: (typeof s.maxContextLimit === 'number') ? s.maxContextLimit : 100000,
      minContextLimit: (typeof s.minContextLimit === 'number') ? s.minContextLimit : 50000,
    }
  } catch { /* ignore */ }
}

async function saveDcpSettings() {
  dcpSaveBusy = true
  dcpSaveResult = null
  error = null
  try {
    const res = await api('/api/dcp/settings', {
      method: 'POST',
      body: {
        enabled: !!dcpForm.enabled,
        maxContextLimit: Number(dcpForm.maxContextLimit) || 100000,
        minContextLimit: Number(dcpForm.minContextLimit) || 50000,
        modelMaxLimits: dcpStatus?.settings?.modelMaxLimits || {},
        modelMinLimits: dcpStatus?.settings?.modelMinLimits || {},
      },
    })
    dcpSaveResult = res
    await loadDcp()
  } catch (e) {
    dcpSaveResult = { error: e.message }
    error = 'DCP-Schwellenwerte: ' + e.message
  } finally {
    dcpSaveBusy = false
  }
}

function applyDcpPreset(preset) {
  const presets = {
    light: { max: 250000, min: 150000 },
    moderate: { max: 175000, min: 100000 },
    max: { max: 100000, min: 50000 },
  }
  const p = presets[preset]
  if (p) {
    dcpForm = { ...dcpForm, maxContextLimit: p.max, minContextLimit: p.min }
  }
}

// Auto-Failover-Einstellungen persistieren (SOT des Backends)
async function saveFailoverSettings() {
  foSaveBusy = true
  foSaveResult = null
  error = null
  try {
    const res = await api('/api/failover/settings', {
      method: 'POST',
      body: {
        enabled: !!foSettings.enabled,
        threshold: Number(foSettings.threshold) || 1,
        intervalSeconds: Number(foSettings.intervalSeconds) || 60,
        timeoutSeconds: Number(foSettings.timeoutSeconds) || 5,
        quarantineHours: Number.isFinite(Number(foSettings.quarantineHours)) ? Number(foSettings.quarantineHours) : 0,
      },
    })
    foSaveResult = res
    await loadFailover()
  } catch (e) {
    foSaveResult = { error: e.message }
    error = 'Ausfallschutz-Einstellungen: ' + e.message
  } finally {
    foSaveBusy = false
  }
}

async function runFailoverCheck() {
  foBusy = true
  error = null
  try {
    foStatus = { ...(foStatus || {}), ...(await api('/api/failover/check', { body: {}, method: 'POST' })) }
    await loadFailover()
  } catch (e) {
    error = 'Ausfallschutz: ' + e.message
  } finally {
    foBusy = false
  }
}

// Modelle, deren Quarantäne noch läuft (Modell-Gedächtnis des Ausfallschutzes).
// Sie werden bewusst nicht als Ausweich-Ziel gewählt → kein Hin-und-Her.
function quarantinedModels() {
  const now = new Date().toISOString().slice(0, 19) + 'Z'
  return Object.entries(foStatus?.health?.models || {})
    .filter(([, m]) => m.quarantineUntil && m.quarantineUntil > now)
}

// Budget-System (OpenCode Go): Konten + Verbrauchsfenster (Anzeige + Kontowechsel)
// Läuft ein Kontowechsel (accStatus.switchPending), geht das Panel auf einen 2-s-Takt
// (klassische setTimeout-Rekursion). Sobald pending wieder null ist, endet das Polling
// von selbst; das normale 60-s-Intervall bleibt unangetastet bestehen.
let accPendingTimer = null
function startAccPendingPoll() {
  if (accPendingTimer) return
  accPendingTimer = setTimeout(() => {
    accPendingTimer = null
    if (!accStatus?.switchPending) return
    loadAccounts()
  }, 2000)
}
async function loadAccounts() {
  try {
    accStatus = await api('/api/accounts')
    if (accStatus?.switchPending) startAccPendingPoll()
  } catch { /* ignore */ }
}

async function loadWardrobe() {
  try {
    wardrobeCosts = await api('/api/wardrobe/costs')
    wardrobeError = null
  } catch (e) {
    wardrobeError = e.message || String(e)
  }
}

// ── KI-Gateway (GET /api/gateway/health) ──────────────────────────────────
// Health-Ampel des LiteLLM-Gateways + Modell-Aliase + Nutzung/Kosten 24 h
// (LiteLLM-Postgres). Payload wird serverseitig 30 s gecacht — das Panel
// pollt trotzdem minutengleich wie alle anderen Tabs.
let gateway = $state(null)
let gatewayError = $state(null)
// Angehefteter Modell-Chip (Klick toggelt; Hover zeigt Detail-Tooltip ohnehin)
let gwOpen = $state(null)

async function loadGateway() {
  try {
    gateway = await api('/api/gateway/health')
    gatewayError = null
  } catch (e) {
    gatewayError = e.message || String(e)
  }
}

// Beim Tab-Öffnen frisch laden (Minuten-Polling läuft ohnehin).
$effect(() => {
  if (tab === 'gateway') loadGateway()
})

// Kosten in USD (4 Nachkommastellen) — "—" bei fehlendem Wert.
function gwMoney(v) {
  const n = Number(v)
  if (v == null || !Number.isFinite(n)) return '—'
  return '$' + n.toFixed(4)
}

// LiteLLM-Provider-Präfix "openai/" ist nur ein Intern-Alias (OpenAI-kompatible
// API) — fürs Panel den nackten Upstream-Namen zeigen.
function gwStripUpstream(u) {
  const s = String(u || '')
  return s.replace(/^openai\//, '') || s || '—'
}

// Provider-Label aus der api_base des Upstreams (Host, mit freundlichem Namen).
function gwProvider(base) {
  let host = ''
  try { host = new URL(String(base || '')).host } catch { host = '' }
  if (!host) return '—'
  if (host === 'opencode.ai') return 'OpenCode-Go'
  return host
}

// Nutzungszeile aus by_model (24 h) für einen Modell-Alias — null ohne Daten.
// SpendLogs führt den Upstream-Namen ("openai/glm-5.3-flash"), nicht den Alias.
function gwModelUsage(name, upstream) {
  const rows = gateway?.usage?.by_model || []
  return rows.find((r) => r.model === name || (upstream && r.model === upstream)) || null
}

// ── Wardrobe Panel (GET /api/wardrobe/panel, POST /api/wardrobe/settings) ──
let wardrobePanel = $state(null)
let wardrobePanelError = $state(null)
// Google-Billing-Abgleich (GET /api/wardrobe/billing) — optional, neben dem
// internen Tracking. Fehler brechen das Panel nie (eigener State-Strang).
let wardrobeBilling = $state(null)
let wardrobeBillingError = $state(null)
let wpLoadedOnce = $state(false)
let wpSaveBusy = $state(false)
let wpSaveResult = $state(null)
let wpRestartNote = $state(false)
let wpOriginal = $state(null)
let wpForm = $state({ image_model: '', image_size: '', budget_monthly: 0, text_model: '' })

function applyWpSettings(s) {
  if (!s) return
  wpForm = {
    image_model: s.image_model || '',
    image_size: s.image_size || '',
    budget_monthly: s.budget_monthly ?? 0,
    text_model: s.text_model || '',
  }
  wpOriginal = { ...wpForm }
}

async function loadPanel() {
  try {
    const p = await api('/api/wardrobe/panel')
    wardrobePanel = p
    wardrobePanelError = null
    wpLoadedOnce = true
    applyWpSettings(p?.settings)
  } catch (e) {
    wardrobePanelError = e.message || String(e)
  }
}

async function loadBilling() {
  try {
    wardrobeBilling = await api('/api/wardrobe/billing')
    wardrobeBillingError = null
  } catch (e) {
    wardrobeBillingError = e.message || String(e)
  }
}

// Beim Tab-Öffnen (Wechsel auf 'wardrobe') Panel + Billing frisch laden —
// beide absichtlich PARALLEL gestartet (kein Polling wie überall im Tab).
$effect(() => {
  if (tab === 'wardrobe') {
    loadPanel()
    loadBilling()
  }
})

// ── Knowledge-Panel (obsidian-rag: GET /api/knowledge, POST reindex/search/rollback) ──
// Backend: hestia/backend/knowledge_panel.py. Der RAG-Dienst läuft im LAN
// (obsidian-rag, Docker-Host 8390); Admin-Aktionen brauchen KNOWLEDGE_ADMIN_TOKEN.
let knowledge = $state(null)
let knowledgeError = $state('')
let knowledgeBusy = $state(false)
let knowledgeNote = $state('')
let knowledgeSearchBusy = $state(false)
let knowledgeSearchResult = $state(null)
let knowledgeQuery = $state('')

const KNOWLEDGE_DRIFT_S = 900 // 15 min — darüber gilt der Index als drifted

async function loadKnowledge() {
  try {
    knowledge = await api('/api/knowledge')
    knowledgeError = ''
  } catch (e) {
    knowledgeError = e?.message || String(e)
  }
}

// Drift-Warnung: last_ok_age_s fehlt (null → noch nie gelaufen) oder > 15 min.
function knDrift(ingest) {
  const age = Number(ingest?.last_ok_age_s)
  return !Number.isFinite(age) || age > KNOWLEDGE_DRIFT_S
}

function knAge(v) {
  const n = Number(v)
  if (!Number.isFinite(n)) return '—'
  if (n < 90) return `${Math.round(n)} s`
  if (n < 5400) return `${Math.round(n / 60)} min`
  return `${(n / 3600).toFixed(1)} h`
}

function knNum(v) {
  return v == null || !Number.isFinite(Number(v)) ? '—' : Number(v).toLocaleString('de-DE')
}

// Nach einem Reindex ein paar Mal nachladen, bis running_job wieder null ist —
// bricht ab, wenn der Tab verlassen wird (Polling bleibt bewusst tab-lokal).
async function knowledgePollUntilIdle(attempts = 5) {
  for (let i = 0; i < attempts; i++) {
    await new Promise((r) => setTimeout(r, 3000))
    if (tab !== 'knowledge') return
    await loadKnowledge()
    if (!knowledge?.status?.running_job) return
  }
}

async function knowledgeReindex(scope) {
  if (knowledgeBusy) return
  if (scope === 'full' && !confirm('Voll-Reindex starten?\n\nDer komplette Index wird neu aufgebaut — das kann Minuten bis Stunden dauern.')) return
  knowledgeBusy = true
  knowledgeNote = ''
  try {
    await api('/api/knowledge/reindex', { body: { scope } })
    knowledgeNote = scope === 'full' ? 'Voll-Reindex gestartet' : 'Inkrementeller Reindex gestartet'
    knowledgeError = ''
    await loadKnowledge()
    knowledgeBusy = false
    knowledgePollUntilIdle()
  } catch (e) {
    knowledgeError = 'Knowledge: ' + (e?.message || String(e))
    knowledgeBusy = false
  }
}

async function knowledgeRollback() {
  if (knowledgeBusy) return
  if (!confirm('Rollback auf die vorherige Collection starten?')) return
  knowledgeBusy = true
  knowledgeNote = ''
  try {
    await api('/api/knowledge/rollback', { body: {} })
    knowledgeNote = 'Rollback ausgeführt'
    knowledgeError = ''
    await loadKnowledge()
  } catch (e) {
    knowledgeError = 'Knowledge: ' + (e?.message || String(e))
  } finally {
    knowledgeBusy = false
  }
}

async function knowledgeSearch() {
  if (knowledgeSearchBusy) return
  if (!String(knowledgeQuery || '').trim()) {
    knowledgeError = 'Knowledge: Suchbegriff fehlt'
    return
  }
  knowledgeSearchBusy = true
  try {
    knowledgeSearchResult = await api('/api/knowledge/search', { body: { query: knowledgeQuery, top_k: 5 } })
    knowledgeError = ''
  } catch (e) {
    knowledgeError = 'Knowledge: ' + (e?.message || String(e))
  } finally {
    knowledgeSearchBusy = false
  }
}

// Beim Tab-Öffnen frisch laden (laufender Job im Admin-Status mit dabei).
$effect(() => {
  if (tab === 'knowledge') loadKnowledge()
})

function wpSetImageModel(id) {
  wpForm.image_model = id
  const m = (wardrobePanel?.image_models || []).find((x) => x.id === id)
  if (m?.per_image && !(wpForm.image_size in m.per_image)) {
    wpForm.image_size = Object.keys(m.per_image)[0] || ''
  }
}

async function wpSave() {
  if (wpSaveBusy) return
  wpSaveBusy = true
  wpSaveResult = null
  try {
    const prev = wpOriginal || {}
    const body = {}
    if (wpForm.image_model && wpForm.image_model !== prev.image_model) body.image_model = wpForm.image_model
    if (wpForm.image_size && wpForm.image_size !== prev.image_size) body.image_size = wpForm.image_size
    const b = Number(wpForm.budget_monthly)
    if (Number.isFinite(b) && b !== Number(prev.budget_monthly)) body.budget_monthly = b
    if (wpForm.text_model && wpForm.text_model !== prev.text_model) body.text_model = wpForm.text_model
    if (Object.keys(body).length === 0) {
      wpSaveResult = { ok: true, note: 'Keine Änderungen zum Speichern' }
      return
    }
    const res = await api('/api/wardrobe/settings', { body, method: 'POST' })
    const st = res?.settings || res
    if (st && typeof st === 'object' && !Array.isArray(st)) {
      wardrobePanel = {
        ...(wardrobePanel || {}),
        ...(res?.settings ? res : {}),
        settings: { ...(wardrobePanel?.settings || {}), ...st },
      }
    }
    applyWpSettings(wardrobePanel?.settings)
    wpSaveResult = { ok: true, textChanged: 'text_model' in body }
    if (wpSaveResult.textChanged) wpRestartNote = true
  } catch (e) {
    wpSaveResult = { ok: false, error: e?.message || String(e) }
  } finally {
    wpSaveBusy = false
  }
}

function wpSizeList() {
  const m = (wardrobePanel?.image_models || []).find((x) => x.id === wpForm.image_model)
  return m?.per_image ? Object.keys(m.per_image) : ['1K', '2K', '4K']
}

function wpPerImage(m, size) {
  const p = m?.per_image?.[size]
  return p == null ? null : Number(p)
}

function wpPct() {
  const s = wardrobePanel?.usage
  const b = wardrobePanel?.settings?.budget_monthly
  if (!s || !b || b <= 0) return 0
  return Math.min(100, Math.max(2, Math.round((Number(s.month_spent) / Number(b)) * 100)))
}

function wpAmpelClass(a) {
  if (a === 'warn' || a === 'gelb') return 'warn'
  if (a === 'critical' || a === 'blocked' || a === 'rot') return 'blocked'
  return ''
}

function wpMoney(v, digits = 2) {
  return v == null ? '—' : '$' + Number(v).toFixed(digits)
}

function wpDate(iso) {
  if (!iso) return '—'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return String(iso)
  const p2 = (n) => String(n).padStart(2, '0')
  return `${p2(d.getDate())}.${p2(d.getMonth() + 1)}. ${p2(d.getHours())}:${p2(d.getMinutes())}`
}

const wpImageModel = $derived((wardrobePanel?.image_models || []).find((m) => m.id === wpForm.image_model))
const wpTextModel = $derived((wardrobePanel?.text_models || []).find((t) => t.id === wpForm.text_model))

async function runAccountsCheck() {
  accBusy = true
  error = null
  try {
    accStatus = { ...(accStatus || {}), ...(await api('/api/accounts/check', { body: {}, method: 'POST' })) }
    await loadAccounts()
  } catch (e) {
    error = 'Budget: ' + e.message
  } finally {
    accBusy = false
  }
}

// Konto wechseln: dispatcht switch-account.yml; die OpenCode-Services der Container starten neu.
// 409 mit Cooldown → Restzeit aus der Fehlermeldung lesen und „erzwingen" anbieten (force: true).
// Der api-Client wirft nur die Meldung (`data.error`); die Restzeit wird daraus geparsed.
function cooldownMinutesFromMsg(msg) {
  const s = String(msg || '')
  let m = s.match(/(\d+)\s*min/i)
  if (m) return Math.max(1, Math.ceil(Number(m[1])))
  m = s.match(/(\d+)\s*(?:s\b|s(?:ec|ek)?(?:onden)?\b|seconds?\b)/i)
  if (m && Number(m[1]) > 0) return Math.max(1, Math.ceil(Number(m[1]) / 60))
  return null
}

async function postAccountsSwitch(id, force = false) {
  return api('/api/accounts/switch', { body: force ? { id, force: true } : { id } })
}

async function runAccountsSwitch(id) {
  if (!id) return
  if (!confirm(`Konto auf "${id}" wechseln?\n\nDer OpenCode-Service der Container wird neu gestartet — laufende Sessions brechen dabei ab.`)) return
  accBusy = true
  error = null
  try {
    await postAccountsSwitch(id)
    await loadAccounts() // startet bei pending automatisch das 2-s-Polling; keine optimistische Anzeige
  } catch (e) {
    const msg = e?.message || String(e)
    if (accStatus?.switchPending) {
      error = 'Wechsel: es läuft bereits ein Kontowechsel'
    } else if (/cooldown|409/i.test(msg)) {
      const mins = cooldownMinutesFromMsg(msg)
      const rest = mins != null ? `Cooldown aktiv, noch ${mins} min. ` : 'Cooldown aktiv. '
      if (confirm(`${rest}Trotzdem erzwingen?`)) {
        try {
          await postAccountsSwitch(id, true)
          await loadAccounts()
        } catch (e2) {
          error = 'Wechsel (erzwungen): ' + (e2?.message || String(e2))
        }
      } else {
        error = 'Wechsel: ' + msg
      }
    } else {
      error = 'Wechsel: ' + msg
    }
  } finally {
    accBusy = false
  }
}

const WIN_LABELS = { rolling: '5 h', weekly: 'Woche', monthly: 'Monat' }

// Farbe nach Restbudget; Schwellen kommen aus der Config (.opencode/hestia-accounts.jsonc → display)
function barColor(free, display) {
  const warn = display?.warnBelowPercentFree ?? 50
  const crit = display?.criticalBelowPercentFree ?? 10
  return free < crit ? 'var(--err)' : (free < warn ? 'var(--warn)' : 'var(--ok)')
}

function fmtReset(iso) {
  if (!iso) return ''
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return ''
  return 'Reset ' + d.toLocaleString('de-DE', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' })
}

// Wie fmtReset, aber ohne "Reset "-Prefix (für "Leer-Verbrauch ab …")
function fmtWhen(iso) {
  if (!iso) return ''
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return ''
  return d.toLocaleString('de-DE', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' })
}

function fmtTime(ts) {
  if (!ts) return '—'
  const d = new Date(ts * 1000)
  return Number.isNaN(d.getTime()) ? '—' : d.toLocaleTimeString('de-DE', { hour: '2-digit', minute: '2-digit' })
}

// Hermes-Steuerung: SOT (.opencode/hestia-hermes.jsonc) + Health des Containers
function hermesRef(entry) {
  if (!entry) return ''
  return entry.provider && entry.model ? `${entry.provider}/${entry.model}` : (entry.model || '')
}
async function loadHermes() {
  try {
    const st = await api('/api/hermes')
    hermesStatus = st
    const cfg = st?.config || {}
    hermesSel = hermesRef(cfg.primary) || hermesSel
    const fb = cfg.fallback || []
    hermesFb1 = hermesRef(fb[0]) || hermesFb1
    hermesFb2 = hermesRef(fb[1]) || hermesFb2
    hermesPool = !!cfg?.pool?.followActive
    const apiCfg = cfg?.api_server || {}
    hermesApiEnabled = apiCfg.enabled !== false
    hermesApiPort = Number(apiCfg.port) || 8642
    hermesApiHost = apiCfg.host || '0.0.0.0'
    hermesVision = hermesRef(cfg?.auxiliary?.vision) || ''
    hermesError = ''
  } catch (e) {
    // Nicht schlucken: ein Fehler beim Panel-eigenen Aufruf ist etwas anderes als
    // "Hermes nicht erreichbar" und muss unterscheidbar bleiben.
    hermesError = e?.message || String(e)
  }
}

async function runHermesApply() {
  if (!hermesSel) { error = 'Hermes: kein Primary-Modell gewählt'; return }
  const apiPort = Number(hermesApiPort)
  if (!Number.isInteger(apiPort) || apiPort < 1 || apiPort > 65535) {
    error = 'Hermes: API-Server-Port muss eine Zahl zwischen 1 und 65535 sein'; return
  }
  if (!String(hermesApiHost || '').trim()) {
    error = 'Hermes: API-Server-Host darf nicht leer sein'; return
  }
  if (!confirm(`Hermes auf "${hermesSel}" umstellen?\n\nAnwenden aktualisiert /opt/data/config.yaml und startet Hermes neu — laufende Hermes-Sessions brechen dabei ab.`)) return
  hermesBusy = true
  error = null
  try {
    const toEntry = (ref) => ref ? { provider: ref.split('/', 1)[0], model: ref.slice(ref.indexOf('/') + 1) } : null
    const fallback = [hermesFb1, hermesFb2].filter(Boolean).map(toEntry)
    const res = await api('/api/hermes/apply', {
      method: 'POST',
      body: {
        primary: toEntry(hermesSel),
        fallback,
        pool: { followActive: hermesPool },
        api_server: { enabled: hermesApiEnabled, port: apiPort, host: String(hermesApiHost).trim() },
        auxiliary: { vision: hermesVision ? toEntry(hermesVision) : null },
      },
    })
    hermesStatus = { ...(hermesStatus || {}), config: res.config || hermesStatus?.config }
    await loadHermes()
  } catch (e) {
    error = 'Hermes: ' + e.message
  } finally {
    hermesBusy = false
  }
}

// Hermes Voice/Speed (Phase 2): Kandidaten-Benchmark + O19-Telemetrie
// Backend: hestia/backend/hermes_speed.py (GET /api/hermes/speed, POST /run, POST /apply)
async function loadSpeed() {
  try {
    speed = await api('/api/hermes/speed')
    speedError = ''
  } catch (e) {
    speedError = e?.message || String(e)
  }
}

// Referenzen für die manuelle Messung: Kandidaten, sonst Monitoring-Referenzen aus der Config
function speedRefs() {
  const cands = (speed?.state?.candidates || []).map((c) => c.ref).filter(Boolean)
  if (cands.length) return cands
  const mon = speed?.config?.monitoring?.refs || speed?.config?.monitoringRefs
  return Array.isArray(mon) ? mon.filter(Boolean) : []
}

async function runSpeed(mode) {
  if (mode === 'probe' && !speedSel) {
    speedError = 'Speed: kein Kandidat für die Messung gewählt'
    return
  }
  speedBusy = true
  try {
    const body = mode === 'probe' ? { mode, refs: [speedSel], samples: 3 } : { mode }
    await api('/api/hermes/speed/run', { body })
    speedError = ''
    speedRunsLoaded = {} // Rohlauf-Detail beim nächsten Aufklappen neu laden
    // Messung läuft im Backend — Panel erst nach ~1,5 s frisch laden, dann Buttons wieder frei geben
    setTimeout(() => {
      loadSpeed()
      speedBusy = false
    }, 1500)
  } catch (e) {
    speedError = 'Speed: ' + (e?.message || String(e))
    speedBusy = false
  }
}

async function applySpeed(ref) {
  if (!ref) return
  if (!confirm(`"${ref}" als Hermes-Primary übernehmen?\n\nHermes wird neu gestartet, laufende Sessions brechen ab.`)) return
  speedBusy = true
  try {
    await api('/api/hermes/speed/apply', { body: { ref } })
    speedError = ''
    await loadHermes()
    await loadSpeed()
  } catch (e) {
    speedError = 'Speed: ' + (e?.message || String(e))
  } finally {
    speedBusy = false
  }
}

// ── Modell-Wächter (GET /api/model-health, Alias /api/hermes/model-health) ──
// Backend: hestia/backend/model_watch.py → state(). Der Wächter bewertet den
// echten Hermes-Log-Verkehr, sperrt schlimme Modelle (Quarantäne) und plant im
// Dry-Run-Fenster Änderungen nur als „pending". Die Karte ist rein lesend.
let modelHealth = $state(null)
let modelHealthError = $state('')

async function loadModelHealth() {
  try {
    modelHealth = await api('/api/model-health')
    modelHealthError = ''
  } catch (e) {
    modelHealthError = e?.message || String(e)
  }
}

// Gespeicherte Zeitstempel sind UTC-Sekunden "YYYY-MM-DDTHH:MM:SS" (ohne Z) —
// ohne Suffix würde new Date() sie als Lokalzeit lesen, also 'Z' anhängen.
function mwTs(v) {
  if (!v) return '—'
  const s = String(v)
  const d = new Date(/[Z+]/.test(s) ? s : s + 'Z')
  return Number.isNaN(d.getTime())
    ? s
    : d.toLocaleString('de-DE', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' })
}

function mwMs(v) {
  const n = Number(v)
  return Number.isFinite(n) ? `${Math.round(n)} ms` : '—'
}

// p95/p50 gegen die Schwellen werten (Badge-Farbe der Stats-Zelle)
function mwLatClass(m, key) {
  const v = Number(m?.[key])
  const thr = Number(modelHealth?.thresholds?.[key === 'p95Ms' ? 'p95Ms' : 'p50Ms'])
  if (!Number.isFinite(v) || !Number.isFinite(thr)) return ''
  return v > thr ? 'warn' : ''
}

const MW_STATUS_LABEL = { ok: 'ok', degraded: 'degradiert', blocked: 'gesperrt' }

// Formatier-Helfer für die Speed-Karte (p50-Werte können Zahl oder {p50,p95} sein)
function speedP50(v) {
  if (v == null) return null
  return typeof v === 'number' ? v : (v.p50 ?? null)
}
function speedMs(v) {
  const n = speedP50(v)
  return n == null ? '—' : `${Math.round(n)} ms`
}
function speedNum(v) {
  return v == null || Number.isNaN(Number(v)) ? '—' : Number(v).toLocaleString('de-DE')
}
function speedTs(v) {
  if (!v) return '—'
  return typeof v === 'number' ? fmtTime(v) : String(v)
}
function speedInterval(v) {
  const n = Number(v)
  if (!Number.isFinite(n) || n <= 0) return '—'
  return n >= 48 && n % 24 === 0 ? `${Math.round(n / 24)} d` : `${Math.round(n)} h`
}
function speedNextDue() {
  const times = (speed?.state?.candidates || [])
    .filter((c) => c?.status === 'monitoring')
    .map((c) => Date.parse(c?.schedule?.nextProbeAt || ''))
    .filter((n) => Number.isFinite(n))
  return times.length ? new Date(Math.min(...times)).toISOString() : null
}

// ── Speed-Transparenz: Archiv, Rohläufe, Auto-Apply ─────────────────────────

// Archiv-Liste: nach archivedAt absteigend (neueste oben)
const speedArchive = $derived(
  [...(speed?.state?.archive || [])].sort((a, b) =>
    String(b?.archivedAt || '').localeCompare(String(a?.archivedAt || '')))
)

// Konfigurierter Slow-Schwellenwert (Fallback 4000 ms)
function speedSlowMs() {
  return Math.round(Number(speed?.config?.slowP95Ms) || 4000)
}

// Früheste Wiederaufnahme unter den Archiv-Einträgen (Epoch-ms oder null)
function speedEarliestRecheck() {
  const times = (speed?.state?.archive || [])
    .map((c) => Date.parse(c?.recheckAfter || c?.schedule?.nextProbeAt || ''))
    .filter((n) => Number.isFinite(n))
  return times.length ? Math.min(...times) : null
}

// Archiv-Grund bevorzugt aus reason (error/slow/ok), sonst aus Fehlern/p95 ableiten
function speedArchiveReason(c) {
  const r = c?.reason || c?.archiveReason
  const slowMs = speedSlowMs()
  if (r === 'slow') return `zu langsam (p95 ≥ ${slowMs} ms)`
  if (r === 'ok') return 'Bestand (Platz für neue Kandidaten)'
  if (r === 'error') return 'Messfehler/Verbindung'
  if (Number(c?.errors) > 0) return 'Messfehler/Verbindung'
  const p95 = Number(typeof c?.totalMs === 'object' ? c?.totalMs?.p95 : c?.totalMs)
  if (Number.isFinite(p95) && p95 >= slowMs) return `zu langsam (p95 ≥ ${slowMs} ms)`
  return 'Bestand (Platz für neue Kandidaten)'
}

// p95 aus einem Messwert ziehen ({p50,p95} oder Zahl)
function speedP95(v) {
  return typeof v === 'object' && v !== null ? (v.p95 ?? null) : (v ?? null)
}

// Einzelwert als Millisekunden-Text (— bei fehlendem/ungültigem Wert)
function speedMsVal(v) {
  const n = Number(v)
  return Number.isFinite(n) ? `${Math.round(n)} ms` : '—'
}

// Messmodus lesbar machen
function speedRunMode(m) {
  return { discovery: 'Discovery', monitoring: 'Monitoring', probe: 'Probe' }[m] || (m || '—')
}

// Rohläufe eines Modells: erster Klick lädt lazy über GET /speed/runs, zweiter schließt
async function toggleSpeedRuns(ref) {
  if (!ref) return
  if (speedRunsOpen === ref) {
    speedRunsOpen = ''
    speedRunsError = ''
    return
  }
  speedRunsOpen = ref
  speedRunsError = ''
  if (speedRunsLoaded[ref]) return // schon geladen (Cache)
  speedRunsBusy = ref
  try {
    const runs = await api('/api/hermes/speed/runs?ref=' + encodeURIComponent(ref) + '&limit=30')
    speedRunsLoaded = { ...speedRunsLoaded, [ref]: Array.isArray(runs) ? runs : [] }
  } catch (e) {
    speedRunsError = 'Speed-Rohläufe: ' + (e?.message || String(e))
  } finally {
    speedRunsBusy = ''
  }
}

load()
loadRolloutStatus()
loadFailover()
loadAccounts()
loadHermes()
loadSpeed()
loadSuggestStatus()
loadDcp()
loadModelHealth()
loadWardrobe()
setInterval(loadHermes, 60000)
setInterval(loadSpeed, 60000)
setInterval(loadModelHealth, 60000)
setInterval(loadSuggestStatus, 60000)
setInterval(loadGateway, 60000)
</script>

<header>
  <div class="brand">
    <img src="/hestia.svg" alt="Hestia" width="34" height="34" />
    <div>
      <h1>Hestia</h1>
      <span class="muted">OpenCode Model Panel · Fast / Medium / Heavy · CI/CD-Rollout</span>
    </div>
  </div>
  <div class="status">
    {#if health}
      <span class="badge {health.status === 'ok' ? 'active' : 'err'}">{health.status}</span>
    {/if}
    <button onclick={() => (pwOpen = !pwOpen)}>🔐</button>
  </div>
</header>

{#if pwOpen}
  <div class="card">
    <h2>Authentifizierung</h2>
    <form onsubmit={(e) => { e.preventDefault(); setPassword(pwInput); pwOpen = false; load() }}>
      <input type="password" bind:value={pwInput} placeholder="Hestia-Passwort" style="width:260px" />
      <button type="submit">Speichern</button>
    </form>
    <p class="muted">Passwort liegt nur in deinem Browser (sessionStorage).</p>
  </div>
{/if}

{#if error}<div class="card errbox">⚠️ {error}</div>{/if}

<!-- Wechsel-Fortschritt: global sichtbar (auch im Hermes-Tab) — zusätzlich gerendert in der Budget-Karte -->
{#snippet switchPendingNote()}
  {#if accStatus?.switchPending}
    {@const p = accStatus.switchPending}
    {@const cur = SWITCH_PHASES.indexOf(p.phase)}
    <div class="card switchNote" class:done={p.phase === 'done'} class:failed={p.phase === 'failed'}>
      <div class="switchPhases" aria-hidden="true">
        {#each SWITCH_PHASES as ph, i (ph)}
          <span class="switchPhase"
            class:active={p.phase === ph}
            class:past={p.phase !== 'failed' && cur > i}>{ph}</span>
        {/each}
        {#if p.phase === 'failed'}<span class="switchPhase failed">failed</span>{/if}
      </div>
      <p class="switchText">
        {#if p.phase === 'dispatch'}
          Wechsel zu <span class="mono">{p.target}</span> wird angestoßen …
        {:else if p.phase === 'ci'}
          CI-Workflow läuft (Run #{p.runNumber ?? '—'}) …
          {#if p.runUrl}· <a href={p.runUrl} target="_blank" rel="noreferrer">Log ansehen</a>{/if}
        {:else if p.phase === 'verify'}
          Verifikation der Container läuft …
        {:else if p.phase === 'done'}
          ✓ {p.target} ist aktiv (verifiziert)
        {:else}
          ✗ Wechsel fehlgeschlagen: {p.error || 'unbekannter Fehler'}
          {#if p.runUrl}· <a href={p.runUrl} target="_blank" rel="noreferrer">Log ansehen</a> · {/if}
          der bisherige Account bleibt aktiv
        {/if}
        {#if p.elapsed}· {durText(p.elapsed)}{/if}
      </p>
    </div>
  {/if}
{/snippet}
{@render switchPendingNote()}

<div class="tabBar" role="tablist" aria-label="Panel-Bereich">
  <button class="tab" class:tabOpen={tab === 'opencode'} role="tab"
    aria-selected={tab === 'opencode'} onclick={() => setTab('opencode')}>OpenCode</button>
  <button class="tab tabHermes" class:tabOpen={tab === 'hermes'} role="tab"
    aria-selected={tab === 'hermes'} onclick={() => setTab('hermes')}>Hermes</button>
  <button class="tab tabWardrobe" class:tabOpen={tab === 'wardrobe'} role="tab"
    aria-selected={tab === 'wardrobe'} onclick={() => setTab('wardrobe')}>Wardrobe</button>
  <button class="tab tabGateway" class:tabOpen={tab === 'gateway'} role="tab"
    aria-selected={tab === 'gateway'} onclick={() => setTab('gateway')}>KI-Gateway</button>
  <button class="tab tabKnowledge" class:tabOpen={tab === 'knowledge'} role="tab"
    aria-selected={tab === 'knowledge'} onclick={() => setTab('knowledge')}>Knowledge</button>
</div>

<!-- gemeinsame Vorschlags-Darstellung (manueller Lauf + gespeicherter Automatik-Vorschlag) -->
{#snippet suggestTable(res, btnLabel = '↓ In den Editor übernehmen')}
  {#if res.reasoning}<p class="muted">{res.reasoning}</p>{/if}
  {#if res.warnings?.length}
    <p class="muted fbHint warn">Vom Modell verworfen (nicht im Katalog verfügbar): {res.warnings.join(' · ')}</p>
  {/if}
  <table>
    <thead><tr><th>Tier</th><th>Wahl</th><th>Modell</th><th>Preis in/out $/M</th><th>Variante</th><th>Begründung</th></tr></thead>
    <tbody>
      {#each ['fast', 'medium', 'heavy'] as tier}
        {@const paid = res[tier]?.paid}
        {@const free = res[tier]?.free}
        {@const fb = res[tier]?.fallback}
        <tr class={!useFree[tier] ? 'rowActive' : ''}>
          <td rowspan={(free || fb) ? 2 : 1} class="tierCell">{TIER_INFO[tier].title}</td>
          <td>
            <button class="chip {!useFree[tier] ? 'chipActive' : ''}" onclick={() => (useFree[tier] = false)}>
              bezahlt
            </button>
          </td>
          <td class="mono">{paid?.model}</td>
          <td>{priceText(paid?.model || '')}</td>
          <td class="muted">{paid?.variant || '—'}</td>
          <td class="muted">{paid?.reason}</td>
        </tr>
        {#if free}
          <tr class={useFree[tier] ? 'rowActive' : ''}>
            <td>
              <button class="chip {useFree[tier] ? 'chipActive' : ''}" onclick={() => (useFree[tier] = true)}>
                gratis
              </button>
            </td>
            <td class="mono">{free.model}</td>
            <td>{priceText(free.model)}</td>
            <td class="muted">{free.variant || '—'}</td>
            <td class="muted">{free.reason}</td>
          </tr>
        {/if}
        {#if fb}
          <tr>
            <td class="muted">🛡 Ausfall</td>
            <td class="mono">{fb.model}</td>
            <td>{priceText(fb.model || '')}</td>
            <td class="muted">{fb.variant || '—'}</td>
            <td class="muted">{fb.reason}</td>
          </tr>
        {/if}
      {/each}
    </tbody>
  </table>
  <div class="row">
    <button onclick={() => acceptSuggestion(res)}>{btnLabel}</button>
  </div>
{/snippet}

{#if tab === 'opencode'}
<div class="card">
  <h2>Aktive Tier-Konfiguration</h2>
  {#if config}
    <table>
      <thead><tr><th>Tier</th><th>Modell</th><th>Variante</th><th>Preis in/out $/M</th></tr></thead>
      <tbody>
        {#each ['fast', 'medium', 'heavy'] as tier}
          <tr>
            <td>{TIER_INFO[tier].title}</td>
            <td class="mono">{config.tiers?.[tier]?.model || '—'}</td>
            <td class="muted">{config.tiers?.[tier]?.variant || '—'}</td>
            <td>{priceText(config.tiers?.[tier]?.model || '')}</td>
          </tr>
          {#if tier === 'medium' && config.primaryAgents}
            {#each ['build', 'plan'] as agent}
              {@const pa = config.primaryAgents[agent]}
              {#if pa?.model}
                <tr>
                  <td class="subLabel">↳ {agent === 'build' ? 'Build' : 'Plan'}
                    <span class="badge">{pa.manual ? 'manuell' : 'hergeleitet'}</span>
                  </td>
                  <td class="mono">{pa.model}</td>
                  <td class="muted">{pa.variant || '—'}</td>
                  <td>{priceText(pa.model)}</td>
                </tr>
              {/if}
            {/each}
          {/if}
        {/each}
      </tbody>
    </table>
    {#if config.html_url}
      <p class="muted">
        Letzter Commit:
        <a href={config.html_url} target="_blank" rel="noreferrer">{config.sha?.slice(0, 8)}</a>
        · Preset: {config.activePreset} · Rollout via CI/CD (validate → Coder-Restart)
      </p>
    {/if}
  {:else}<p class="muted">Lade Konfiguration…</p>{/if}
</div>
{/if}

{#if tab === 'hermes'}
<div class="tabWrap hermes">
  <p class="hermesNote">Hermes läuft als eigener Agent-Container; Änderungen hier betreffen nur Hermes.</p>

<div class="card">
  <h2>
    Hermes — Modell/Provider
    <label class="muted" style="font-weight:400; margin-left:12px">
      {#if hermesStatus?.reachable && hermesStatus?.health?.ok}
        <span class="badge active">ok</span>
      {:else if hermesStatus?.reachable}
        <span class="badge warn">health: {hermesStatus?.health?.error || 'kein ok'}</span>
      {:else if hermesError}
        <span class="badge err">Panel-Aufruf fehlgeschlagen: {hermesError}</span>
      {:else}
        <span class="badge err">nicht erreichbar</span>
      {/if}
      {#if hermesStatus?.health?.version}<span class="mono muted">v{hermesStatus.health.version}</span>{/if}
      · SOT: <span class="mono">.opencode/hestia-hermes.jsonc</span>
      · Workflow: <span class="mono">{hermesStatus?.workflow || '—'}</span>
    </label>
  </h2>

  <div class="row" style="margin-top:0">
    <label>Primary&nbsp;
      <select bind:value={hermesSel} disabled={hermesBusy}>
        <option value="" disabled>Modell wählen…</option>
        {#each goModels as m}
          <option value={m.ref}>{m.name} · {m.modelID} · {priceText(m.ref)}{isFree(m.ref) ? ' · gratis' : ''}</option>
        {/each}
      </select>
    </label>
  </div>
  <div class="row">
    <label>Fallback 1&nbsp;
      <select bind:value={hermesFb1} disabled={hermesBusy}>
        <option value="">— keiner —</option>
        {#each goModels as m}
          <option value={m.ref}>{m.name} · {m.modelID}</option>
        {/each}
      </select>
    </label>
    <label>Fallback 2&nbsp;
      <select bind:value={hermesFb2} disabled={hermesBusy}>
        <option value="">— keiner —</option>
        {#each goModels as m}
          <option value={m.ref}>{m.name} · {m.modelID}</option>
        {/each}
      </select>
    </label>
  </div>
  <div class="row">
    <label title="auxiliary.vision">Bilder ansehen&nbsp;
      <select bind:value={hermesVision} disabled={hermesBusy}>
        <option value="">— keiner —</option>
        {#each visionModels as m}
          <option value={m.ref}>{m.providerID} · {m.name} · {m.modelID}</option>
        {/each}
      </select>
    </label>
    <span class="muted">Hilfsmodell für Fotos — das Hauptmodell muss selbst keine Bilder können</span>
  </div>
  <div class="row">
    <label>
      <input type="checkbox" bind:checked={hermesPool} disabled={hermesBusy} />
      Abo folgt dem aktiven Konto
    </label>
    <label title="API_SERVER_ENABLED">
      <input type="checkbox" bind:checked={hermesApiEnabled} disabled={hermesBusy} />
      API-Server an
    </label>
    <label title="API_SERVER_PORT">
      Port
      <input type="number" min="1" max="65535" step="1" bind:value={hermesApiPort}
        disabled={hermesBusy || !hermesApiEnabled} style="width:96px" />
    </label>
    <label title="API_SERVER_HOST">
      Host
      <input type="text" bind:value={hermesApiHost} placeholder="0.0.0.0"
        disabled={hermesBusy || !hermesApiEnabled} style="width:130px" />
    </label>
    <span class="muted">
      Restart: {hermesStatus?.config?.restart === false ? 'nein' : 'ja'} ·
      Workflow {hermesStatus?.workflow || '—'} schreibt config.yaml/.env und startet Hermes neu
    </span>
  </div>
  <div class="row">
    <span class="muted">Profile:
      {#if !Object.keys(hermesStatus?.config?.profiles || {}).length}
        <span class="mono">nur das Default-Profil</span>
      {:else}
        {#each Object.entries(hermesStatus.config.profiles) as [name, prof]}
          <span class="badge">{name}</span>
          <span class="mono">
            {prof?.primary?.provider || '—'}/{prof?.primary?.model || '—'}
          </span>
          · {(prof?.fallback || []).length} Fallback
          · {prof?.pool?.followActive ? 'Pool folgt aktivem Konto' : 'Pool fest'}
          {#if !prof?.enabled}<span class="badge warn">deaktiviert</span>{/if}
          <br />
        {/each}
      {/if}
    </span>
  </div>
  <div class="row">
    <button class="primary" onclick={runHermesApply} disabled={hermesBusy || !hermesSel}>
      {hermesBusy ? 'Wende an …' : 'Speichern & anwenden'}
    </button>
    {#if hermesStatus?.configError}<span class="muted" style="color:var(--err)">⚠ {hermesStatus.configError}</span>{/if}
  </div>
  <p class="muted" style="margin-top:8px">
    Anwenden aktualisiert <span class="mono">/opt/data/config.yaml</span> und startet Hermes neu
    (laufende Hermes-Sessions brechen ab). SOT: <span class="mono">.opencode/hestia-hermes.jsonc</span>.
    Weitere Profile (schreibgeschützt) bekommen ihre eigenen Dateien unter <span class="mono">/opt/data/profiles/&lt;name&gt;/</span>.
  </p>
</div>



<div class="card">
  <h2>
    Hermes — Voice/Speed
    <label class="muted" style="font-weight:400; margin-left:12px">
      {#if speed?.auto}
        <span class="badge active">Auto an</span>
      {:else if speed}
        <span class="badge">Auto aus</span>
      {/if}
      {#if !speed}
        <span class="badge">lädt …</span>
      {:else if speed.running?.running}
        <span class="badge active">läuft: {speed.running.mode || '…'}</span>
      {:else}
        <span class="badge">idle</span>
      {/if}
      {#if speed?.running?.error}
        <span class="badge err">⚠ {speed.running.error}</span>
      {/if}
      · letzter Lauf: <span class="mono">{speedTs(speed?.lastRun)}</span>
      {#if speedNextDue()}
        · nächste Probe: <span class="mono">{speedTs(speedNextDue())}</span>
      {/if}
      {#if speed?.telemetry}
        {#if speed.telemetry.available}
          <span class="badge active">O19-Telemetrie</span>
        {:else}
          <span class="badge warn">O19-Telemetrie: keine Daten</span>
        {/if}
      {/if}
      {#if speedBusy}<span class="muted">· Arbeit läuft …</span>{/if}
    </label>
  </h2>

  {#if speedError}<p><span class="badge err">⚠ {speedError}</span></p>{/if}

  {#if speed?.recommendation}
    <div class="row">
      <span>
        Empfehlung: <span class="mono">{speed.recommendation.ref}</span>
        · Total p50 {speedMs(speed.recommendation.totalMs)}
        · TTFB p50 {speedMs(speed.recommendation.ttfbMs)}
        · Score {speed.recommendation.score ?? '—'}
      </span>
      <button class="primary" onclick={() => applySpeed(speed.recommendation.ref)}
        disabled={speedBusy || speed?.running?.running}>
        Übernehmen
      </button>
      <span class="muted" style="color:var(--warn)">⚠ Übernehmen startet Hermes neu — laufende Sessions brechen ab.</span>
    </div>
    {#if speed?.state?.lastApplied?.ref && speed?.recommendation?.ref !== speed.state.lastApplied.ref}
      {@const prim = (speed?.state?.candidates || []).find((c) => c.ref === speed.state.lastApplied.ref)}
      <p class="muted" style="margin-top:6px">
        Challenger <span class="mono">{speed.recommendation.ref}</span>:
        Score {speed.recommendation.score ?? '—'} statt {prim?.score ?? '—'} (±{Math.abs((Number(prim?.score) - Number(speed.recommendation.score)) / Number(prim?.score) * 100).toFixed(1)} %)
      </p>
    {/if}
  {:else if speed}
    <p class="muted">Kein Kandidat hat die Gates bestanden (Messfehler oder p95 ≥ {speedSlowMs()} ms) → siehe Archiv.</p>
  {:else}
    <p class="muted">Noch keine Empfehlung.</p>
  {/if}

  <div class="row">
    <button title="Nur fällige Monitoring-Kandidaten messen" onclick={() => runSpeed('monitoring')}
      disabled={speedBusy || speed?.running?.running}>
      Monitoring messen
    </button>
    <button title="Gratis-Provider komplett suchen" onclick={() => runSpeed('discovery')}
      disabled={speedBusy || speed?.running?.running}>
      Discovery
    </button>
    <label>
      Kandidat&nbsp;
      <select bind:value={speedSel} disabled={speedBusy || speed?.running?.running}>
        <option value="" disabled>wählen…</option>
        {#each speedRefs() as r}<option value={r}>{r}</option>{/each}
      </select>
    </label>
    <button title="Nur das gewählte Modell messen" onclick={() => runSpeed('probe')}
      disabled={speedBusy || speed?.running?.running || !speedSel}>
      Gewähltes messen
    </button>
  </div>

  <p class="muted" style="margin-top:6px">
    Aktuell Primary: <span class="mono">{speed?.state?.lastApplied?.ref || '—'}</span>
    {#if speed?.state?.lastApplied?.at}· gesetzt <span class="mono">{speedTs(speed.state.lastApplied.at)}</span>{/if}
    · Quelle: Hermes-SOT
    · Letzte Discovery <span class="mono">{speedTs(speed?.state?.checkedAt)}</span>
    {#if speedNextDue()}· Nächste Messung <span class="mono">{speedTs(speedNextDue())}</span>{/if}
  </p>

  <p class="muted" style="margin-top:6px">
    Adaptiv: neue Modelle sofort, danach 24 h Basis. Nach
    {speed?.config?.stableRuns ?? 3} stabilen Messungen in Folge verdoppelt sich der
    Abstand (24 → 48 → 96 → 168 h); bei Drift oder Fehlern zurück auf 24 h.
    Automatisch werden nur fällige Kandidaten gemessen.
  </p>

  {#if speed?.config?.autoApply}
    <p class="muted" style="margin-top:6px">
      Auto-Apply: nur kostenlose Modelle ab {Math.round((Number(speed?.config?.autoApplyMinGain) || 0.15) * 100)} % Score-Verbesserung.
      {#if speed?.state?.lastApplied?.auto}
        · zuletzt automatisch angewendet am <span class="mono">{speedTs(speed.state.lastApplied.at)}</span>
        (Gain {Math.round((Number(speed?.state?.lastApplied?.gain) || 0) * 100)} %)
      {/if}
    </p>
  {/if}

  {#if (speed?.state?.candidates || []).length}
    <table>
      <thead><tr><th>Modell</th><th>Free</th><th>Score</th><th>TTFT p50/p95</th><th>Total p50/p95</th><th>Fehler</th><th>Läufe</th><th>Letzte Messung</th><th>Status</th><th>Nächste Messung</th></tr></thead>
      <tbody>
        {#each speed.state.candidates.slice(0, 50) as c}
          <tr style="cursor:pointer" onclick={() => toggleSpeedRuns(c.ref)}
            title="Rohläufe {speedRunsOpen === c.ref ? 'schließen' : 'anzeigen'}">
            <td class="mono">{speedRunsOpen === c.ref ? '▼' : '▶'} {c.ref}</td>
            <td>{#if c.free}<span class="badge active">gratis</span>{:else}<span class="badge">bezahlt</span>{/if}</td>
            <td>{c.score ?? '—'}</td>
            <td>{speedMsVal(speedP50(c.ttfbMs))} / {speedMsVal(speedP95(c.ttfbMs))}</td>
            <td>{speedMsVal(speedP50(c.totalMs))} / {speedMsVal(speedP95(c.totalMs))}</td>
            <td>{c.errors ?? 0}</td>
            <td>{c.runs ?? 0}</td>
            <td class="muted">{speedTs(c.lastProbe)}</td>
            <td>{#if c.status === 'monitoring'}<span class="badge active">{c.status}</span>{:else}<span class="badge">{c.status || '—'}</span>{/if}</td>
            <td class="muted">{speedTs(c.schedule?.nextProbeAt)}</td>
          </tr>
          {#if speedRunsOpen === c.ref}
            <tr>
              <td colspan="10" style="padding:8px 12px 12px">
                <div>
                  {#if speedRunsBusy === c.ref}
                    <span class="muted">Rohlauf-Historie laden …</span>
                  {:else if speedRunsError}
                    <p><span class="badge err">⚠ {speedRunsError}</span></p>
                  {:else if !(speedRunsLoaded[c.ref] || []).length}
                    <span class="muted">Keine Rohlauf-Historie — die SQLite-History ist leer oder das Modell wurde noch nicht gemessen.</span>
                  {:else}
                    <table>
                      <thead><tr><th>Zeit</th><th>Modus</th><th>Samples</th><th>TTFT p50/p95</th><th>Total p50/p95</th><th>Fehler</th><th>OK</th><th>Score</th></tr></thead>
                      <tbody>
                        {#each speedRunsLoaded[c.ref] as r}
                          <tr>
                            <td class="mono">{speedTs(r.ts)}</td>
                            <td>{speedRunMode(r.mode)}</td>
                            <td>{speedNum(r.samples)}</td>
                            <td>{speedMsVal(r.ttfbP50)} / {speedMsVal(r.ttfbP95)}</td>
                            <td>{speedMsVal(r.totalP50)} / {speedMsVal(r.totalP95)}</td>
                            <td>{r.errors ?? 0}</td>
                            <td>{#if r.ok}<span class="badge active">ja</span>{:else}<span class="badge warn">nein</span>{/if}</td>
                            <td>{r.score ?? '—'}</td>
                          </tr>
                        {/each}
                      </tbody>
                    </table>
                  {/if}
                </div>
              </td>
            </tr>
          {/if}
        {/each}
      </tbody>
    </table>
    {#if (speed.state.candidates || []).length > 50}
      <p class="muted" style="margin-top:4px">zeigt 50 von {speed.state.candidates.length} Kandidaten.</p>
    {/if}
  {:else if speed}
    <div>
      <p>
        {#if speed?.running?.error}
          <span class="badge err">⚠ Grund: {speed.running.error}</span>
        {:else}
          <span class="badge">kein Fehler beim letzten Lauf</span>
        {/if}
      </p>
      <p class="muted" style="margin-top:8px">
        Keine Kandidaten im Speed-Regal — {speedArchive.length} Einträge im Archiv
        {#if speedEarliestRecheck()}· früheste Wiederaufnahme <span class="mono">{speedTs(speedEarliestRecheck())}</span>{/if}
        · letzte Discovery <span class="mono">{speedTs(speed?.state?.checkedAt)}</span>
      </p>
      <button class="primary" onclick={() => runSpeed('discovery')}
        disabled={speedBusy || speed?.running?.running}>
        Jetzt Discovery starten
      </button>
    </div>
  {:else}
    <p class="muted">Noch keine Messungen — starte „Monitoring messen“ oder „Discovery“.</p>
  {/if}

  {#if speed && speedArchive.length}
    <h3 style="margin:18px 0 6px">Archiv ({speedArchive.length})</h3>
    <table>
      <thead><tr><th>Modell</th><th>Archiviert</th><th>Grund</th><th>Total p95</th><th>Wiederaufnahme</th></tr></thead>
      <tbody>
        {#each speedArchive as c, i (c?.ref ?? i)}
          <tr>
            <td class="mono">{c.ref}</td>
            <td class="muted">{speedTs(c.archivedAt)}</td>
            <td>{speedArchiveReason(c)}</td>
            <td>{speedMsVal(speedP95(c.totalMs))}</td>
            <td class="muted">{speedTs(c.recheckAfter || c.schedule?.nextProbeAt)}</td>
          </tr>
        {/each}
      </tbody>
    </table>
  {/if}

  <div class="row">
    <span class="muted">O19-Telemetrie ({speed?.telemetry?.windowHours ?? 24} h):</span>
    {#if speed?.telemetry?.available}
      <span class="mono">
        {speedNum(speed.telemetry.totals?.requests)} Requests ·
        {speedNum(speed.telemetry.totals?.inputTokens)} Input-Tok ·
        {speedNum(speed.telemetry.totals?.outputTokens)} Output-Tok ·
        {Number(speed.telemetry.totals?.costUsd ?? 0).toFixed(2)} $
      </span>
    {:else if speed}
      <span class="muted">{speed.telemetry?.reason || speed.telemetry?.error || 'nicht verfügbar'}</span>
    {:else}
      <span class="muted">lädt …</span>
    {/if}
  </div>
  {#if speed?.telemetry?.available && (speed.telemetry.models || []).length}
    <div class="row">
      <span class="muted">Top-Modelle:</span>
      {#each speed.telemetry.models.slice(0, 5) as m}
        <span class="badge">
          {m.provider ? m.provider + '/' : ''}{m.model} ·
          {speedNum(m.requests)} · {Number(m.costUsd ?? 0).toFixed(2)} $
        </span>
      {/each}
    </div>
  {/if}
</div>

<div class="card">
  <h2>
    Modell-Wächter — Hermes-Verkehr
    <label class="muted" style="font-weight:400; margin-left:12px">
      {#if !modelHealth}
        <span class="badge">lädt …</span>
      {:else if !modelHealth.enabled}
        <span class="badge warn">inaktiv (HESTIA_MODEL_WATCH=0)</span>
      {:else if modelHealth.mode === 'auto'}
        <span class="badge active">Auto</span>
      {:else}
        <span class="badge warn">Dry-Run bis {mwTs(modelHealth.enforceFrom)}</span>
      {/if}
      {#if modelHealthError}<span class="badge err">⚠ {modelHealthError}</span>{/if}
      · Fenster {modelHealth?.windowHours ?? '—'} h
      · Übergänge>{'>'}12: <span class="mono">{modelHealth?.turns?.turnsOver12 ?? '—'}</span>
      (max. <span class="mono">{modelHealth?.turns?.maxToolTurns ?? '—'}</span>)
    </label>
  </h2>

  {#if modelHealth?.error}
    <p><span class="badge err">⚠ Wächter: {modelHealth.error}</span></p>
  {/if}

  <div class="row">
    <span class="muted">Sperrliste ({(modelHealth?.blocked || []).length}):</span>
    {#if !modelHealth}
      <span class="muted">lädt …</span>
    {:else if !(modelHealth.blocked || []).length}
      <span class="badge active">keine Sperren</span>
    {:else}
      {#each modelHealth.blocked as b}
        <span class="badge err" title="bis {mwTs(b.until)}">
          {b.provider ? b.provider + '/' : ''}{b.model} — {b.reason || 'Grund unbekannt'}
          (bis {mwTs(b.until)})
        </span>
      {/each}
    {/if}
  </div>

  <div class="row">
    <span class="muted">Ausstehende Änderungen ({(modelHealth?.pending || []).length}):</span>
    {#if !modelHealth}
      <span class="muted">lädt …</span>
    {:else if !(modelHealth.pending || []).length}
      <span class="muted">keine</span>
    {:else}
      {#each modelHealth.pending as p}
        <span class="badge" title="Grund: {p.reason || ''}">
          <span class="mono">{p.kind}</span>: <span class="mono">{p.from || '—'}</span> →
          <span class="mono">{p.to || '—'}</span>
        </span>
      {/each}
    {/if}
  </div>

  {#if modelHealth && (modelHealth.models || []).length}
    <table>
      <thead><tr><th>Modell</th><th>Calls</th><th>p50</th><th>p95</th><th>Stalls</th><th>Fehler</th><th>Status</th></tr></thead>
      <tbody>
        {#each [...modelHealth.models]
          .sort((a, b) => (Number(b.p95Ms) || 0) - (Number(a.p95Ms) || 0))
          .slice(0, 10) as m}
          <tr>
            <td class="mono">{m.ref}</td>
            <td>{m.calls ?? '—'}</td>
            <td class={mwLatClass(m, 'p50Ms')}>{mwMs(m.p50Ms)}</td>
            <td class={mwLatClass(m, 'p95Ms')}>{mwMs(m.p95Ms)}</td>
            <td>{m.stalls ?? 0}</td>
            <td>{m.errors ?? 0}</td>
            <td>
              {#if m.status === 'blocked'}<span class="badge err">{MW_STATUS_LABEL[m.status] || m.status}</span>
              {:else if m.status === 'degraded'}<span class="badge warn">{MW_STATUS_LABEL[m.status] || m.status}</span>
              {:else}<span class="badge active">{MW_STATUS_LABEL[m.status] || m.status}</span>{/if}
              {#if m.blockedUntil}<span class="muted">bis {mwTs(m.blockedUntil)}</span>{/if}
            </td>
          </tr>
        {/each}
      </tbody>
    </table>
  {:else if modelHealth}
    <p class="muted">Keine Modell-Metriken im Fenster — Hermes-Verkehr sammelt sich.</p>
  {/if}

  <p class="muted" style="margin-top:6px">
    Quelle: Agent-Log des Hermes-Containers (keine Inhalte, nur Metriken).
    Dry-Run: Änderungen werden nur als „pending" geplant; ab
    <span class="mono">{mwTs(modelHealth?.enforceFrom) || '—'}</span> wendet der Wächter sie selbst an
    (Cooldown {modelHealth?.thresholds?.cooldownHours ?? '—'} h, Quarantäne
    {modelHealth?.thresholds?.quarantineHours ?? '—'} h).
  </p>
</div>
</div>
{/if}

{#if tab === 'opencode'}
<div class="card">
  <h2>DCP — Kontext-Kompaktierung (Schwellenwerte)</h2>
  <p class="muted">
    Dynamic Context Pruning: ab welcher Token-Zahl der Kontext kompaktiert wird.
    Hart = ab dieser Zahl wird kompaktiert; Weich = darunter nur sanfte Nudges.
    Wirkt nach dem nächsten Container-Restart (Rollout). SOT: <span class="mono">.opencode/dcp.jsonc</span>.
  </p>
  <div class="row">
    <label class="foCheck" style="display:inline-flex; align-items:center; gap:6px; font-weight:600;">
      <input type="checkbox" bind:checked={dcpForm.enabled} disabled={dcpSaveBusy} style="width:1.2rem; height:1.2rem;" />
      DCP {dcpForm.enabled ? 'aktiv' : 'deaktiviert'}
    </label>
    <label>
      Hart (maxContextLimit)
      <input type="number" min="0" step="1000" bind:value={dcpForm.maxContextLimit} disabled={dcpSaveBusy} style="width:120px; font-size:.9rem;" />
    </label>
    <label>
      Weich (minContextLimit)
      <input type="number" min="0" step="1000" bind:value={dcpForm.minContextLimit} disabled={dcpSaveBusy} style="width:120px; font-size:.9rem;" />
    </label>
    <span class="muted">
      Aktuell: {dcpStatus?.settings?.enabled === false ? 'aus' : 'an'} · max {dcpStatus?.settings?.maxContextLimit ?? '—'} · min {dcpStatus?.settings?.minContextLimit ?? '—'}
    </span>
  </div>
  <div class="row" style="margin-top:8px">
    <span class="muted">Presets:</span>
    <button onclick={() => applyDcpPreset('light')} disabled={dcpSaveBusy}>light (250k/150k)</button>
    <button onclick={() => applyDcpPreset('moderate')} disabled={dcpSaveBusy}>moderate (175k/100k)</button>
    <button onclick={() => applyDcpPreset('max')} disabled={dcpSaveBusy}>max (100k/50k)</button>
  </div>
  <div class="row" style="margin-top:8px">
    <button class="primary" onclick={saveDcpSettings} disabled={dcpSaveBusy}>
      {dcpSaveBusy ? 'Speichere …' : '💾 Schwellenwerte speichern'}
    </button>
    {#if dcpSaveResult?.saved}
      <span class="muted">
        Gespeichert {#if dcpSaveResult.commit?.sha}· Commit <span class="mono">{dcpSaveResult.commit.sha.slice(0, 8)}</span>{/if}
        · {dcpSaveResult.rollout}
      </span>
    {:else if dcpSaveResult?.error}
      <span class="muted" style="color:var(--err)">⚠ {dcpSaveResult.error}</span>
    {/if}
  </div>
</div>

<div class="card">
  <h2>KI-Vorschlag</h2>
  <p class="muted">
    OpenCode analysiert den Live-Katalog (alle OpenCode-Go-Modelle mit Preisen) und schlägt die
    günstigste zuverlässige 3-Tier-Anordnung vor. Das Modell darf ruhig länger „denken“ — solange
    Aktivität ankommt, läuft die Analyse weiter; erst bei kompletter Stille (~60 s) übernimmt der Fallback.
  </p>
  <div class="tierRow" style="grid-template-columns: 1fr 2fr 1fr">
    <div class="tierLabel">
      <strong>Analyse-Modell</strong>
      <span class="muted">Womit soll die Analyse rechnen?</span>
    </div>
    <select bind:value={analysisModel} onchange={onAnalysisModelChange}>
      <option value="">Automatisch — committetes @heavy ({committedHeavyLabel})</option>
      {#if effBuild}<option value={effBuild}>Build ({buildSel.model ? 'manuell' : 'hergeleitet von @medium'}) · {effBuild}</option>{/if}
      {#if effPlan}<option value={effPlan}>Plan ({planSel.model ? 'manuell' : 'hergeleitet von @medium'}) · {effPlan}</option>{/if}
      {#if editorHeavyDiffers}
        <option value={heavy.model}>Editor-Auswahl ({editorHeavyLabel})</option>
      {/if}
      {#each goModels as m}
        <option value={m.ref}>{m.name} · {m.modelID} · {priceText(m.ref)}</option>
      {/each}
    </select>
    <select bind:value={analysisVariant} disabled={!analysisModel}>
      {#each variantOptions(analysisModel || committedHeavy) as v}<option value={v}>{v}</option>{/each}
    </select>
  </div>
  <button class="primary" onclick={runSuggest} disabled={suggestBusy}>
    {suggestBusy ? `Analysiere … ${suggestElapsed}s` : '🔀 KI-Vorschlag erstellen'}
  </button>
  {#if suggestBusy}
    <p class="muted">
      {#if liveStatus?.model}
        Analysiert gerade mit <span class="mono">{liveStatus.model}</span>
        {#if liveStatus.attempt && liveStatus.total}· Versuch {liveStatus.attempt}/{liveStatus.total}{/if}
        {#if liveStatus.deltas}· {liveStatus.deltas} Denk-Schritte{/if}
        · {suggestElapsed}s
      {:else}
        Vorbereitung … {suggestElapsed}s
      {/if}
      {#if liveStatus?.note}· {liveStatus.note}{/if}
    </p>
  {/if}
  {#if suggestResult}
    <div class="suggest">
      {#if analyzeInfo}<p class="muted">Analysiert mit: <span class="mono">{analyzeInfo.label}</span>
        {#if analyzeInfo.note}· {analyzeInfo.note}{/if}</p>{/if}
      {@render suggestTable(suggestResult)}
    </div>
  {/if}

  <!-- ── Automatik ─────────────────────────────────────────────── -->
  <div class="autoBox">
    <h3>⏱ Automatik</h3>
    <p class="muted">
      Läuft nur, wenn sich Preise/Modelle ändern; max. 1 Lauf je Cooldown. Manueller Lauf nutzt weiter @heavy.
    </p>

    {#if autoProposal}
      <div class="proposalHead">
        <strong>Automatischer Vorschlag vom {stampText(autoProposal.generatedAt)}</strong>
        <span class="mono muted">Modell {autoProposal.model || '—'}</span>
        {#if proposalDiffers}
          <span class="badge warn">weicht ab</span>
        {:else}
          <span class="badge active">unverändert</span>
        {/if}
      </div>
      {#if autoProposalResult}
        <div class="suggest" style="margin-top:6px">
          {@render suggestTable(autoProposalResult, '↓ In den Editor übernehmen')}
        </div>
        <p class="muted" style="margin-top:4px">
          Übernehmen füllt nur den Tier-Editor — speichern musst du selbst mit „✔ Anwenden“.
        </p>
      {:else}
        <p class="muted">Kein Ergebnis im gespeicherten Vorschlag enthalten.</p>
      {/if}
    {:else}
      <p class="muted">Noch kein automatischer Vorschlag vorhanden.</p>
    {/if}

    <p class="muted" style="margin-top:8px">
      Automatik: <strong>{suggestStatus?.auto?.enabled ? 'an' : 'aus'}</strong>
      · letzte Prüfung {agoText(suggestStatus?.auto?.lastCheck)}
      · Änderung erkannt: {stampText(suggestStatus?.auto?.lastChange)}
      · nächste Prüfung in {durText(suggestStatus?.auto?.nextCheckIn)}
      {#if suggestStatus?.auto?.fingerprint}· Fingerprint <span class="mono">{suggestStatus.auto.fingerprint}</span>{/if}
    </p>

    <div class="row" style="margin-top:8px">
      <label class="foCheck">
        <input type="checkbox" bind:checked={autoForm.enabled} disabled={autoSaveBusy} />
        Automatik (nur bei Katalogänderung)
      </label>
      <label>
        Prüfintervall (Stunden)
        <input type="number" min="0.25" step="0.25" bind:value={autoForm.intervalHours} disabled={autoSaveBusy} />
      </label>
      <label>
        Cooldown (Stunden)
        <input type="number" min="1" step="1" bind:value={autoForm.cooldownHours} disabled={autoSaveBusy} />
      </label>
    </div>
    <div class="row">
      <label>
        Analyse-Modell (Automatik)
        <select bind:value={autoForm.analysisModel} disabled={autoSaveBusy}>
          <option value="">— @medium-Fallback —</option>
          {#each goModels as m}
            <option value={m.ref}>{m.name} · {m.modelID} · {priceText(m.ref)}{isFree(m.ref) ? ' · gratis' : ''}</option>
          {/each}
        </select>
      </label>
      <button onclick={saveAutoSettings} disabled={autoSaveBusy}>
        {autoSaveBusy ? 'Speichere …' : '💾 Automatik speichern'}
      </button>
      {#if autoSaveResult?.saved}
        <span class="muted">
          Gespeichert {#if autoSaveResult.commit?.sha}· Commit <span class="mono">{autoSaveResult.commit.sha.slice(0, 8)}</span>{/if}
        </span>
      {:else if autoSaveResult?.error}
        <span class="muted" style="color:var(--err)">⚠ {autoSaveResult.error}</span>
      {/if}
    </div>
  </div>
</div>

<div class="card">
  <h2>Tier-Editor</h2>
  {#each ['fast', 'medium', 'heavy'] as tier}
    {@const src = { fast, medium, heavy }[tier]}
    <div class="tierRow">
      <div class="tierLabel">
        <strong>{TIER_INFO[tier].title}</strong>
        <span class="muted">{TIER_INFO[tier].role}</span>
      </div>
      <select bind:value={src.model} onchange={() => onModelChange(tier, src)}>
        <option value="" disabled>Modell wählen…</option>
        {#each goModels as m}
          <option value={m.ref}>{m.name} · {m.modelID} · {priceText(m.ref)}{isFree(m.ref) ? ' · gratis' : ''}</option>
        {/each}
      </select>
      <select bind:value={src.variant}>
        {#each variantOptions(src.model) as v}<option value={v}>{v}</option>{/each}
      </select>
    </div>
    {#if tier === 'fast' || tier === 'medium' || tier === 'heavy'}
      <div class="tierRow fbRow">
        <div class="tierLabel">
          <strong><span class="fireMark">🛡</span> Ausfallschutz</strong>
          <span class="muted">
            {#if fbManual[tier]}manuell gewählt{:else}{tier === 'heavy' ? 'vom Vorschlag' : 'Vorschlag vom Tier-Modell'}{/if}
            · greift automatisch bei Fehlern
          </span>
        </div>
        <select
          bind:value={fallbacks[tier].model}
          onchange={() => onFallbackModelChange(tier)}
        >
          <option value="">— kein Ausfall-Modell —</option>
          {#each goModels as m}
            <option value={m.ref}>{m.name} · {m.modelID} · {priceText(m.ref)}{isFree(m.ref) ? ' · gratis' : ''}</option>
          {/each}
        </select>
        <select
          bind:value={fallbacks[tier].variant}
          onchange={() => onFallbackVariantChange(tier)}
          disabled={!fallbacks[tier].model || fallbacks[tier].disabled}
        >
          {#each variantOptions(fallbacks[tier].model) as v}<option value={v}>{v}</option>{/each}
        </select>
      </div>
      {#if isFree(src.model) && !fallbacks[tier].model}
        <p class="muted fbHint warn">
          Gratis-Modell ohne Ausfall-Modell – bei Ausfall bleibt das Tier ohne Ersatz
        </p>
      {/if}
    {/if}
    {#if tier === 'medium'}
      {#each [{ key: 'build', label: 'Build', sel: buildSel, hint: 'Standardvariante', eff: effBuild },
              { key: 'plan', label: 'Plan', sel: planSel, hint: 'höchste Variante', eff: effPlan }] as ag}
        <div class="tierRow subRow">
          <div class="tierLabel">
            <strong>↳ {ag.label}</strong>
            <span class="muted">
              {ag.sel.model ? `manuell · aktuell: ${ag.eff}` : `hergeleitet von @medium (${ag.hint}) · ${ag.eff || '—'}`}
            </span>
          </div>
          <select bind:value={ag.sel.model}>
            <option value="">hergeleitet von @medium</option>
            {#each goModels as m}
              <option value={m.ref}>{m.name} · {m.modelID} · {priceText(m.ref)}{isFree(m.ref) ? ' · gratis' : ''}</option>
            {/each}
          </select>
          <select bind:value={ag.sel.variant} disabled={!ag.sel.model}>
            {#each variantOptions(ag.sel.model || medium.model) as v}<option value={v}>{v}</option>{/each}
          </select>
        </div>
      {/each}
    {/if}
  {/each}
  <div class="row">
    <button class="primary" onclick={runApply} disabled={applyBusy || rolloutPendingActive}>
      {applyBusy ? 'Validiere & committe…' : '✔ Anwenden (Commit + CI/CD-Rollout)'}
    </button>
    <button onclick={runRollout} disabled={applyBusy || rolloutPendingActive}>⏩ Force-Rollout</button>
    {#if applyResult?.commit}
      <span class="muted">
        Commit <a href={applyResult.commit.html_url} target="_blank" rel="noreferrer">{applyResult.commit.sha?.slice(0, 8)}</a>
        — Rollt über den Commit-Push ({rolloutPendingActive ? 'Fortschritt unten' : 'läuft im Hintergrund'})
      </span>
    {:else if applyResult?.unchanged}
      <span class="muted">Keine Änderung — {applyResult.rollout?.note || 'kein Rollout gestartet'}</span>
    {/if}
    {#if !rolloutState?.pending && rolloutState?.run_number}
      <span class="badge {rolloutState.conclusion === 'success' ? 'active' : (rolloutState.conclusion === 'failure' ? 'err' : 'warn')}">
        Letzter Rollout #{rolloutState.run_number}: {rolloutState.conclusion || rolloutState.status}
      </span>
      {#if rolloutState.html_url}<a class="muted" href={rolloutState.html_url} target="_blank" rel="noreferrer">Log</a>{/if}
    {/if}
  </div>
  {#if rolloutState?.pending}
    <!-- Rollout-Fortschritt: Phasenleiste + Run-Link + Elapsed (Muster: switchPendingNote) -->
    {@const p = rolloutState.pending}
    {@const cur = ROLLOUT_PHASES.indexOf(p.phase)}
    <div class="card switchNote" class:done={p.phase === 'done'} class:failed={p.phase === 'failed'}>
      <div class="switchPhases" aria-hidden="true">
        {#each ROLLOUT_PHASES as ph, i (ph)}
          <span class="switchPhase"
            class:active={p.phase === ph}
            class:past={p.phase !== 'failed' && cur > i}>{ph}</span>
        {/each}
        {#if p.phase === 'failed'}<span class="switchPhase failed">failed</span>{/if}
      </div>
      <p class="switchText">
        {#if p.phase === 'wait-run'}
          {p.mode === 'push' ? 'Commit-Push' : 'Dispatch'} erfolgt — warte auf Run …
        {:else if p.phase === 'running'}
          Rollout läuft ({p.mode === 'push' ? 'Push' : 'Dispatch-Run'})
          {#if p.runUrl}
            · <a href={p.runUrl} target="_blank" rel="noreferrer">{p.runNumber != null ? `Run #${p.runNumber}` : 'Run ansehen'}</a>
          {/if}
        {:else if p.phase === 'done'}
          ✓ Rollout fertig (Run {p.runNumber != null ? `#${p.runNumber}` : ''} {rolloutState?.last?.conclusion || 'success'})
        {:else if p.phase === 'failed'}
          ✗ Rollout fehlgeschlagen: {p.error || 'unbekannter Fehler'}
        {/if}
        {#if p.reason && p.phase !== 'failed'}· {p.reason}{/if}
        {#if p.elapsed != null}· {Math.round(Number(p.elapsed))} s{/if}
      </p>
    </div>
  {/if}
  <p class="muted" style="margin-top:10px; border-top:1px solid var(--line); padding-top:10px">
    <strong>✔ Anwenden</strong> — speichert deine Auswahl im Repo (Commit) und rollt sie automatisch auf alle
    Container aus.<br />
    <strong>⏩ Force-Rollout</strong> — ändert nichts; startet nur die Container neu, damit sie den bereits
    gespeicherten Stand ziehen.<br />
    Neustart ~30–60 s; offene Sessions verbinden sich danach automatisch neu.
  </p>
  <div class="row" style="margin-top:6px">
    <button onclick={runFailoverCheck} disabled={foBusy}>
      {foBusy ? 'Prüfe Modelle …' : '🛡 Ausfallschutz prüfen'}
    </button>
    {#if foStatus}
      <span class="muted">
        Auto-Failover: {foStatus.autoFailover ? 'an' : 'aus'} · Schwelle {foStatus.threshold}
        {#if foStatus.lastRun}· letzte Prüfung vor {Math.round((Date.now() / 1000) - foStatus.lastRun)}s{/if}
      </span>
    {/if}
  </div>
  {#if foStatus?.fallbacks && (foStatus.fallbacks.fast || foStatus.fallbacks.medium || foStatus.fallbacks.heavy)}
    <p class="muted" style="margin-top:4px">
      Ausfall-Modelle:
      {#if foStatus.fallbacks.fast}fast → <span class="mono">{foStatus.fallbacks.fast.model}{foStatus.fallbacks.fast.variant ? '#' + foStatus.fallbacks.fast.variant : ''}</span>{/if}
      {#if foStatus.fallbacks.medium} · medium → <span class="mono">{foStatus.fallbacks.medium.model}{foStatus.fallbacks.medium.variant ? '#' + foStatus.fallbacks.medium.variant : ''}</span>{/if}
      {#if foStatus.fallbacks.heavy} · heavy → <span class="mono">{foStatus.fallbacks.heavy.model}{foStatus.fallbacks.heavy.variant ? '#' + foStatus.fallbacks.heavy.variant : ''}</span>{/if}
    </p>
  {/if}
  {#if foStatus?.lastResults}
    <p class="muted" style="margin-top:2px">
      Zustand:
      {#each Object.entries(foStatus.lastResults) as [tier, r]}
        <span class="badge {r.ok ? 'active' : 'err'}">{tier} {r.ok ? 'ok' : 'AUSFALL'}</span>
      {/each}
    </p>
  {/if}
  {#if foStatus?.quota?.blocked}
    <p class="muted" style="margin-top:2px; color:var(--err)">
      ⚠ {foStatus.quota.reason} — das ist Kontingent, kein Modellausfall. Der Ausfallschutz hält
      deshalb still (Modellwechsel würde nichts helfen); es wechselt das Konto
      (Karte „OpenCode Go — Budget").
    </p>
  {/if}
  {#if foStatus?.health?.tiers && Object.keys(foStatus.health.tiers).length}
    <p class="muted" style="margin-top:2px">
      Modell-Gedächtnis:
      {#each Object.entries(foStatus.health.tiers) as [tier, h]}
        <span class="badge {h.ok ? 'active' : 'err'}" title={h.quarantineUntil ? 'Quarantäne bis ' + h.quarantineUntil : ''}>
          {tier}: {h.model}{h.failStreak ? ` · ${h.failStreak}× ${h.lastFailureKind === 'quota' ? 'Kontingent' : 'Fehler'}` : ''}
        </span>
      {/each}
    </p>
  {/if}
  {#if quarantinedModels().length}
    <p class="muted" style="margin-top:2px">
      In Quarantäne (wird nicht als Ausweich-Ziel gewählt):
      {#each quarantinedModels() as [label, m]}
        <span class="mono">{label}</span> bis {m.quarantineUntil}{' '}
      {/each}
    </p>
  {/if}

  <div class="foBox">
    <h3>🛡 Ausfallschutz (Einstellungen)</h3>
    <p class="muted">
      Der Failover-Wächter prüft die Tiers selbstständig und schaltet bei gehäuften Fehlern auf das
      Ausfall-Modell um — die Auswahl oben (je Tier) wird mit „Anwenden“ gespeichert, diese
      Werte hier im Backend.
    </p>
    <p class="muted" style="margin-top:6px">
      Der Wächter wechselt nur, wenn es wirklich hilft: erschöpftes Kontingent (429) ist
      <em>kein</em> Modellausfall, das Ausweich-Modell wird vorher geprobt, und ein Modell, das
      mehrfach ausgefallen ist, bleibt für die Quarantäne-Zeit gesperrt (Rückwechsel erst danach) —
      so hört das Hin-und-Her auf. Ein Tier, das schon auf seinem Ausweich-Modell steht, erzeugt
      keinen Commit und keinen Rollout mehr.
    </p>
    <div class="row" style="margin-top:8px">
      <label class="foCheck">
        <input type="checkbox" bind:checked={foSettings.enabled} disabled={foSaveBusy} />
        Auto-Failover aktiv
      </label>
      <label>
        Fehlerschwelle
        <input type="number" min="1" max="10" step="1" bind:value={foSettings.threshold} disabled={foSaveBusy} />
      </label>
      <label>
        Prüfintervall (Sekunden)
        <input type="number" min="60" step="10" bind:value={foSettings.intervalSeconds} disabled={foSaveBusy} />
      </label>
      <label>
        Probe-Timeout (Sekunden)
        <input type="number" min="5" max="300" step="5" bind:value={foSettings.timeoutSeconds} disabled={foSaveBusy} />
      </label>
      <label>
        Quarantäne (Stunden)
        <input type="number" min="0" max="72" step="1" bind:value={foSettings.quarantineHours} disabled={foSaveBusy} />
      </label>
    </div>
    <div class="row">
      <button onclick={saveFailoverSettings} disabled={foSaveBusy}>
        {foSaveBusy ? 'Speichere …' : '💾 Einstellungen speichern'}
      </button>
      {#if foSaveResult?.saved}
        <span class="muted">
          Gespeichert {#if foSaveResult.commit?.sha}· Commit <span class="mono">{foSaveResult.commit.sha.slice(0, 8)}</span>{/if}
        </span>
      {:else if foSaveResult?.error}
        <span class="muted" style="color:var(--err)">⚠ {foSaveResult.error}</span>
      {/if}
      <span class="muted">
        Status: {foStatus?.autoFailover ? 'aktiv' : 'inaktiv'}
        · Schwelle {foStatus?.threshold ?? '—'}
        · alle {foStatus?.interval ?? '—'}s · Timeout {foStatus?.timeout ?? '—'}s
        · Quarantäne {foStatus?.quarantineHours ?? '—'}h
      </span>
    </div>
  </div>
</div>

<div class="card">
  <h2>
    OpenCode Go — Budget
    <label class="muted" style="font-weight:400; margin-left:12px">
      Modus {accStatus?.mode || '—'} · aktiv: <span class="mono">{accStatus?.active || '—'}{accStatus?.active && !accStatus?.switchPending ? ' (verifiziert)' : ''}</span>
      {#if accStatus?.lastRun}· zuletzt {fmtTime(accStatus.lastRun)}{/if}
      {#if accStatus?.lastSwitch}· letzter Wechsel {fmtTime(accStatus.lastSwitch)}{/if}
    </label>
  </h2>

  {@render switchPendingNote()}

  <div class="row" style="margin-top:0">
    <button onclick={runAccountsCheck} disabled={accBusy || !!accStatus?.switchPending}>
      {accBusy ? 'Frage ab …' : '⟳ Jetzt prüfen'}
    </button>
    {#if accStatus?.switchPending}<span class="badge active switchSpinner">🔄 Wechsel läuft …</span>{/if}
    <span class="muted">
      Abfrage alle {accStatus?.interval || 300}s ·
      {accStatus?.mode === 'auto' ? 'Automatik aktiv (Wechsel bei erschöpftem Abo)'
        : accStatus?.mode === 'notify' ? 'nur Meldung (Wechsel per Button)' : 'nur Anzeige'} ·
      Schwellen und Policy: <span class="mono">.opencode/hestia-accounts.jsonc</span>
    </span>
  </div>

  {#if accStatus?.policy?.expiring?.enabled}
    <p class="muted" style="margin:6px 0 0">
      Ablauf-Bevorzugung aktiv: Ein Abo wird bevorzugt leergefahren, sobald ein Fenster in
      ≤ {accStatus.policy.expiring.withinHours} h zurücksetzt und noch ≥ {accStatus.policy.expiring.minRemainingPercent} % frei ist.
      Jedes Fenster wird einzeln geprüft: Ein Abo kann schon über das Wochenfenster leerfahrbar sein,
      während das Monatsfenster wegen zu kleinem Rest (&lt; {accStatus.policy.expiring.minRemainingPercent} %) ausscheidet.
      {#if accStatus.policy.expiring.minRemainingPercentByWindow}
        Die Mindestgrenze kann je Fenster abweichen:
        {Object.entries(accStatus.policy.expiring.minRemainingPercentByWindow).map(([k, v]) => `${WIN_LABELS[k] || k} ≥ ${v} %`).join(', ')}.
      {/if}
      {#if accStatus.policy.expiring.withinHoursByWindow}
        · Vorlauf je Fenster:
        {Object.entries(accStatus.policy.expiring.withinHoursByWindow).map(([k, v]) => `${WIN_LABELS[k] || k} ${v} h`).join(', ')}.
      {/if}
      „leerfahrbar ab …" ist eine Berechtigung, keine Garantie — bei zwei gleichzeitig
      ablaufenden Abos greift die Hysterese und es wird ggf. nicht gewechselt.
      Bereits gesperrte Abos (ein Fenster bei 0 % frei) sind ausgenommen — die lassen sich nicht mehr leerverbrauchen.
    </p>
  {/if}

  {#if accStatus?.error}
    <p class="muted" style="color:var(--err)">⚠ {accStatus.error}</p>
  {/if}

  {#if accStatus?.accounts?.length}
    {@const expNow = accStatus.accounts.find(a => a.expiring && a.isActive)}
    {#if expNow}
      <p class="expiryNote">⚡ <strong>{expNow.label}</strong> wird jetzt bevorzugt leergefahren — Reset in
        {Math.round(expNow.expiring.hoursLeft)} h ({WIN_LABELS[expNow.expiring.window]}), noch {Math.round(expNow.expiring.free)} % frei.</p>
    {/if}
    {#each accStatus.accounts as acc (acc.id)}
      {@const deadWins = Object.entries(acc.windows || {}).filter(([, x]) => x.status === 'rate-limited').map(([k]) => WIN_LABELS[k])}
      {@const disp = accStatus?.display || {}}
      <div class="subRow {acc.expiring ? 'expiring' : ''}{acc.expiring && acc.isActive ? ' expiring-now' : ''}" style="margin-top:10px">
        <div class="row" style="margin-top:0">
          <strong>{acc.label}</strong>
          <span class="mono muted">{acc.id}</span>
          {#if acc.isActive}<span class="badge active">aktiv</span>{/if}
          {#if !acc.hasKey}<span class="badge warn">kein Key</span>{/if}
          {#if acc.error}<span class="badge err">{acc.error}</span>{/if}
          {#if deadWins.length}<span class="badge err">erschöpft: {deadWins.join(', ')}</span>{/if}
          {#if acc.expiring}
            <span class="badge expiry">⚡ {acc.isActive ? 'wird jetzt leergefahren' : 'bald fällig'} · Reset in {Math.round(acc.expiring.hoursLeft)} h ({WIN_LABELS[acc.expiring.window]})</span>
          {/if}
          {#if acc.drain?.state === 'scheduled'}
            <span class="badge warn">⏳ leerfahrbar ab {fmtWhen(acc.drain.startsAt)} ({WIN_LABELS[acc.drain.window]}, {Math.round(acc.drain.free)} % frei)</span>
          {/if}
          {#if acc.drain?.state === 'too_little_free'}
            <span class="badge warn">⏳ nicht leerfahrbar: nur {Math.round(acc.drain.free)} % frei (&lt; {acc.drain.minRemaining} %) · frühestens nach Reset {fmtReset(acc.drain.resetsAt)}</span>
          {/if}
          {#if acc.drain?.state === 'blocked'}
            <span class="badge err">gesperrt — nicht leerfahrbar</span>
          {/if}
          {#if !acc.isActive && acc.ok}
            <button class="mini" onclick={() => runAccountsSwitch(acc.id)}
              disabled={accBusy || !!accStatus?.switchPending}
              title="Konto wechseln (Service-Neustart)">⇄ wechseln</button>
          {/if}
        </div>
        {#each ['rolling', 'weekly', 'monthly'] as w (w)}
          {@const win = acc.windows?.[w]}
          {#if win}
            {@const fillPct = Math.max(0, Math.min(100, disp.barMetric === 'free' ? win.free : win.used))}
            {@const dp = acc.drainWindows?.[w]}
            <div class="budgetBar" title={fmtReset(win.resetsAt)}>
              <span class="budgetName">{WIN_LABELS[w]}</span>
              <span class="budgetTrack">
                <span class="budgetFill" style="width:{fillPct}%; background:{barColor(win.free, disp)}"></span>
              </span>
              <span class="muted">
                {Math.round(win.used)} % verbraucht · {Math.round(win.free)} % frei
                {#if dp?.state === 'scheduled'} · leerfahrbar ab {fmtWhen(dp.startsAt)}{/if}
                {#if dp?.state === 'draining'} · jetzt leerfahrbar{/if}
                {#if dp?.state === 'too_little_free'} · nicht leerfahrbar ({Math.round(dp.free)} % &lt; {dp.minRemaining} %){/if}
                {#if win.status === 'rate-limited'}<span class="badge err">gesperrt</span>{/if}
                {#if fmtReset(win.resetsAt)} · {fmtReset(win.resetsAt)}{/if}
              </span>
            </div>
          {/if}
        {/each}
      </div>
    {/each}
  {:else}
    <p class="muted">Noch keine Kontendaten — SOT: <span class="mono">.opencode/hestia-accounts.jsonc</span></p>
  {/if}

  {#if (accStatus?.events || []).length}
    <details class="eventFeed">
      <summary>Ereignisse — letzte {Math.min(8, accStatus.events.length)} (aufklappen)</summary>
      <ul>
        {#each accStatus.events.slice(0, 8) as ev}
          {@const kind = String(ev?.type || ev?.kind || 'event')}
          <li>
            <span class="muted">{evtTime(ev)}</span>
            <span class="badge {evtBadgeClass(kind)}">{kind}</span>
            <span class="muted">{ev?.reason || ev?.detail || ev?.message || ''}</span>
            {#if ev?.target || ev?.id}<span class="mono">{ev?.target || ev?.id}</span>{/if}
          </li>
        {/each}
      </ul>
    </details>
  {/if}

  {#if accStatus?.recommendation?.switchRecommended}
    <p class="muted" style="margin-top:10px; border-top:1px solid var(--line); padding-top:8px">
      💡 Wechsel empfohlen → <span class="mono">{accStatus.recommendation.target}</span>
      ({accStatus.recommendation.reason})
      <button class="mini" onclick={() => runAccountsSwitch(accStatus.recommendation.target)}
        disabled={accBusy || !!accStatus?.switchPending}>⇄ jetzt wechseln</button>
    </p>
  {:else if accStatus?.recommendation?.reason}
    <p class="muted" style="margin-top:10px; border-top:1px solid var(--line); padding-top:8px">
      ℹ {accStatus.recommendation.reason}
    </p>
  {/if}
</div>
{/if}


{#if tab === 'opencode'}
<div class="card">
  <h2>
    Preisübersicht
    <label class="muted" style="font-weight:400; margin-left:12px">
      <input type="checkbox" bind:checked={catFilterOpenGoOnly} /> nur erlaubte Provider ({allowed.join(", ")})
    </label>
  </h2>
  <p class="bmHead">
    <label class="muted bmCheck">
      <input type="checkbox" bind:checked={showBenchmarks} onchange={onBmToggle} /> Benchmarks anzeigen
    </label>
    <span class="muted">Benchmarks: {bmStatusText}</span>
    {#each bmSources as s (s.tag)}
      <span class="badge {s.ok ? 'active' : 'err'}" title="{s.tag}: {s.ok ? 'ok' : 'nicht verfügbar'} · {s.count} Einträge">
        {s.tag} {s.ok ? 'ok' : 'aus'}{s.ok ? ` · ${s.count}` : ''}
      </span>
    {/each}
    {#if bmStatus && bmStatus.aaEnabled === false}
      <span class="muted bmHint">AA-Key fehlt — Fallback OpenRouter</span>
    {/if}
    {#if bmStatus && bmStatus.enabled === false}
      <span class="muted bmHint">Benchmarks im Backend deaktiviert</span>
    {/if}
    {#if bmStatus?.lastError}
      <span class="muted" style="color:var(--err)">⚠ {bmStatus.lastError}</span>
    {/if}
    <button class="mini" onclick={refreshBenchmarks} disabled={bmBusy}>
      {bmBusy ? '↻ aktualisiere …' : '↻ Benchmarks aktualisieren'}
    </button>
    {#if bmResult}
      <span class={bmResult.ok ? 'badge active' : 'badge err'}>{bmResult.text}</span>
    {/if}
  </p>
  {#if showBenchmarks && bmCols.length}
    <div class="bmChips">
      <span class="muted">Kennzahlen in der Tabelle:</span>
      {#each bmCols as c (c.key)}
        <button
          type="button"
          class="chip {bmSelKeys.includes(c.key) ? 'chipActive' : ''}"
          aria-pressed={bmSelKeys.includes(c.key)}
          title="{c.label} — Quelle: {bmSource}"
          onclick={() => toggleMetric(c.key)}
        >{c.label}</button>
      {/each}
      <span class="muted bmHint">max. {BM_MAX_COLS} · Zeile anklicken für alle Werte</span>
    </div>
  {/if}
  <table class="priceTable">
    <colgroup>
      <col class="cModel" /><col class="cCtx" /><col class="cPrice" /><col class="cPrice" /><col class="cBudget" />
      {#if showBenchmarks}{#each bmSelCols as c (c.key)}<col class="cMetric" />{/each}{/if}
    </colgroup>
    <thead>
      <tr>
        <th class="thSort" onclick={() => sortBy('name')} title="Nach Modell sortieren">Modell{sortMark('name')}</th>
        <th class="thSort num" onclick={() => sortBy('context')} title="Nach Kontextfenster sortieren">Kontext{sortMark('context')}</th>
        <th class="thSort num" onclick={() => sortBy('input')} title="Nach Eingabepreis sortieren">In $/M{sortMark('input')}</th>
        <th class="thSort num" onclick={() => sortBy('output')} title="Nach Ausgabepreis sortieren">Out $/M{sortMark('output')}</th>
        <th class="thSort num" onclick={() => sortBy('budget')} title="Nach Monatslimit des Go-Abos sortieren (∞ = unbegrenzt; Modelle ohne Abo-Limit stehen am Ende). Das 5-h-Fenster ist 20 % des Monatslimits. Quelle: SOT .opencode/hestia-benchmarks.jsonc (budgets) + /api/session">Budget / Verbrauch{sortMark('budget')}</th>
        {#if showBenchmarks}
          {#each bmSelCols as c (c.key)}
            <th class="thSort num" onclick={() => sortBy(c.key)} title="{c.label} — Quelle: {bmSource}">
              {c.label}{sortMark(c.key)}
            </th>
          {/each}
        {/if}
      </tr>
    </thead>
    <tbody>
      {#each shownModels as m (m.ref)}
        {@const b = showBenchmarks ? bmOf(m.ref) : null}
        {@const open = bmIsOpen(m.ref)}
        {@const mx = modelMaxOut(m)}
        <tr
          class="priceRow"
          class:rowOpen={open}
          role="button"
          tabindex="0"
          aria-expanded={open}
          onclick={() => toggleRow(m.ref)}
          onkeydown={(e) => rowKeydown(e, m.ref)}
        >
          <td class="cModel" title="{m.name} · {m.modelID}">
            <span class="chev" aria-hidden="true">{open ? '▾' : '▸'}</span>
            <span class="modelName">{m.name}</span>
            {#if m.costTiers?.length}
              <span class="badge" title="Zwei Tarife: der gezeigte Preis gilt ab {fmtCount(m.costEffective?.from)} Kontexttoken">⩾{fmtCount(m.costEffective?.from)}</span>
            {/if}
            {#if m.status && m.status !== 'active'}<span class="badge warn">{m.status}</span>{/if}
          </td>
          <td class="num">{fmtCount(m.limit?.context)}</td>
          <td class="num" title="Gültiger Tarif (unsere Kontexte liegen über der Stufengrenze)">{effPrice(m)?.input ?? 0}</td>
          <td class="num" title="Gültiger Tarif (unsere Kontexte liegen über der Stufengrenze)">{effPrice(m)?.output ?? 0}</td>
          <td class="num muted" title="Go-Abo: Monatslimit · 5-h-Fenster">
            <span class="budgetText">{budgetText(m)}</span>
            {#if ampelText(m)}
              <span class="ampel {m.usage?.state || ''}" title="Verbrauch aus den eigenen Sitzungen gegen das Limit des engsten Fensters">
                <span class="ampelBar"><span class="ampelFill" style="width:{ampelWidth(m)}%"></span></span>
                {ampelText(m)}
              </span>
            {:else if m.usage?.sessions}
              <span class="ampelCost" title="Kein Abo-Limit — Kosten aus den eigenen Sitzungen">{costText(m)}</span>
            {/if}
          </td>
          {#if showBenchmarks}
            {#each bmSelCols as c (c.key)}
              {@const v = bmNum(b, c.key)}
              <td class="num" title={bmTitle(b, c.key)}>
                {#if v == null}
                  <span class="bmNone">—</span>
                {:else}
                  <span class="bmCell">
                    <span class="bmTrack"><span class="bmFill" style="width:{barPct(v, bmMax[c.key])}%"></span></span>
                    <span class="bmVal">{bmText(b, c.key)}</span>
                  </span>
                {/if}
              </td>
            {/each}
          {/if}
        </tr>
        {#if open}
          <tr class="detailRow">
            <td colspan={5 + (showBenchmarks ? bmSelCols.length : 0)}>
              <div class="detailBox">
                {#if showBenchmarks && bmFilledCols(b).length}
                  <div class="bmGrid">
                    {#each bmFilledCols(b) as c (c.key)}
                      {@const v = bmNum(b, c.key)}
                      <div class="bmItem">
                        <span class="bmLabel" title={c.key}>{c.label}</span>
                        <span class="bmTrack"><span class="bmFill" style="width:{barPct(v, bmMax[c.key])}%"></span></span>
                        <span class="bmVal">{bmText(b, c.key)}</span>
                      </div>
                    {/each}
                  </div>
                {:else if showBenchmarks}
                  <p class="muted bmNoneLine">Keine Benchmark-Werte für dieses Modell.</p>
                {/if}
                <div class="metaRow">
                  <span><b>Kontext</b> {fmtCount(m.limit?.context)}</span>
                  <span><b>Max-Output</b> {fmtCount(mx)}</span>
                  <span><b>Preis gültig</b> in ${effPrice(m)?.input ?? '—'}/out ${effPrice(m)?.output ?? '—'} · cache r {effPrice(m)?.cacheRead ?? 0}/w {effPrice(m)?.cacheWrite ?? 0}{effPrice(m)?.from ? ` (ab ${fmtCount(effPrice(m).from)})` : ''}</span>
                  {#if m.costTiers?.length}
                    <span><b>Preis darunter</b> in ${m.cost.input ?? '—'}/out ${m.cost.output ?? '—'} · cache r {m.cost.cacheRead ?? 0}/w {m.cost.cacheWrite ?? 0}</span>
                  {/if}
                  <span><b>Budget</b> {#if m.budget}{m.budget.unlimited ? 'unbegrenzt (Go-Abo)' : `$${m.budget.month}/Monat · 5h $${m.budget.h5} · Woche $${m.budget.week}`}{m.budget.checked ? ` · Stand ${m.budget.checked}` : ''}{:else}nicht im Go-Abo-Budget (SOT){/if}</span>
                  {#if m.price?.peak}<span class="badge warn" title="Peak-Zeit: DeepSeek rechnet jetzt den doppelten Preis">⚡ Peak ×{m.price.factor}</span>{/if}
                  {#if m.usage?.sessions}
                    <span><b>Verbrauch</b> {m.usage.sessions} Sitzungen · {fmtCount(m.usage.tokens)} Token{#if m.usage.pct} · 5 h {m.usage.pct.h5 ?? '—'} % · Woche {m.usage.pct.week ?? '—'} % · 30 Tage {m.usage.pct.month ?? '—'} %{/if}</span>
                    {#if !m.usage.pct}
                      <span><b>Kosten</b> 5 h ${m.usage.cost.h5.toFixed(2)} · 30 Tage ${m.usage.cost.month.toFixed(2)} (kein Abo-Limit)</span>
                    {/if}
                    <span class="muted">Verbrauch aus den eigenen Sitzungen (Näherung)</span>
                  {/if}
                  <span><b>Varianten</b> {(m.variants || []).join(', ') || '—'}</span>
                  <span><b>Status</b> {m.status || '—'}</span>
                  <span><b>Release</b> {m.released ? new Date(m.released * 1000).toISOString().slice(0, 10) : '—'}</span>
                  <span class="mono" title="Modell-ID">{m.modelID}</span>
                </div>
                <div class="srcRow">
                  <span class="badge {b?.aa_id ? 'active' : ''}">AA: {b?.aa_id || '—'}</span>
                  <span class="badge {b?.or_id ? 'active' : ''}">OR: {b?.or_id || '—'}</span>
                  <span class="muted bmHint">{bmSource}</span>
                </div>
              </div>
            </td>
          </tr>
        {/if}
      {/each}
    </tbody>
  </table>
  <p class="muted">
    {tableModels.length} Modelle im Katalog (Live-Quelle: OpenCode-Server /api/model)
    {#if sortedModels.length > 40}
      · <button class="mini" onclick={() => priceTableShowAll = !priceTableShowAll}>
        {priceTableShowAll ? 'nur 40 zeigen' : `alle ${sortedModels.length} zeigen`}
      </button>
    {/if}
  </p>
</div>
{/if}

{#if tab === 'wardrobe'}
<div class="tabWrap wardrobe">
  {#if wardrobePanelError}
    <p class="muted" style="color:var(--err)">⚠ {wardrobePanelError}</p>
  {/if}

  <!-- Karte 1: Konfiguration -->
  <div class="card">
    <h2>Wardrobe — Konfiguration</h2>
    {#if wardrobePanel?.db?.ok === false}
      <p class="muted" style="color:var(--err)">⚠ Datenbank nicht erreichbar — Einstellungen können momentan nicht geladen/gespeichert werden.</p>
    {:else if !wardrobePanel && !wardrobePanelError}
      <p class="muted">Lade Panel…</p>
    {/if}
    {#if wardrobePanel?.settings}
      <div class="wpField">
        <label for="wpImageModel">Bildmodell</label>
        <select id="wpImageModel" value={wpForm.image_model} onchange={(e) => wpSetImageModel(e.target.value)}>
          {#each wardrobePanel?.image_models || [] as m (m.id)}
            <option value={m.id}>
              {m.name || m.id} — {m.id} · ≈ {wpPerImage(m, wpForm.image_size) == null ? 'n/a' : '$' + wpPerImage(m, wpForm.image_size).toFixed(4)} /Bild · {wpForm.image_size}{m.active ? ' · aktiv' : ''}
            </option>
          {/each}
        </select>
        <div class="wpSizes">
          {#each wpSizeList() as s (s)}
            <button
              class="chip"
              class:chipActive={wpForm.image_size === s}
              disabled={wpImageModel?.per_image && !(s in wpImageModel.per_image)}
              onclick={() => (wpForm.image_size = s)}
            >{s}</button>
          {/each}
          <span class="muted">Bildgröße (nur verfügbare Größen wählbar)</span>
        </div>
      </div>

      <div class="wpField">
        <label for="wpBudget">Budget ($/Monat)</label>
        <input
          id="wpBudget"
          type="number"
          min="0"
          step="0.5"
          bind:value={wpForm.budget_monthly}
          style="max-width:180px"
        />
      </div>

      <div class="wpField">
        <label for="wpTextModel">Text-KI (Routing-Modell der OpenCode-Services)</label>
        <select id="wpTextModel" value={wpForm.text_model} onchange={(e) => (wpForm.text_model = e.target.value)}>
          {#each wardrobePanel?.text_models || [] as t (t.id)}
            <option value={t.id}>{t.id}{t.note ? ' — ' + t.note : ''}{t.active ? ' · aktiv' : ''}</option>
          {/each}
        </select>
        {#if wpTextModel}
          <span class="muted">
            {wpTextModel.billing === 'go' ? '💰 Go-Flat: Kosten im $10-Abo (keine Token-Gebühren)' : ' billing: ' + (wpTextModel.billing || 'gemini') + ' (Token-Gebühren)'}
          </span>
        {/if}
      </div>

      <div class="row">
        <button onclick={wpSave} disabled={wpSaveBusy || wardrobePanel?.db?.ok === false}>
          {wpSaveBusy ? 'Speichere…' : '💾 Speichern'}
        </button>
        {#if wpSaveResult?.ok}
          <span class="muted" style="color:var(--ok)">✅ {wpSaveResult?.note || 'Gespeichert'}</span>
        {:else if wpSaveResult?.ok === false}
          <span class="muted" style="color:var(--err)">⚠ {wpSaveResult.error}</span>
        {/if}
      </div>
      {#if wpRestartNote}
        <p class="wpRestartNote">♻ Neustart der Wardrobe-Services durch Workflow ausgelöst — dauert Sekunden bis Minuten.</p>
      {/if}
    {/if}
  </div>

  <!-- Karte 2: Verbrauch & Budget -->
  <div class="card">
    <div class="wpHeadRow">
      <h2>Wardrobe — Verbrauch &amp; Budget</h2>
      <button class="mini" onclick={loadPanel} disabled={!wpLoadedOnce}>↻ Refresh</button>
    </div>
    {#if wardrobePanel?.usage}
      <div class="wpSummary">
        <span>
          Ausgaben diesen Monat: <b>{wpMoney(wardrobePanel.usage.month_spent)}</b>
          von <b>{wpMoney(wardrobePanel.settings?.budget_monthly)}</b>
        </span>
        <div class="ampel {wpAmpelClass(wardrobePanel.usage.ampel)} wpAmpelBar">
          <span class="ampelBar"><span class="ampelFill" style={'width:' + wpPct() + '%'}></span></span>
        </div>
        <span>Rest <b>{wpMoney(wardrobePanel.usage.remaining)}</b></span>
        <span class="muted">ø {wpMoney(wardrobePanel.usage.avg_cost, 4)}/Anfrage</span>
        <span class="muted">{wardrobePanel.usage.month_renders} Renders ({wardrobePanel.usage.month})</span>
      </div>
      <p class="muted" style="margin:0 0 10px">
        Lifetime: {wpMoney(wardrobePanel.usage.lifetime_spent)} · {wardrobePanel.usage.lifetime_renders} Renders insgesamt
      </p>

      {#if wardrobePanel.usage.by_model?.length}
        <table>
          <thead>
            <tr>
              <th>Modell</th>
              <th class="num">Renders</th>
              <th class="num">Ausgaben</th>
              <th class="num">ø</th>
            </tr>
          </thead>
          <tbody>
            {#each wardrobePanel.usage.by_model as row (row.model)}
              <tr>
                <td class="mono">{row.model}</td>
                <td class="num">{row.count}</td>
                <td class="num">{wpMoney(row.spent)}</td>
                <td class="num">{wpMoney(row.avg, 4)}</td>
              </tr>
            {/each}
          </tbody>
        </table>
      {/if}

      <h3 style="margin:14px 0 6px;font-size:.9rem;color:var(--fire-soft)">Letzte Renders</h3>
      {#if (wardrobePanel.usage.recent || []).length}
        <table>
          <thead>
            <tr>
              <th>Datum</th>
              <th>Modell</th>
              <th>Größe</th>
              <th class="num">Tokens B/T/P</th>
              <th class="num">Kosten</th>
              <th>Status</th>
            </tr>
          </thead>
          <tbody>
            {#each wardrobePanel.usage.recent as r (r.created_at + r.outfit_id)}
              <tr>
                <td class="num">{wpDate(r.created_at)}</td>
                <td class="mono">{r.model}</td>
                <td>{r.image_size}</td>
                <td class="num">{r.image_tokens} / {r.text_output_tokens} / {r.prompt_tokens}</td>
                <td class="num">{wpMoney(r.cost, 4)}</td>
                <td><span class="badge {r.status === 'ok' ? 'active' : 'err'}">{r.status}</span></td>
              </tr>
            {/each}
          </tbody>
        </table>
      {:else}
        <p class="muted wpEmpty">Noch keine Wardrobe-Renders in diesem Monat.</p>
      {/if}
    {:else if !wardrobePanelError}
      <p class="muted">Lade Verbrauchsdaten…</p>
    {/if}

    <h3 style="margin:14px 0 6px;font-size:.9rem;color:var(--fire-soft)">Google-Abgleich (offiziell, bis zu 24&nbsp;h Nachlauf)</h3>
    {#if wardrobeBillingError}
      <p class="muted" style="color:var(--err)">⚠ {wardrobeBillingError}</p>
    {:else if !wardrobeBilling}
      <p class="muted">Lade Google-Billing…</p>
    {:else if !wardrobeBilling.enabled}
      <p class="muted">Nicht konfiguriert — Billing-Export einrichten (OpenBao secret/data/wardrobe/gcp)</p>
    {:else if !wardrobeBilling.ok}
      <p class="muted" style="color:var(--err)">⚠ {wardrobeBilling.error || 'BigQuery-Abfrage fehlgeschlagen'}</p>
    {:else}
      <p style="margin:0 0 8px">
        Google verzeichnet: <b>{wpMoney(wardrobeBilling.total_month)}</b> dieses Monat
        <span class="muted">· {(wardrobeBilling.by_day || []).length} Tage exportiert</span>
        <span class="badge">Export: {wardrobeBilling.last_date || '—'}</span>
      </p>
      {#if (wardrobeBilling.by_sku || []).length}
        <table>
          <thead>
            <tr>
              <th>SKU</th>
              <th class="num">Kosten (Monat)</th>
            </tr>
          </thead>
          <tbody>
            {#each (wardrobeBilling.by_sku || []).slice(0, 5) as row (row.sku)}
              <tr>
                <td class="mono">{row.sku}</td>
                <td class="num">{wpMoney(row.cost_month, 4)}</td>
              </tr>
            {/each}
          </tbody>
        </table>
        {#if (wardrobeBilling.by_sku || []).length > 5}
          <p class="muted">… weitere {(wardrobeBilling.by_sku || []).length - 5} SKUs</p>
        {/if}
      {/if}
    {/if}
  </div>

  <!-- Karte 3: Modell & Kosten (Katalog) -->
  <div class="card">
    <h2>Wardrobe — Modell &amp; Kosten</h2>
    {#if wardrobeError}
      <p class="muted" style="color:var(--err)">⚠ {wardrobeError}</p>
    {/if}
    {#if !wardrobeCosts && !wardrobeError}
      <p class="muted">Lade Kostendaten…</p>
    {/if}
    <table>
      <thead>
        <tr>
          <th>Modell</th>
          <th class="num">Input $/1M</th>
          <th class="num">Output $/1M</th>
          <th class="num">Cache</th>
          <th class="num">Monatslimit</th>
        </tr>
      </thead>
      <tbody>
        {#each wardrobeCosts?.models || [] as m (m.id)}
          <tr class={m.badge === 'aktiv' ? 'rowActive' : ''}>
            <td class="mono">
              {m.id}
              {#if m.badge === 'aktiv'}<span class="badge active">aktiv</span>{/if}
              {#if wardrobePanel?.settings?.image_model === m.id}<span class="badge active">aktiv</span>{/if}
              {#if m.note}<span class="muted wcNote">{m.note}</span>{/if}
            </td>
            <td class="num">{wcPrice(m.prices?.input)}</td>
            <td class="num">{wcPrice(m.prices?.output)}</td>
            <td class="num">{wcPrice(m.prices?.cache_read)}</td>
            <td class="num">{wcLimit(m.limit)}</td>
          </tr>
        {/each}
      </tbody>
    </table>
    <div class="wcInfo">
      <h3>Wardrobe-Architektur</h3>
      <dl>
        <dt>Aktiv</dt><dd>{wardrobeCosts?.wardrobe?.active || '—'}</dd>
        <dt>Fallback</dt><dd>{wardrobeCosts?.wardrobe?.fallback || '—'}</dd>
        <dt>Bild-Render</dt><dd>{wardrobeCosts?.wardrobe?.image_render || '—'}</dd>
        <dt>Gemessen</dt><dd>{wardrobeCosts?.wardrobe?.measured || '—'}</dd>
      </dl>
      <p class="muted wcFootnote">
        Limits: manuell gepflegt aus Go-Doku (checked {wardrobeCosts?.meta?.limits_checked || '—'}), Tokenpreise: live von models.dev
      </p>
    </div>
  </div>
</div>
{/if}

{#if tab === 'knowledge'}
<div class="tabWrap knowledge">
  {#if knowledgeError}
    <p class="muted" style="color:var(--err)">⚠ {knowledgeError}</p>
  {/if}
  {#if knowledgeNote}
    <p class="muted" style="color:var(--ok)">✓ {knowledgeNote}</p>
  {/if}

  <!-- Karte 1: Status (Health-Chips + Index + Ingest) -->
  <div class="card">
    <div class="wpHeadRow">
      <h2>Knowledge — Status</h2>
      <button class="mini" onclick={loadKnowledge}>↻ Refresh</button>
    </div>
    {#if !knowledge && !knowledgeError}
      <p class="muted">Lade Knowledge-Status…</p>
    {:else if knowledge?.reachable}
      <div class="wpSummary">
        <span class="badge active">✓ obsidian-rag erreichbar</span>
        <span class="badge {knowledge.health?.tei?.ok ? 'active' : 'err'}">TEI {knowledge.health?.tei?.ok ? 'ok' : 'fehler'}</span>
        <span class="badge {knowledge.health?.qdrant?.ok ? 'active' : 'err'}">Qdrant {knowledge.health?.qdrant?.ok ? 'ok' : 'fehler'}</span>
        <span class="muted mono">{knowledge.health?.tei?.model || '—'} · dim {knowledge.health?.index?.dim ?? '—'} · chunker v{knowledge.health?.index?.chunker_version ?? '—'}</span>
      </div>
      {#if knowledge.health?.tei?.error || knowledge.health?.qdrant?.error}
        <p class="muted" style="color:var(--err)">⚠ {knowledge.health?.tei?.error || knowledge.health?.qdrant?.error}</p>
      {/if}
      {#if knowledge.status_error}
        <p class="muted" style="color:var(--warn)">⚠ Admin-Status: {knowledge.status_error}</p>
      {/if}
      <dl class="gwChecks">
        <dt>Index</dt>
        <dd>{knNum(knowledge.health?.index?.files)} Dateien · {knNum(knowledge.health?.index?.chunks)} Chunks</dd>
        <dt>Collection</dt>
        <dd class="mono">
          {knowledge.status?.active_collection || knowledge.health?.qdrant?.collection || '—'}{knowledge.status?.previous_collection ? ` (vorher: ${knowledge.status.previous_collection})` : ''}
        </dd>
        <dt>Alias</dt>
        <dd class="mono">{knowledge.health?.qdrant?.alias || '—'}</dd>
        <dt>Ingest</dt>
        <dd>
          {#if knDrift(knowledge.health?.ingest)}<span class="badge err">⚠ Drift (&gt; 15 min)</span>{/if}
          letzter OK-Lauf: {knAge(knowledge.health?.ingest?.last_ok_age_s)} · Modus: {knowledge.health?.ingest?.last_mode || '—'}
          {#if knowledge.health?.ingest?.running}<span class="badge active">läuft gerade</span>{/if}
          {#if knowledge.health?.ingest?.last_error}<span class="badge err">Fehler: {knowledge.health.ingest.last_error}</span>{/if}
        </dd>
        {#if knowledge.status?.running_job}
          <dt>Job</dt>
          <dd><span class="badge active">läuft</span> {knowledge.status.running_job.scope || knowledge.status.running_job.mode || ''}</dd>
        {/if}
      </dl>
    {:else}
      <p class="muted">obsidian-rag nicht erreichbar{knowledge?.error ? ' — ' + knowledge.error : ''}</p>
    {/if}
  </div>

  <!-- Karte 2: Aktionen (Admin) -->
  <div class="card">
    <h2>Knowledge — Aktionen</h2>
    <div class="row">
      <button onclick={() => knowledgeReindex('incremental')} disabled={knowledgeBusy || !knowledge?.reachable}>
        {knowledgeBusy ? 'Läuft…' : '🔄 Inkrementell'}
      </button>
      <button onclick={() => knowledgeReindex('full')} disabled={knowledgeBusy || !knowledge?.reachable}>🧱 Voll-Reindex</button>
      <button onclick={knowledgeRollback}
        disabled={knowledgeBusy || !knowledge?.status?.previous_collection}
        title={knowledge?.status?.previous_collection ? 'Auf die vorherige Collection zurückrollen' : 'Keine vorherige Collection vorhanden'}>⏪ Rollback</button>
    </div>
    <p class="muted knFootnote">Admin-Aktionen brauchen den Virtual-Key KNOWLEDGE_ADMIN_TOKEN (in der .env auf dem Coder-Host) — ohne Token meldet der Dienst „token fehlt". Rollback ist nur verfügbar, solange eine vorherige Collection existiert.</p>
  </div>

  <!-- Karte 3: Testsuche -->
  <div class="card">
    <h2>Knowledge — Testsuche</h2>
    <form onsubmit={(e) => { e.preventDefault(); knowledgeSearch() }}>
      <input bind:value={knowledgeQuery} placeholder="Suchbegriff (z. B. OpenBao AppRole)" style="max-width:420px" />
      <button type="submit" disabled={knowledgeSearchBusy}>{knowledgeSearchBusy ? 'Suche…' : '🔎 Suchen'}</button>
    </form>
    {#if knowledgeSearchResult}
      <div class="wpSummary">
        <span>Top-Score: <b>{knowledgeSearchResult.top_score ?? '—'}</b></span>
        <span>Margin: <b>{knowledgeSearchResult.margin ?? '—'}</b></span>
        <span class="badge {knowledgeSearchResult.escalate ? 'warn' : 'active'}">{knowledgeSearchResult.escalate ? 'escalate' : 'ok'}</span>
        <span class="muted">{knowledgeSearchResult.took_ms == null ? '—' : knowledgeSearchResult.took_ms + ' ms'} · {knowledgeSearchResult.n_results ?? (knowledgeSearchResult.hits || []).length} Treffer{knowledgeSearchResult.truncated ? ' · gekürzt' : ''}</span>
      </div>
      {#if knowledgeSearchResult.reason}
        <p class="muted">{knowledgeSearchResult.reason}</p>
      {/if}
      {#if (knowledgeSearchResult.hits || []).length}
        <table>
          <thead>
            <tr>
              <th class="num">Score</th>
              <th>Pfad</th>
              <th>Auszug</th>
            </tr>
          </thead>
          <tbody>
            {#each knowledgeSearchResult.hits as h, i (i)}
              <tr>
                <td class="num">{h.score ?? '—'}</td>
                <td class="mono">{h.path || '—'}{h.title ? ` — ${h.title}` : ''}</td>
                <td class="knSnippet">{h.snippet || '—'}</td>
              </tr>
            {/each}
          </tbody>
        </table>
      {:else}
        <p class="muted wpEmpty">Keine Treffer.</p>
      {/if}
    {/if}
  </div>
</div>
{/if}

{#if tab === 'gateway'}
<div class="tabWrap gateway">
  {#if gatewayError}
    <p class="muted" style="color:var(--err)">⚠ {gatewayError}</p>
  {/if}

  <!-- Karte 1: Gateway-Status (Ampel) -->
  <div class="card">
    <div class="wpHeadRow">
      <h2>KI-Gateway — Status</h2>
      <button class="mini" onclick={loadGateway}>↻ Refresh</button>
    </div>
    {#if !gateway && !gatewayError}
      <p class="muted">Lade Gateway-Status…</p>
    {:else if gateway}
      <div class="wpSummary">
        <span class="badge {gateway.gateway?.up ? 'active' : 'err'}">
          {gateway.gateway?.up ? '✓ Gateway erreichbar' : '✗ Gateway nicht erreichbar'}
        </span>
        <span>Latenz: <b>{gateway.gateway?.latency_ms == null ? '—' : gateway.gateway.latency_ms + ' ms'}</b></span>
        <span class="muted">geprüft: {gateway.gateway?.checked_at || '—'}</span>
      </div>
      <dl class="gwChecks">
        <dt>Liveliness</dt>
        <dd>
          {#if gateway.gateway?.liveliness_ok === null || gateway.gateway?.liveliness_ok === undefined}
            <span class="badge">—</span>
          {:else}
            <span class="badge {gateway.gateway.liveliness_ok ? 'active' : 'err'}">{gateway.gateway.liveliness_ok ? 'ok' : 'fehler'}</span>
          {/if}
        </dd>
        <dt>Readiness</dt>
        <dd>
          {#if gateway.gateway?.readiness_ok === null || gateway.gateway?.readiness_ok === undefined}
            <span class="badge">—</span>
          {:else}
            <span class="badge {gateway.gateway.readiness_ok ? 'active' : 'err'}">{gateway.gateway.readiness_ok ? 'ok' : 'fehler'}</span>
          {/if}
        </dd>
      </dl>
      {#if gateway.gateway?.error}
        <p class="muted" style="color:var(--err)">⚠ {gateway.gateway.error}</p>
      {/if}
      <p class="muted gwFootnote">Gateway: <span class="mono">{gateway.base}</span> · Health-Endpunkte sind key-frei; Modell-Aliase laufen über den Virtual-Key „hestia-probe“.</p>
    {/if}
  </div>

  <!-- Karte 2: Modell-Aliase -->
  <div class="card">
    <h2>KI-Gateway — Modell-Aliase</h2>
    {#if !gateway && !gatewayError}
      <p class="muted">Lade Modell-Liste…</p>
    {:else if gateway?.models == null}
      <p class="muted">Nicht konfiguriert — Virtual-Key fehlt (GATEWAY_API_KEY in der .env auf dem Coder-Host).</p>
    {:else if gateway?.models?.ok === false}
      <p class="muted" style="color:var(--err)">⚠ {gateway.models.error || 'Abfrage fehlgeschlagen'}</p>
    {:else}
      <p class="muted" style="margin:0 0 8px">{gateway.models.count} konfigurierte Modell(e) im Gateway{gateway.models.source === 'model/info' ? ' — mit Upstream-Mapping:' : ':'}</p>
      <div class="gwModels">
        {#each gateway.models.models as m (m.name)}
          <button type="button" class="chip gwChip" class:chipActive={gwOpen === m.name}
            title="Details zu {m.name}"
            onclick={() => (gwOpen = gwOpen === m.name ? null : m.name)}>
            {m.name}{#if m.upstream}<span class="gwUp"> → {gwStripUpstream(m.upstream)} via {gwProvider(m.api_base)}</span>{/if}
            <span class="gwTip" role="tooltip">
              <b>{m.name}</b>
              {#if m.upstream}<span class="gwTipRow">Upstream: <span class="mono">{m.upstream}</span></span>{/if}
              {#if m.api_base}<span class="gwTipRow">Provider: {gwProvider(m.api_base)} <span class="mono">({m.api_base})</span></span>{/if}
              {#if gwModelUsage(m.name, m.upstream)}
                <span class="gwTipRow">24 h: {gwModelUsage(m.name, m.upstream).count} Requests · {gwModelUsage(m.name, m.upstream).tokens} Tokens · {gwMoney(gwModelUsage(m.name, m.upstream).spend)}</span>
              {/if}
              <span class="gwTipRow muted">Klicken zum Anheften</span>
            </span>
          </button>
        {/each}
      </div>
    {/if}
  </div>

  <!-- Karte 3: Nutzung & Kosten (LiteLLM-Postgres, letzte 24 h) -->
  <div class="card">
    <h2>KI-Gateway — Nutzung &amp; Kosten (24&nbsp;h)</h2>
    {#if !gateway && !gatewayError}
      <p class="muted">Lade Nutzungsdaten…</p>
    {:else if gateway?.usage == null}
      <p class="muted">Nicht konfiguriert — Read-only-DSN fehlt (GATEWAY_DB_DSN in der .env auf dem Coder-Host; LiteLLM-Postgres Port 5433).</p>
    {:else if gateway?.usage?.ok === false}
      <p class="muted" style="color:var(--err)">⚠ {gateway.usage.reason || 'Datenbank nicht erreichbar'} — Nutzung wird als „—“ angezeigt.</p>
    {:else if gateway?.usage}
      <div class="wpSummary">
        <span>Requests 24 h: <b>{gateway.usage.requests_24h}</b></span>
        <span>Tokens 24 h: <b>{gateway.usage.tokens_24h}</b></span>
        <span>Kosten 24 h: <b>{gwMoney(gateway.usage.spend_24h)}</b></span>
        <span class="muted">Fehler 24 h: {gateway.usage.errors_24h}</span>
      </div>
      {#if gateway.usage.last}
        <p class="muted" style="margin:0 0 8px">
          Letzter Request: <span class="mono">{gateway.usage.last.model}</span>
          <span class="badge {gateway.usage.last.status === 'success' ? 'active' : 'err'}">{gateway.usage.last.status || '—'}</span>
          · {gateway.usage.last.tokens} Tokens · {gwMoney(gateway.usage.last.spend)} · {gateway.usage.last.at}
        </p>
      {:else}
        <p class="muted wpEmpty">Noch keine Requests in LiteLLM_SpendLogs verzeichnet.</p>
      {/if}
      {#if (gateway.usage.by_model || []).length}
        <table>
          <thead>
            <tr>
              <th>Modell</th>
              <th class="num">Requests</th>
              <th class="num">Tokens</th>
              <th class="num">Kosten</th>
            </tr>
          </thead>
          <tbody>
            {#each gateway.usage.by_model as row (row.model)}
              <tr>
                <td class="mono">{row.model}</td>
                <td class="num">{row.count}</td>
                <td class="num">{row.tokens}</td>
                <td class="num">{gwMoney(row.spend)}</td>
              </tr>
            {/each}
          </tbody>
        </table>
      {/if}
    {/if}
  </div>
</div>
{/if}

<style>
  header { display: flex; justify-content: space-between; align-items: center; margin-bottom: 18px; }
  .brand { display: flex; gap: 12px; align-items: center; }
  .status { display: flex; gap: 8px; align-items: center; }
  .tierRow { display: grid; grid-template-columns: 1fr 2fr 1fr; gap: 10px; align-items: center; margin-bottom: 10px; }
  .subRow { padding-left: 22px; border-left: 2px solid var(--line); margin-left: 6px; }
  .tierLabel { display: flex; flex-direction: column; gap: 2px; }
  .fbHint { margin: -4px 0 10px 2px; font-size: .78rem; }
  .fbHint.warn { color: var(--err); }
  /* Ausfallschutz-Zeile (je Tier) + Einstellungsblock */
  .fbRow {
    margin: -4px 0 10px 6px; padding: 8px 10px; border-radius: 8px;
    border: 1px dashed var(--line); background: var(--panel-2);
  }
  .fbRow .tierLabel strong { color: var(--fire-soft); font-size: .82rem; }
  .fireMark { filter: saturate(1.2); }
  .fbRow select { font-size: .8rem; }
  .foBox {
    margin-top: 14px; padding: 12px; border: 1px solid var(--line);
    border-left: 3px solid var(--fire); border-radius: 8px; background: var(--panel-2);
  }
  .foBox h3 { margin: 0 0 6px; font-size: .9rem; color: var(--fire-soft); }
  .foBox p { margin: 0; }
  .foBox label { display: inline-flex; align-items: center; gap: 6px; font-size: .8rem; color: var(--muted); }
  .foBox input[type=number] { width: 86px; }
  .foCheck { color: var(--text) !important; font-weight: 600; }
  .row { display: flex; gap: 10px; align-items: center; margin-top: 12px; flex-wrap: wrap; }
  /* Automatik-Block der KI-Vorschlag-Karte */
  .autoBox {
    margin-top: 16px; padding: 12px; border: 1px solid var(--line);
    border-left: 3px solid var(--fire); border-radius: 8px; background: var(--panel-2);
  }
  .autoBox h3 { margin: 0 0 6px; font-size: .9rem; color: var(--fire-soft); }
  .autoBox p { margin: 0; }
  .autoBox label { display: inline-flex; align-items: center; gap: 6px; font-size: .8rem; color: var(--muted); }
  .autoBox input[type=number] { width: 86px; }
  .autoBox select { max-width: 460px; }
  .proposalHead {
    display: flex; gap: 8px; align-items: center; flex-wrap: wrap;
    margin-top: 10px; padding-top: 8px; border-top: 1px solid var(--line); font-size: .85rem;
  }
  .suggest { margin-top: 14px; }
  .errbox { border-color: var(--err); }
  .tierCell { vertical-align: top; white-space: nowrap; }
  .subLabel { padding-left: 18px; border-left: 2px solid var(--line); }
  .chip {
    padding: 3px 11px; border-radius: 999px; border: 1px solid var(--line);
    background: var(--panel-2); color: var(--muted); font-size: .72rem;
    cursor: pointer; line-height: 1.4;
  }
  .chip:hover { border-color: var(--fire); color: var(--text); }
  .chipActive { background: var(--fire); border-color: var(--fire); color: #1a120a; font-weight: 600; }
  .rowActive td { background: rgba(224, 115, 29, 0.06); }
  .budgetBar { display: grid; grid-template-columns: 64px 120px 1fr; gap: 8px; align-items: center; margin-top: 5px; font-size: .78rem; }
  .budgetName { color: var(--muted); }
  .budgetTrack { display: block; height: 8px; border-radius: 999px; background: var(--panel-2); border: 1px solid var(--line); overflow: hidden; }
  .budgetFill { display: block; height: 100%; border-radius: 999px; }
  .mini { padding: 1px 6px; font-size: .78rem; }
  /* Preisübersicht: kompakte Hauptzeile + aufklappbare Detailzeile */
  .thSort { cursor: pointer; user-select: none; white-space: nowrap; }
  .thSort:hover { color: var(--fire-soft); }
  th.num, td.num { text-align: right; font-variant-numeric: tabular-nums; }
  .bmNone { color: var(--muted); }
  .bmHint { font-size: .78rem; }
  .bmHead {
    display: flex; gap: 12px; align-items: center; flex-wrap: wrap;
    margin: 8px 0 0; font-size: .8rem;
  }
  .bmHead .bmCheck { display: inline-flex; align-items: center; gap: 6px; font-weight: 400; }
  .bmChips {
    display: flex; gap: 6px; align-items: center; flex-wrap: wrap;
    margin: 10px 0 2px; font-size: .8rem;
  }
  .bmChips .chip { padding: 2px 10px; font-size: .7rem; }

  /* table-layout: fixed + Prozentbreiten → kein horizontales Scrollen */
  .priceTable { table-layout: fixed; width: 100%; }
  .priceTable col.cModel { width: 26%; }
  .priceTable col.cCtx { width: 11%; }
  .priceTable col.cPrice { width: 11%; }
  .priceTable col.cBudget { width: 17%; }
  .priceTable col.cMetric { width: auto; }
  .priceTable td { overflow: hidden; }
  /* Verbrauchsampel in der Budget-Spalte */
  .budgetText { display: block; white-space: nowrap; }
  .ampel { display: flex; align-items: center; gap: 5px; font-size: .72rem; white-space: nowrap; }
  .ampelBar { flex: 1 1 auto; min-width: 30px; height: 5px; border-radius: 3px; background: var(--line); overflow: hidden; }
  .ampelFill { display: block; height: 100%; background: #3ba55d; }
  .ampel.warn .ampelFill { background: #d9a021; }
  .ampel.warn { color: #d9a021; }
  .ampel.blocked .ampelFill { background: var(--err); }
  .ampel.blocked { color: var(--err); font-weight: 600; }
  .ampelCost { display: block; font-size: .72rem; white-space: nowrap; opacity: .85; }
  .detailRow td { overflow: visible; }

  .priceRow { cursor: pointer; }
  .priceRow:hover { background: var(--panel-2); }
  .priceRow:focus-visible { outline: 2px solid var(--fire); outline-offset: -2px; }
  .priceRow.rowOpen { background: rgba(224, 115, 29, .07); }
  .chev { color: var(--fire-soft); margin-right: 6px; font-size: .7rem; }
  .modelName { display: inline-block; max-width: 100%; vertical-align: bottom; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .priceRow td.cModel { overflow: hidden; }

  /* Mini-Balken + Zahl */
  .bmCell { display: flex; align-items: center; gap: 6px; justify-content: flex-end; }
  .bmTrack {
    display: inline-block; width: 44px; height: 6px; border-radius: 999px;
    background: var(--panel-2); border: 1px solid var(--line); overflow: hidden; flex: none;
  }
  .bmFill { display: block; height: 100%; border-radius: 999px; background: var(--fire); opacity: .55; }
  .bmVal { font-variant-numeric: tabular-nums; white-space: nowrap; }

  /* Detailzeile */
  .detailRow td { background: var(--panel-2); padding: 0 8px 10px; }
  .detailBox { border-left: 2px solid var(--fire); padding: 8px 0 4px 10px; }
  .bmGrid {
    display: grid; grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 4px 18px; margin-bottom: 8px;
  }
  .bmItem { display: grid; grid-template-columns: minmax(0, 1fr) 60px 52px; gap: 8px; align-items: center; }
  .bmItem .bmTrack { width: 60px; }
  .bmItem .bmVal { text-align: right; }
  .bmLabel {
    color: var(--muted); font-size: .75rem; white-space: nowrap;
    overflow: hidden; text-overflow: ellipsis;
  }
  .bmNoneLine { margin: 0 0 8px; }
  .metaRow, .srcRow {
    display: flex; gap: 14px; flex-wrap: wrap; align-items: center;
    font-size: .78rem; color: var(--muted); border-top: 1px solid var(--line); padding-top: 7px;
  }
  .srcRow { margin-top: 6px; border-top: 0; padding-top: 0; }
  .metaRow b { color: var(--fire-soft); font-weight: 600; }
  /* Abo läuft bald ab (policy.expiring): Konto hervorheben */
  .subRow.expiring { border-left-color: var(--warn); background: var(--panel-2); border-radius: 0 8px 8px 0; }
  .subRow.expiring-now { animation: expiryPulse 2.4s ease-in-out infinite; }
  .badge.expiry { border-color: var(--warn); background: var(--warn); color: #1e1813; font-weight: 600; }
  .expiryNote { margin: 8px 0 0; padding: 8px 10px; border: 1px solid var(--warn); border-radius: 8px; background: var(--panel-2); }
  @keyframes expiryPulse {
    0%, 100% { box-shadow: 0 0 0 0 rgba(217, 161, 58, 0); }
    50% { box-shadow: 0 0 0 4px rgba(217, 161, 58, .22); }
  }

  /* ── Tab-Schaltung OpenCode ↔ Hermes (Akzentfarbe je Tab) ── */
  .tabBar { display: flex; gap: 6px; margin-bottom: 16px; }
  .tabBar .tab {
    border-radius: 10px 10px 0 0; border-bottom: 0; padding: 8px 20px;
    font-weight: 600; color: var(--muted);
  }
  .tabBar .tab:hover { color: var(--text); }
  .tabBar .tab.tabOpen { color: var(--text); border-color: var(--fire); background: var(--panel); }
  .tabBar .tab.tabHermes.tabOpen { border-color: #3bbfae; color: #7fe0d3; }
  .tabWrap.hermes .card { border-color: rgba(59, 191, 174, .38); border-left-width: 3px; }
  .tabWrap.hermes h2 { color: #7fe0d3; }
  .hermesNote {
    margin: 0 0 12px; padding: 7px 12px; font-size: .8rem; color: #bfeee6;
    border: 1px dashed rgba(59, 191, 174, .45); border-radius: 8px; background: var(--panel-2);
  }

  /* ── Wechsel-Fortschritt (Kontowechsel) ── */
  .switchNote { border-left: 3px solid var(--warn); padding: 10px 14px; }
  .switchNote.done { border-left-color: var(--ok); }
  .switchNote.failed { border-left-color: var(--err); }
  .switchPhases { display: flex; gap: 6px; flex-wrap: wrap; margin: 0 0 6px; }
  .switchPhase {
    font-size: .7rem; padding: 2px 10px; border: 1px solid var(--line);
    border-radius: 999px; color: var(--muted);
  }
  .switchPhase.past { color: var(--ok); border-color: var(--ok); opacity: .85; }
  .switchPhase.active { color: var(--text); border-color: var(--fire); font-weight: 600; }
  .switchPhase.failed { color: var(--err); border-color: var(--err); font-weight: 600; }
  .switchText { margin: 0; font-size: .85rem; }
  .switchSpinner { animation: switchPulse 1.6s ease-in-out infinite; }
  @keyframes switchPulse {
    0%, 100% { opacity: 1; }
    50% { opacity: .55; }
  }

  /* ── Ereignis-Feed (letzte Konten-Ereignisse) ── */
  .eventFeed { margin-top: 10px; }
  .eventFeed summary { cursor: pointer; color: var(--muted); font-size: .78rem; }
  .eventFeed ul { margin: 8px 0 0; padding-left: 18px; }
  .eventFeed li { margin-bottom: 5px; }
  .eventFeed li .badge { margin: 0 6px; }

  /* ── Wardrobe-Tab ── */
  .tabWrap.wardrobe .card { border-left: 3px solid var(--fire); }
  .wcNote { margin-left: 8px; font-size: .78rem; }
  .wcInfo { margin-top: 14px; }
  .wcInfo h3 { margin: 0 0 6px; font-size: .9rem; color: var(--fire-soft); }
  .wcInfo dl {
    display: grid; grid-template-columns: 110px 1fr; gap: 4px 12px;
    margin: 0; font-size: .85rem;
  }
  .wcInfo dt { color: var(--muted); font-weight: 600; }
  .wcInfo dd { margin: 0; }
  .wcFootnote { margin: 12px 0 0; font-size: .78rem; }

  /* ── Wardrobe Panel: Konfiguration + Verbrauch ── */
  .wpField { display: flex; flex-direction: column; gap: 4px; margin: 0 0 12px; }
  .wpField label { font-size: .8rem; color: var(--muted); font-weight: 600; }
  .wpField select { max-width: 460px; }
  .wpSizes { display: flex; gap: 6px; align-items: center; flex-wrap: wrap; }
  .wpSizes .chip { padding: 2px 10px; font-size: .7rem; }
  .wpSizes .chip:disabled { opacity: .35; cursor: not-allowed; }
  .wpSizes .muted { font-size: .75rem; }
  .wpHeadRow { display: flex; justify-content: space-between; align-items: center; gap: 10px; }
  .wpSummary {
    display: flex; gap: 14px; align-items: center; flex-wrap: wrap;
    margin: 4px 0 10px; font-size: .9rem;
  }
  .wpAmpelBar { flex: 0 1 150px; }
  .wpRestartNote {
    margin: 10px 0 0; padding: 8px 12px; font-size: .82rem;
    border: 1px dashed var(--warn); border-radius: 8px; background: var(--panel-2); color: var(--warn);
  }
  .wpEmpty { margin: 6px 0; }

  /* ── KI-Gateway-Tab ── */
  .tabWrap.gateway .card { border-left: 3px solid #7aa2f7; }
  .tabWrap.gateway h2 { color: #a8c4ff; }
  .tabBar .tab.tabGateway.tabOpen { border-color: #7aa2f7; color: #a8c4ff; }
  .gwChecks {
    display: grid; grid-template-columns: 110px 1fr; gap: 4px 12px;
    margin: 8px 0; font-size: .85rem;
  }
  .gwChecks dt { color: var(--muted); font-weight: 600; }
  .gwChecks dd { margin: 0; }
  .gwModels { display: flex; gap: 6px; flex-wrap: wrap; }
  .gwChip { position: relative; }
  .gwUp { color: var(--muted); font-size: .7rem; }
  .gwChip.chipActive .gwUp { color: #3a2a12; }
  .gwTip {
    display: none; position: absolute; bottom: calc(100% + 8px); left: 0; z-index: 40;
    min-width: 240px; max-width: 340px; padding: 8px 10px; text-align: left;
    font-size: .74rem; line-height: 1.5; font-weight: 400; white-space: normal;
    background: var(--panel-2); border: 1px solid var(--line); border-radius: 8px;
    box-shadow: 0 6px 18px rgba(0, 0, 0, .25); color: var(--text); pointer-events: none;
  }
  .gwTip b { display: block; margin-bottom: 2px; color: var(--fire-soft); }
  .gwTipRow { display: block; }
  .gwTip .mono { font-size: .68rem; }
  .gwChip:hover .gwTip, .gwChip:focus .gwTip, .gwChip:focus-visible .gwTip,
  .gwChip.chipActive .gwTip { display: block; }
  .gwFootnote { margin: 10px 0 0; font-size: .78rem; }

  /* ── Knowledge-Tab (obsidian-rag) ── */
  .tabWrap.knowledge .card { border-left: 3px solid #b48ce8; }
  .tabWrap.knowledge h2 { color: #cbb0f0; }
  .tabBar .tab.tabKnowledge.tabOpen { border-color: #b48ce8; color: #cbb0f0; }
  .knSnippet { max-width: 420px; white-space: normal; font-size: .82rem; }
  .knFootnote { margin: 10px 0 0; font-size: .78rem; }
</style>
