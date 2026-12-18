<script setup>
// The "Threads" pane, the Senders pane's counterpart grouped by subject. It
// shares the lower-right slot with the Senders pane (SideTabs switches them).
// Two modes driven by the shared filters:
//
//   1. Threads table (default): one row per subject thread — messages whose
//      subjects match once Re:/Fwd:-style prefixes and [list] tags are removed
//      (see subjects.py) — searchable and sortable, with infinite scroll. A
//      `list` filter narrows the table to that list's threads.
//   2. Thread detail (a `thread` filter): the thread's aggregates from
//      GET /api/summary, its history rug, and its participants (the Senders
//      table scoped to the thread). Clicking a participant adds a sender
//      filter, so the messages pane shows that sender's posts in the thread.
//
// Data:   GET /api/threads?q&sort&order&page&list   (paged, appended on scroll)
//         GET /api/threads/timelines?key…&list      (per-thread rugs)
//         GET /api/summary?thread                   (the detail card)
//         GET /api/threads?key                      (the detail's subject, lists, dates)
//         GET /api/senders?thread                   (the detail's participants)
import { ref, computed, watch, onMounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { get } from '../api'
import { fmtDate, fmtInt } from '../lib/format'
import { TIMELINE_BUCKETS } from '../lib/labels'
import { useFiltersStore } from '../stores/filters'
import { useUiStore } from '../stores/ui'
import MixBar from './MixBar.vue'
import MixSummary from './MixSummary.vue'
import SideTabs from './SideTabs.vue'
import TimelineRug from './TimelineRug.vue'

const filters = useFiltersStore()
const ui = useUiStore()
const route = useRoute()
const router = useRouter()

// --- fetch state ------------------------------------------------------------
const threads = ref([])
const total = ref(0)
const loading = ref(false)
const page = ref(1)

const q = ref('')
const sort = ref('recent')
const order = ref('desc')

let fetchToken = 0
async function fetchPage(pageNo, append) {
  const token = ++fetchToken
  loading.value = true
  try {
    const data = await get('/threads', {
      q: q.value || undefined,
      sort: sort.value,
      order: order.value,
      page: pageNo,
      per_page: 60,
      list: filters.list || undefined,
      include_excluded: ui.showAllThreads ? 'true' : undefined,
    })
    if (token !== fetchToken) return
    const got = data.threads || []
    threads.value = append ? threads.value.concat(got) : got
    total.value = data.total || 0
    page.value = pageNo
    loadHistories(got, !append)
  } catch {
    if (token === fetchToken && !append) {
      threads.value = []
      total.value = 0
    }
  } finally {
    if (token === fetchToken) loading.value = false
  }
}

function refresh() {
  fetchPage(1, false)
}
function loadMore() {
  if (loading.value || threads.value.length >= total.value) return
  fetchPage(page.value + 1, true)
}

// --- per-thread history rugs --------------------------------------------------
// Same point shape and shared x-domain as the Senders pane's rugs. Keys are
// subjects and can be long, so they are requested in batches that keep each
// URL well under common request-line limits.
const history = ref({}) // thread key -> [{id, t, bucket}]
const historyStart = ref(null)
const historyEnd = ref(null)
const URL_BUDGET = 3000

function historyPoints(entry) {
  return (entry?.points || []).map(([id, t, bucket]) => ({
    id,
    t: t * 1000,
    bucket: TIMELINE_BUCKETS[bucket] || 'unscored',
  }))
}

function batches(keys) {
  const out = []
  let cur = []
  let len = 0
  for (const k of keys) {
    const cost = encodeURIComponent(k).length + 5
    if (cur.length && len + cost > URL_BUDGET) {
      out.push(cur)
      cur = []
      len = 0
    }
    cur.push(k)
    len += cost
  }
  if (cur.length) out.push(cur)
  return out
}

let historyToken = 0
async function loadHistories(entries, reset) {
  if (reset) {
    historyToken += 1
    history.value = {}
    historyStart.value = null
    historyEnd.value = null
  }
  const token = historyToken
  const keys = entries.map((e) => e.key).filter((k) => !(k in history.value))
  for (const chunk of batches(keys)) {
    try {
      const data = await get('/threads/timelines', {
        key: chunk,
        list: filters.list || undefined,
      })
      if (token !== historyToken) return
      historyStart.value = data?.start != null ? data.start * 1000 : null
      historyEnd.value = data?.end != null ? data.end * 1000 : null
      const next = { ...history.value }
      for (const [key, entry] of Object.entries(data?.threads || {})) {
        next[key] = historyPoints(entry)
      }
      history.value = next
    } catch {
      // The rugs decorate rows the table already shows.
    }
  }
}

watch(
  () => filters.list,
  () => refresh(),
)
watch(
  () => ui.showAllThreads,
  () => refresh(),
)

onMounted(() => {
  refresh()
  loadDetail()
})

// --- thread detail mode -------------------------------------------------------
const detailMode = computed(() => !!filters.thread)

const detailSummary = ref(null) // GET /summary?thread
const detailInfo = ref(null) // the thread's own /threads row (subject, lists, dates)
const participants = ref([]) // GET /senders?thread
const detailHistory = ref(null) // {points, start, end}
const detailLoading = ref(false)
const detailError = ref(null)
let detailToken = 0

async function loadDetail() {
  const key = filters.thread
  if (!key) return
  const token = ++detailToken
  detailLoading.value = true
  detailError.value = null
  try {
    const [summary, info, senders, timeline] = await Promise.all([
      get('/summary', { thread: key }),
      get('/threads', { key, include_excluded: 'true' }),
      get('/senders', { thread: key, include_excluded: 'true', per_page: 200 }),
      get('/threads/timelines', { key }),
    ])
    if (token !== detailToken) return
    detailSummary.value = summary
    detailInfo.value = (info?.threads || []).find((t) => t.key === key) || null
    participants.value = senders?.senders || []
    const normalized = Object.keys(timeline?.threads || {})[0]
    // A thread spans days or weeks, so its rug takes the thread's own extent
    // (null bounds) rather than the corpus-wide domain the table rows share.
    detailHistory.value = {
      points: historyPoints(timeline?.threads?.[normalized]),
      start: null,
      end: null,
    }
  } catch (err) {
    if (token === detailToken) {
      detailSummary.value = null
      detailError.value = err instanceof Error ? err.message : String(err)
    }
  } finally {
    if (token === detailToken) detailLoading.value = false
  }
}

watch(
  () => filters.thread,
  () => loadDetail(),
)

const detailCard = computed(() => {
  const s = detailSummary.value
  if (!s) return null
  const info = detailInfo.value
  return {
    subject: info?.subject || filters.thread,
    lists: info?.lists || [],
    first: fmtDate(info?.first_date),
    last: fmtDate(info?.last_date),
    total: fmtInt(s.total),
    senders: fmtInt(participants.value.length),
    mix: s.label_distribution || {},
    tooShort: s.too_short || 0,
    people: participants.value.map((p) => ({
      key: p.type === 'person' ? 'p' + p.person_id : 'a' + p.address_id,
      name: p.name,
      title: (p.emails || []).join(', '),
      count: fmtInt(p.message_count),
      counts: p.label_counts || {},
      tooShort: p.too_short_count || 0,
      click: () =>
        p.type === 'person'
          ? filters.setFilter('person', String(p.person_id))
          : filters.setFilter('address', p.emails[0]),
    })),
  }
})

function closeDetail() {
  filters.setFilter('thread', '')
}

function openRugMessage(id) {
  router.push({ path: `/messages/${id}`, query: route.query })
}

function applyHistoryRange(range) {
  filters.patch({ date_from: range.from, date_to: range.to })
}

const paneSub = computed(() =>
  detailMode.value
    ? 'thread across all lists'
    : filters.list
      ? `threads on ${filters.list} · by subject`
      : 'by subject, ignoring Re:/Fwd: and [list] tags',
)

// --- search (debounced) -----------------------------------------------------
const qLocal = ref('')
let qTimer = null
function setQ(e) {
  qLocal.value = e.target.value
  clearTimeout(qTimer)
  const val = e.target.value
  qTimer = setTimeout(() => {
    q.value = val.trim()
    refresh()
  }, 250)
}

// --- sorting ----------------------------------------------------------------
// Each column's first click sorts in its natural direction; a second flips it.
const NATURAL = { name: 'asc', count: 'desc', ai: 'desc', recent: 'desc' }
function sortBy(key) {
  if (sort.value === key) order.value = order.value === 'asc' ? 'desc' : 'asc'
  else {
    sort.value = key
    order.value = NATURAL[key]
  }
  refresh()
}
function ind(key) {
  return sort.value === key ? (order.value === 'asc' ? ' ▲' : ' ▼') : ''
}

// --- rows -------------------------------------------------------------------
const rows = computed(() =>
  threads.value.map((t) => ({
    key: t.key,
    subject: t.subject,
    title: t.lists.length > 1 ? `${t.subject} — ${t.lists.join(', ')}` : t.subject,
    senders: fmtInt(t.sender_count),
    count: fmtInt(t.message_count),
    last: fmtDate(t.last_date).slice(0, 10),
    counts: t.label_counts || {},
    tooShort: t.too_short_count || 0,
    history: history.value[t.key] || null,
    excluded: !!t.excluded_from_scoring,
  })),
)

const empty = computed(() => !loading.value && total.value === 0)
const loadedNote = computed(
  () =>
    `${fmtInt(threads.value.length)} of ${fmtInt(total.value)} loaded` +
    (threads.value.length < total.value ? ' · scroll for more' : ''),
)

function onScroll(e) {
  const el = e.target
  if (el.scrollTop + el.clientHeight >= el.scrollHeight - 240) loadMore()
}

function showThread(row) {
  filters.setFilter('thread', row.key)
}
</script>

<template>
  <div class="card">
    <div class="pane-header">
      <SideTabs />
      <span class="pane-subtitle" :title="paneSub">{{ paneSub }}</span>
      <label
        v-if="!detailMode"
        class="show-all"
        title="Show threads whose mail is all auto-generated, and so is never scored"
      >
        <input
          type="checkbox"
          class="show-all-input"
          role="switch"
          :checked="ui.showAllThreads"
          :aria-checked="ui.showAllThreads"
          @change="ui.setShowAllThreads($event.target.checked)"
        />
        <span class="switch" aria-hidden="true"><span class="switch-knob"></span></span>
        <span class="show-all-text">Show All</span>
      </label>
      <span style="flex: 1;"></span>
      <input
        v-if="!detailMode"
        type="search"
        placeholder="search threads…"
        :value="qLocal"
        class="threads-search"
        @input="setQ"
      />
    </div>

    <!-- thread detail -->
    <div v-if="detailMode" class="pane-body threads-detail">
      <div v-if="detailLoading && !detailCard" class="detail-status">loading…</div>
      <div v-else-if="detailError" class="detail-status detail-error">{{ detailError }}</div>
      <template v-else-if="detailCard">
        <div class="detail-head">
          <div class="detail-name">{{ detailCard.subject }}</div>
          <button class="close-x" title="Clear selection" @click="closeDetail">×</button>
        </div>
        <div class="detail-meta mono">
          <span v-if="detailCard.lists.length">{{ detailCard.lists.join(', ') }}</span>
          <span v-if="detailCard.first"> · {{ detailCard.first }} → {{ detailCard.last }}</span>
        </div>
        <div class="detail-stats">
          <div class="tile">
            <div class="tile-val">{{ detailCard.total }}</div>
            <div class="tile-cap">Posts</div>
          </div>
          <div class="tile">
            <div class="tile-val">{{ detailCard.senders }}</div>
            <div class="tile-cap">Senders</div>
          </div>
          <div class="detail-mix">
            <TimelineRug
              v-if="detailHistory && detailHistory.points.length"
              :points="detailHistory.points"
              :start="detailHistory.start"
              :end="detailHistory.end"
              :height="26"
              @open="openRugMessage"
              @range="applyHistoryRange"
            />
            <MixSummary
              :counts="detailCard.mix"
              :too-short="detailCard.tooShort"
              :clickable="true"
              @select="(l) => filters.setFilter('label', l)"
            />
          </div>
        </div>
        <template v-if="!ui.anonymous">
          <div class="section-head">Participants</div>
          <div class="minirow-head">
            <span>Sender</span>
            <span style="text-align: right;">Msgs</span>
            <span>Analysis</span>
          </div>
          <div
            v-for="p in detailCard.people"
            :key="p.key"
            class="minirow"
            :title="`Show ${p.title}'s messages in this thread`"
            @click="p.click"
          >
            <span class="minirow-name">{{ p.name }}</span>
            <span class="minirow-count mono">{{ p.count }}</span>
            <MixBar :counts="p.counts" :too-short="p.tooShort" :height="9" />
          </div>
        </template>
      </template>
    </div>

    <div v-else class="pane-body threads-scroll" @scroll="onScroll">
      <div class="threads-head">
        <span class="sortable" @click="sortBy('name')">Thread{{ ind('name') }}</span>
        <span style="text-align: right;" title="Distinct senders">Senders</span>
        <span class="sortable" style="text-align: right;" @click="sortBy('count')"
          >Emails{{ ind('count') }}</span
        >
        <span class="sortable" style="text-align: right;" @click="sortBy('recent')"
          >Last{{ ind('recent') }}</span
        >
        <span class="sortable" title="Sort by AI + Mixed count" @click="sortBy('ai')"
          >Aggregate analysis{{ ind('ai') }}</span
        >
      </div>

      <div v-for="row in rows" :key="row.key" class="threads-row">
        <span class="thread-name" :title="row.title" @click="showThread(row)"
          >{{ row.subject
          }}<span
            v-if="row.excluded"
            class="excluded-tag"
            title="All of this thread's mail is auto-generated, so none of it is scored"
            >excluded</span
          ></span
        >
        <span class="thread-num mono">{{ row.senders }}</span>
        <span class="thread-num mono">{{ row.count }}</span>
        <span class="thread-num mono">{{ row.last }}</span>
        <span class="agg-cell">
          <TimelineRug
            v-if="row.history && row.history.length"
            :points="row.history"
            :start="historyStart"
            :end="historyEnd"
            :height="12"
            @open="openRugMessage"
          />
          <MixBar :counts="row.counts" :too-short="row.tooShort" :height="9" />
        </span>
      </div>

      <div v-if="empty" class="threads-empty">No threads match this search.</div>
    </div>

    <div v-if="!detailMode" class="threads-footer">{{ loadedNote }}</div>
  </div>
</template>

<style scoped>
.mono {
  font-family: var(--mono);
}
/* The tabs leave less room in the header: keep the subtitle to one line. */
.pane-subtitle {
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  min-width: 0;
}

/* --- thread detail mode --- */
.threads-detail {
  padding: 10px 12px;
}
.detail-status {
  font-size: 11.5px;
  color: var(--text-muted);
  padding: 4px 0;
}
.detail-error {
  color: var(--danger);
}
.detail-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
}
.detail-name {
  font-size: 14px;
  font-weight: 700;
}
.close-x {
  border: none;
  background: none;
  color: var(--text-muted);
  cursor: pointer;
  font-size: 14px;
  padding: 0 2px;
}
.detail-meta {
  font-size: 10.5px;
  color: var(--text-secondary);
}
.detail-stats {
  display: flex;
  gap: 10px;
  align-items: flex-start;
  margin-top: 8px;
}
.detail-mix {
  flex: 1;
  min-width: 0;
  padding-top: 1px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.tile {
  background: var(--tile);
  border-radius: 4px;
  padding: 5px 8px;
  flex: none;
  min-width: 52px;
}
.tile-val {
  font-size: 14px;
  font-weight: 700;
  font-family: var(--mono);
}
.tile-cap {
  font-size: 9.5px;
  color: var(--text-muted);
  text-transform: uppercase;
  letter-spacing: 0.04em;
  font-weight: 700;
}
.section-head {
  font-size: 10px;
  font-weight: 700;
  text-transform: uppercase;
  letter-spacing: 0.05em;
  color: var(--text-muted);
  margin: 12px 0 3px;
}
.minirow-head,
.minirow {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 36px 150px;
  gap: 6px;
  align-items: center;
}
.minirow-head {
  border-bottom: 1px solid var(--border);
  padding: 0 0 2px;
  font-size: 9.5px;
  font-weight: 700;
  text-transform: uppercase;
  letter-spacing: 0.05em;
  color: var(--text-muted);
}
.minirow {
  border-bottom: 1px solid var(--border-row);
  cursor: pointer;
  padding: 3px 0;
  font-size: 11.5px;
}
.minirow:hover {
  background: var(--hover-row);
}
.minirow-name {
  font-weight: 500;
  color: var(--text-name);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.minirow:hover .minirow-name {
  color: var(--accent);
}
.minirow-count {
  text-align: right;
  color: var(--text-secondary);
}

/* --- "Show All" toggle switch: identical to the Senders pane's control --- */
.show-all {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 22px;
  cursor: pointer;
  user-select: none;
}
.show-all-text {
  font-size: 11px;
  font-weight: 600;
  color: var(--text-secondary);
  white-space: nowrap;
}
.show-all-input {
  position: absolute;
  width: 1px;
  height: 1px;
  opacity: 0;
  margin: 0;
}
.switch {
  position: relative;
  display: inline-block;
  width: 26px;
  height: 14px;
  border-radius: 7px;
  background: var(--border);
  transition: background 0.12s ease;
  flex: none;
}
.switch-knob {
  position: absolute;
  top: 2px;
  left: 2px;
  width: 10px;
  height: 10px;
  border-radius: 50%;
  background: #ffffff;
  box-shadow: 0 1px 1px rgba(0, 0, 0, 0.25);
  transition: transform 0.12s ease;
}
.show-all-input:checked + .switch {
  background: var(--accent);
}
.show-all-input:checked + .switch .switch-knob {
  transform: translateX(12px);
}
.show-all-input:focus-visible + .switch {
  outline: 2px solid var(--accent);
  outline-offset: 1px;
}
.excluded-tag {
  margin-left: 5px;
  padding: 0 4px;
  border: 1px solid var(--border);
  border-radius: 3px;
  font-family: var(--font);
  font-size: 9px;
  font-weight: 600;
  text-transform: uppercase;
  letter-spacing: 0.02em;
  color: var(--text-muted);
  vertical-align: middle;
}
.threads-search {
  font-size: 11px;
  height: 21px;
  padding: 0 6px;
  border: 1px solid var(--border);
  border-radius: 3px;
  width: 150px;
  box-sizing: border-box;
}
.threads-scroll {
  padding: 0 12px 10px;
}

/* --- sticky column header + rows --- */
.threads-head,
.threads-row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 50px 50px 72px 150px;
  gap: 6px;
}
.threads-head {
  border-bottom: 1px solid var(--border);
  padding: 8px 0 2px;
  font-size: 9.5px;
  font-weight: 700;
  text-transform: uppercase;
  letter-spacing: 0.05em;
  color: var(--text-muted);
  position: sticky;
  top: 0;
  z-index: 5;
  background: var(--surface);
}
.threads-head .sortable {
  cursor: pointer;
}
.threads-head .sortable:hover {
  color: var(--accent);
}
.threads-row {
  align-items: center;
  border-bottom: 1px solid var(--border-row);
  padding: 3px 0;
  font-size: 11.5px;
}
.threads-row:hover {
  background: var(--hover-row);
}
.thread-name {
  font-weight: 500;
  color: var(--text-name);
  cursor: pointer;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.thread-name:hover {
  color: var(--accent);
}
.thread-num {
  text-align: right;
  color: var(--text-secondary);
}
.agg-cell {
  display: flex;
  flex-direction: column;
  gap: 3px;
  min-width: 0;
}

/* --- empty / footer --- */
.threads-empty {
  font-size: 10.5px;
  color: var(--text-muted);
  padding: 4px 0;
}
.threads-footer {
  flex: none;
  padding: 3px 12px;
  border-top: 1px solid var(--border);
  background: var(--toolbar);
  font-size: 10.5px;
  color: var(--text-muted);
  font-family: var(--mono);
}
</style>
