export type Provider = 'xai' | 'anthropic'
export interface Settings {
  xai_key_set: boolean; xai_key_hint: string | null; anthropic_key_set: boolean; anthropic_key_hint: string | null; model: string; provider: Provider; models: string[]
}
import type { Bank, DirectivesPayload, InboxRow, MemoryItem, RunDetail, RunEvent, RunRow, WikiPage, WikiPageMeta } from './types'

export class ApiError extends Error {
  constructor(message: string, public status: number, public detail: any) { super(message) }
}

async function req<T>(path: string, init?: RequestInit): Promise<T> {
  const isForm = init?.body instanceof FormData
  const r = await fetch(`/api${path}`, { ...init, headers: isForm ? undefined : { 'Content-Type': 'application/json' } })
  if (!r.ok) {
    let detail: any = r.statusText
    try { detail = (await r.json()).detail } catch { /* not json */ }
    throw new ApiError(typeof detail === 'string' ? detail : JSON.stringify(detail), r.status, detail)
  }
  return r.json()
}
const json = (b: unknown) => JSON.stringify(b)

export const api = {
  health: () => req<{ llm: string; llm_available: boolean; provider: Provider; graph_version: number; policy: Record<string, any> }>('/health'),
  invoices: () => req<InboxRow[]>('/invoices'),
  invoiceText: (name: string) => req<{ name: string; text: string }>(`/invoices/${encodeURIComponent(name)}`),
  startRun: (file: string) => req<{ run_id: string }>('/runs', { method: 'POST', body: json({ file }) }),
  uploadRun: (f: File) => {
    const fd = new FormData()
    fd.append('file', f)
    return req<{ run_id: string }>('/runs/upload', { method: 'POST', body: fd })
  },
  batch: () => req<{ batch_id: string; count: number }>('/batch', { method: 'POST', body: json({ reset_ledger: true }) }),
  runs: () => req<RunRow[]>('/runs'),
  run: (id: string) => req<RunDetail>(`/runs/${id}`),
  events: (id: string, after = 0) => req<RunEvent[]>(`/runs/${id}/events?after=${after}`),
  directives: () => req<DirectivesPayload>('/directives'),
  validateDirectives: (graph: unknown, expected_version: number) =>
    req<{ errors: string[]; warnings: string[]; rendered: string }>('/directives/validate', { method: 'POST', body: json({ graph, expected_version }) }),
  saveDirectives: (graph: unknown, expected_version: number, note: string) =>
    req<DirectivesPayload>('/directives', { method: 'PUT', body: json({ graph, expected_version, note }) }),
  directiveVersions: () => req<{ version: number; note: string; updated_by: string; created_at: string }[]>('/directives/versions'),
  directiveVersion: (v: number) => req<DirectivesPayload>(`/directives/versions/${v}`),
  banks: () => req<Bank[]>('/memory/banks'),
  bank: (bank: string, kind: string, q = '') => req<MemoryItem[]>(`/memory/${bank}?kind=${kind}&q=${encodeURIComponent(q)}`),
  remember: (bank: string, kind: string, payload: Record<string, unknown>) =>
    req<{ id: string }>(`/memory/${bank}`, { method: 'POST', body: json({ kind, payload }) }),
  forget: (kind: string, id: string) => req<{ ok: boolean }>(`/memory/${kind}/${id}`, { method: 'DELETE' }),
  wiki: () => req<{ sections: Record<string, string>; agent_writable: string[]; pages: WikiPageMeta[] }>('/wiki'),
  wikiPage: (slug: string) => req<WikiPage>(`/wiki/page/${slug}`),
  wikiRevisions: (slug: string) => req<{ id: number; revision: number; author: string; note: string; run_id: string | null; created_at: string; size: number }[]>(`/wiki/page/${slug}/revisions`),
  wikiRevision: (slug: string, rev: number) => req<WikiPage & { author: string }>(`/wiki/page/${slug}/revisions/${rev}`),
  wikiSearch: (q: string) => req<{ slug: string; section: string; title: string; snippet: string }[]>(`/wiki/search?q=${encodeURIComponent(q)}`),
  wikiSave: (p: { slug?: string; section: string; title: string; body: string; note?: string }) => req<WikiPage>('/wiki/page', { method: 'PUT', body: json(p) }),
  settings: () => req<Settings>('/settings'),
  testSettings: (provider: Provider, key?: string) =>
    req<{ ok: boolean; models: string[] }>('/settings/test', { method: 'POST', body: json({ provider, [provider === 'xai' ? 'xai_api_key' : 'anthropic_api_key']: key || null }) }),
  saveSettings: (s: { xai_api_key?: string; anthropic_api_key?: string; model?: string }) => req<Settings>('/settings', { method: 'PUT', body: json(s) }),
  ledger: () => req<{ invoices: any[]; payments: any[]; inventory: any[]; vendors: any[] }>('/ledger'),
  reset: (opts: { ledger?: boolean; memory?: boolean; runs?: boolean }) => req('/reset', { method: 'POST', body: json(opts) }),
}

export function streamRun(id: string, onEvent: (e: RunEvent) => void): () => void {
  const es = new EventSource(`/api/runs/${id}/stream`)
  es.onmessage = (m) => {
    const ev = JSON.parse(m.data) as RunEvent
    onEvent(ev)
    if (ev.type === 'run_finished') es.close()
  }
  es.onerror = () => es.close()
  return () => es.close()
}

export const money = (x: number | null | undefined) =>
  x == null ? '—' : `$${x.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`

export function ago(iso?: string | null) {
  if (!iso) return ''
  const s = (Date.now() - new Date(iso).getTime()) / 1000
  if (s < 45) return 'just now'
  if (s < 3600) return `${Math.round(s / 60)}m ago`
  if (s < 86400) return `${Math.round(s / 3600)}h ago`
  return `${Math.round(s / 86400)}d ago`
}
