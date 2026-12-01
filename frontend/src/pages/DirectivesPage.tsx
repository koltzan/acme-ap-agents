import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import clsx from 'clsx'
import { AlertTriangle, History, Lock, Plus, RotateCcw, Save, ShieldCheck, Trash2, X } from 'lucide-react'
import { useEffect, useMemo, useState } from 'react'
import { toast } from 'sonner'
import { api, ApiError, ago } from '../api'
import { BatonGraph, edgeKey } from '../components/BatonGraph'
import { btn, card, input, label, ROLE_STYLE } from '../components/ui'
import type { DirectiveGraph, DirectivesPayload, Edge } from '../types'

type Tab = 'inspect' | 'add' | 'history' | 'rendered' | 'guardrails'
const clone = <T,>(x: T): T => JSON.parse(JSON.stringify(x))

export default function DirectivesPage() {
  const qc = useQueryClient()
  const live = useQuery({ queryKey: ['directives'], queryFn: api.directives })
  const health = useQuery({ queryKey: ['health'], queryFn: api.health })
  const versions = useQuery({ queryKey: ['directive-versions'], queryFn: api.directiveVersions })
  const [draft, setDraft] = useState<DirectiveGraph | null>(null)
  const [base, setBase] = useState<number>(0)
  const [sel, setSel] = useState<{ node?: string; edge?: string }>({})
  const [tab, setTab] = useState<Tab>('inspect')
  const [note, setNote] = useState('')
  const [check, setCheck] = useState<{ errors: string[]; warnings: string[]; rendered: string } | null>(null)
  const [preview, setPreview] = useState<DirectivesPayload | null>(null)

  useEffect(() => {
    if (live.data && (!draft || live.data.version !== base)) {
      setDraft(clone(live.data.graph))
      setBase(live.data.version)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [live.data])

  const dirty = useMemo(() => !!draft && !!live.data && JSON.stringify(draft) !== JSON.stringify(live.data.graph), [draft, live.data])

  // live validation against the same guardrails the server enforces on save
  useEffect(() => {
    if (!draft) return
    const t = setTimeout(() => {
      api.validateDirectives(draft, base).then(setCheck).catch((e: ApiError) => setCheck({ errors: e.detail?.errors ?? [String(e.message)], warnings: [], rendered: '' }))
    }, 250)
    return () => clearTimeout(t)
  }, [draft, base])

  const save = useMutation({
    mutationFn: (args: { graph: DirectiveGraph; note: string }) => api.saveDirectives(args.graph, base, args.note),
    onSuccess: (d) => {
      toast.success(`Saved directive graph v${d.version}`, { description: 'New runs use it immediately.' })
      setNote('')
      setPreview(null)
      qc.invalidateQueries({ queryKey: ['directives'] })
      qc.invalidateQueries({ queryKey: ['directive-versions'] })
    },
    onError: (e: ApiError) => {
      if (e.status === 409) { toast.error('Someone saved a newer version', { description: 'Reloaded the latest graph.' }); qc.invalidateQueries({ queryKey: ['directives'] }) }
      else toast.error('Blocked by guardrails', { description: (e.detail?.errors ?? [e.message]).join(' · ') })
    },
  })

  if (!draft || !live.data) return <div className="p-6 text-sm text-gray-400">Loading directive graph…</div>
  const shown = preview?.graph ?? draft
  const node = sel.node ? draft.nodes.find((n) => n.id === sel.node) : undefined
  const edgeIdx = sel.edge ? draft.edges.findIndex((e) => edgeKey(e) === sel.edge) : -1
  const edge = edgeIdx >= 0 ? draft.edges[edgeIdx] : undefined
  const update = (fn: (g: DirectiveGraph) => void) => setDraft((g) => { const c = clone(g!); fn(c); return c })

  return (
    <div className="flex h-full min-h-0 flex-col gap-3 px-6 pb-4 pt-4">
      <div className="flex flex-wrap items-center gap-2">
        <span className="rounded-full bg-gray-100 px-2.5 py-1 text-xs font-medium text-gray-600 dark:bg-gray-800 dark:text-gray-300">
          v{live.data.version} · {live.data.updated_by ?? 'system'} · {ago(live.data.updated_at)}
        </span>
        {live.data.note && <span className="truncate text-xs text-gray-400">“{live.data.note}”</span>}
        <div className="ml-auto flex gap-1.5">
          {(['inspect', 'add', 'history', 'rendered', 'guardrails'] as Tab[]).map((t) => (
            <button key={t} onClick={() => setTab(t)}
              className={clsx('rounded-lg border px-3 py-1.5 text-xs font-medium transition-colors',
                tab === t ? 'border-blue-400 bg-blue-50 text-blue-700 dark:border-blue-500 dark:bg-blue-950/40 dark:text-blue-300' : 'border-gray-200 text-gray-600 hover:bg-gray-50 dark:border-gray-700 dark:text-gray-300 dark:hover:bg-gray-800')}>
              {{ inspect: 'Inspector', add: '+ Edge', history: 'History', rendered: 'Prompt view', guardrails: 'Guardrails' }[t]}
            </button>
          ))}
        </div>
      </div>
      <p className="-mt-1 text-xs text-gray-500">
        The directive graph is what the agents follow: who may hand the baton to whom, and each agent's standing instruction. It's versioned
        (compare-and-swap, full history). <b>Flow</b> edges must be acyclic; rework paths are <span className="text-amber-600">loopbacks</span> with a use budget.
        Guardrails check every edit before it can be saved.
      </p>

      {preview && (
        <div className="flex items-center justify-between rounded-lg border border-amber-300 bg-amber-50 px-3 py-2 dark:border-amber-600/50 dark:bg-amber-950/30">
          <span className="text-xs text-amber-700 dark:text-amber-300">Previewing v{preview.version}. The live graph is v{live.data.version}.</span>
          <div className="flex gap-2">
            <button className="rounded-md bg-amber-600 px-2.5 py-1 text-xs font-medium text-white hover:bg-amber-700" onClick={() => save.mutate({ graph: preview.graph, note: `Restore v${preview.version}` })}>Restore v{preview.version}</button>
            <button className={btn.tiny} onClick={() => setPreview(null)}><X className="h-3 w-3" /></button>
          </div>
        </div>
      )}

      <div className="flex min-h-0 flex-1 flex-col gap-3 xl:flex-row">
        <div className="flex min-w-0 flex-1 flex-col gap-3">
          <BatonGraph graph={shown} height={Math.max(360, Math.min(560, window.innerHeight - 330))} dim={!!preview}
            selectedNode={sel.node} selectedEdge={sel.edge}
            onSelectNode={(id) => { setSel({ node: id }); setTab('inspect') }}
            onSelectEdge={(k) => { setSel({ edge: k }); setTab('inspect') }} />
          {check && (check.errors.length > 0 || check.warnings.length > 0) && (
            <div className="space-y-1">
              {check.errors.map((e, i) => <div key={i} className="flex items-center gap-2 rounded-lg border border-red-300 bg-red-50 px-3 py-1.5 text-xs text-red-700 dark:border-red-800 dark:bg-red-950/30 dark:text-red-300"><Lock className="h-3.5 w-3.5" /> {e}</div>)}
              {check.warnings.map((w, i) => <div key={i} className="flex items-center gap-2 rounded-lg border border-amber-300 bg-amber-50 px-3 py-1.5 text-xs text-amber-700 dark:border-amber-700 dark:bg-amber-950/30 dark:text-amber-300"><AlertTriangle className="h-3.5 w-3.5" /> {w}</div>)}
            </div>
          )}
          <div className={clsx(card, 'flex items-center gap-2 p-2.5', !dirty && 'opacity-60')}>
            <input className={clsx(input, 'flex-1')} placeholder={dirty ? 'What changed and why? (saved with the version)' : 'No unsaved changes'} value={note} onChange={(e) => setNote(e.target.value)} disabled={!dirty} />
            <button className={btn.secondary} disabled={!dirty} onClick={() => { setDraft(clone(live.data!.graph)); setSel({}) }}><RotateCcw className="h-3.5 w-3.5" /> Discard</button>
            <button className={btn.primary} disabled={!dirty || !!check?.errors.length || save.isPending} onClick={() => save.mutate({ graph: draft, note })}><Save className="h-3.5 w-3.5" /> Save v{live.data.version + 1}</button>
          </div>
        </div>

        <aside className="w-full shrink-0 overflow-y-auto rounded-xl xl:w-[340px] border border-gray-200 bg-white p-4 dark:border-gray-800 dark:bg-gray-900">
          {tab === 'inspect' && node && (
            <div className="space-y-3">
              <div className="flex items-center gap-2">
                <span className={clsx('inline-flex h-8 w-8 items-center justify-center rounded-full', ROLE_STYLE[node.role]?.bg)}>{ROLE_STYLE[node.role]?.emoji}</span>
                <div><div className="text-sm font-semibold">{node.title}</div><div className="font-mono text-[10px] text-gray-400">{node.id} · role {node.role}</div></div>
              </div>
              <p className="text-[11px] text-gray-500">{live.data.roles[node.role]}</p>
              <Field l="Title"><input className={input} value={node.title} onChange={(e) => update((g) => { g.nodes.find((n) => n.id === node.id)!.title = e.target.value })} /></Field>
              <Field l="Standing directive"><textarea className={clsx(input, 'min-h-[130px] resize-y leading-relaxed')} value={node.instruction} onChange={(e) => update((g) => { g.nodes.find((n) => n.id === node.id)!.instruction = e.target.value })} /></Field>
              <div className="grid grid-cols-2 gap-2">
                <Field l="Model">
                  <select className={input} value={node.model ?? ''} disabled={node.role === 'treasury'} onChange={(e) => update((g) => { g.nodes.find((n) => n.id === node.id)!.model = e.target.value || null })}>
                    <option value="">default ({live.data.default_model})</option>
                    {live.data.models.map((m) => <option key={m} value={m}>{m}</option>)}
                  </select>
                </Field>
                <Field l="Max turns"><input type="number" min={1} max={10} className={input} value={node.max_turns} onChange={(e) => update((g) => { g.nodes.find((n) => n.id === node.id)!.max_turns = Number(e.target.value) })} /></Field>
              </div>
              <Toggle on={node.memory} label="Memory" sub="Recall its bank + the firm bank each turn; may retain to its own bank" onChange={(v) => update((g) => { g.nodes.find((n) => n.id === node.id)!.memory = v })} />
              {node.role !== 'treasury' && <Toggle on={node.wiki} label="Wiki" sub="Read relevant pages each turn; may append to vendor dossiers and precedents" onChange={(v) => update((g) => { g.nodes.find((n) => n.id === node.id)!.wiki = v })} />}
              {node.role === 'validator' || node.skills.length ? (
                <Field l="Tools (skills)">
                  <div className="flex flex-wrap gap-1">
                    {live.data.skills.map((s) => {
                      const on = node.skills.includes(s)
                      return <button key={s} onClick={() => update((g) => { const n = g.nodes.find((x) => x.id === node.id)!; n.skills = on ? n.skills.filter((x) => x !== s) : [...n.skills, s] })}
                        className={clsx('rounded-full px-2 py-0.5 text-[10px] font-medium', on ? 'bg-emerald-100 text-emerald-700 dark:bg-emerald-900/40 dark:text-emerald-300' : 'bg-gray-100 text-gray-500 dark:bg-gray-800')}>⚡ {s}</button>
                    })}
                  </div>
                </Field>
              ) : null}
              <Field l="Hand-offs">
                <ul className="space-y-1 text-xs">
                  {draft.edges.filter((e) => e.from === node.id || e.to === node.id).map((e) => (
                    <li key={edgeKey(e)}><button className="text-left hover:text-blue-600" onClick={() => setSel({ edge: edgeKey(e) })}>
                      {e.from === node.id ? '→' : '←'} <span className="font-mono">{e.from === node.id ? e.to : e.from}</span> <span className={e.kind === 'loopback' ? 'text-amber-600' : 'text-gray-400'}>({e.label}{e.kind === 'loopback' ? ', rework' : ''})</span>{!e.enabled && ' · disabled'}
                    </button></li>
                  ))}
                </ul>
              </Field>
            </div>
          )}
          {tab === 'inspect' && edge && (
            <div className="space-y-3">
              <div className="text-sm font-semibold"><span className="font-mono">{edge.from}</span> → <span className="font-mono">{edge.to}</span></div>
              <Field l="Intent (label)"><input className={input} value={edge.label} onChange={(e) => { const v = e.target.value; update((g) => { g.edges[edgeIdx].label = v }); setSel({ edge: edgeKey({ ...edge, label: v }) }) }} /></Field>
              <Field l="Description"><input className={input} value={edge.description} onChange={(e) => update((g) => { g.edges[edgeIdx].description = e.target.value })} /></Field>
              <div className="grid grid-cols-2 gap-2">
                <Field l="Kind"><select className={input} value={edge.kind} onChange={(e) => update((g) => { g.edges[edgeIdx].kind = e.target.value as Edge['kind'] })}><option value="flow">flow</option><option value="loopback">loopback (rework)</option></select></Field>
                <Field l="Max uses / run"><input type="number" min={1} max={10} className={input} value={edge.max_uses} onChange={(e) => update((g) => { g.edges[edgeIdx].max_uses = Number(e.target.value) })} /></Field>
              </div>
              <Toggle on={edge.enabled} label="Enabled" sub="Disabled edges stay in the graph but can't carry the baton" onChange={(v) => update((g) => { g.edges[edgeIdx].enabled = v })} />
              <button className={btn.danger} onClick={() => { update((g) => { g.edges.splice(edgeIdx, 1) }); setSel({}) }}><Trash2 className="h-3.5 w-3.5" /> Remove edge</button>
            </div>
          )}
          {tab === 'inspect' && !node && !edge && <p className="text-xs text-gray-400">Click an agent or an edge on the canvas to edit it.</p>}
          {tab === 'add' && <AddEdge graph={draft} terminals={Object.keys(live.data.terminals)} onAdd={(e) => { update((g) => { g.edges.push(e) }); setSel({ edge: edgeKey(e) }); setTab('inspect') }} />}
          {tab === 'history' && (
            <div className="space-y-1.5">
              <div className="mb-2 flex items-center gap-1.5 text-sm font-semibold"><History className="h-4 w-4" /> Version history</div>
              {versions.data?.map((v) => (
                <button key={v.version} onClick={async () => setPreview(v.version === live.data!.version ? null : await api.directiveVersion(v.version))}
                  className={clsx('block w-full rounded-lg border px-2.5 py-2 text-left', (preview?.version ?? live.data!.version) === v.version ? 'border-blue-400 bg-blue-50 dark:bg-blue-950/40' : 'border-gray-200 hover:bg-gray-50 dark:border-gray-800 dark:hover:bg-gray-800')}>
                  <div className="flex items-center gap-2 text-xs font-semibold">v{v.version}{v.version === live.data!.version && <span className="rounded-full bg-emerald-100 px-1.5 text-[9px] text-emerald-700">live</span>}<span className="ml-auto text-[10px] font-normal text-gray-400">{ago(v.created_at)}</span></div>
                  <div className="truncate text-[11px] text-gray-500">{v.note} · {v.updated_by}</div>
                </button>
              ))}
            </div>
          )}
          {tab === 'rendered' && (
            <div>
              <div className="mb-2 text-sm font-semibold">What every agent reads</div>
              <p className="mb-2 text-[11px] text-gray-500">Injected into each agent's prompt at the start of its turn.</p>
              <pre className="whitespace-pre-wrap rounded-lg bg-gray-50 p-3 font-mono text-[10.5px] leading-relaxed text-gray-700 dark:bg-gray-950 dark:text-gray-300">{check?.rendered || live.data.rendered}</pre>
            </div>
          )}
          {tab === 'guardrails' && <Guardrails policy={health.data?.policy} onTry={(fn) => { update(fn); setTab('inspect') }} />}
        </aside>
      </div>
    </div>
  )
}

function Field({ l, children }: { l: string; children: React.ReactNode }) {
  return <label className="block"><span className={label}>{l}</span>{children}</label>
}

function Toggle({ on, label: l, sub, onChange, disabled }: { on: boolean; label: string; sub?: string; onChange: (v: boolean) => void; disabled?: boolean }) {
  return (
    <button disabled={disabled} onClick={() => onChange(!on)} className="flex w-full items-start gap-2.5 text-left disabled:opacity-50">
      <span className={clsx('mt-0.5 inline-flex h-4 w-7 shrink-0 items-center rounded-full p-0.5 transition-colors', on ? 'bg-blue-600' : 'bg-gray-300 dark:bg-gray-700')}>
        <span className={clsx('h-3 w-3 rounded-full bg-white shadow transition-transform', on && 'translate-x-3')} />
      </span>
      <span><span className="block text-xs font-medium text-gray-800 dark:text-gray-200">{l}</span>{sub && <span className="block text-[11px] text-gray-400">{sub}</span>}</span>
    </button>
  )
}

function AddEdge({ graph, terminals, onAdd }: { graph: DirectiveGraph; terminals: string[]; onAdd: (e: Edge) => void }) {
  const [e, setE] = useState<Edge>({ from: graph.nodes[0].id, to: graph.nodes[1]?.id ?? 'done', label: '', kind: 'flow', description: '', max_uses: 1, enabled: true })
  return (
    <div className="space-y-3">
      <div className="flex items-center gap-1.5 text-sm font-semibold"><Plus className="h-4 w-4" /> New hand-off</div>
      <div className="grid grid-cols-2 gap-2">
        <Field l="From"><select className={input} value={e.from} onChange={(x) => setE({ ...e, from: x.target.value })}>{graph.nodes.map((n) => <option key={n.id}>{n.id}</option>)}</select></Field>
        <Field l="To"><select className={input} value={e.to} onChange={(x) => setE({ ...e, to: x.target.value })}>{[...graph.nodes.map((n) => n.id), ...terminals].map((n) => <option key={n}>{n}</option>)}</select></Field>
      </div>
      <Field l="Intent"><input className={input} placeholder="e.g. second_opinion" value={e.label} onChange={(x) => setE({ ...e, label: x.target.value.replace(/\s+/g, '_') })} /></Field>
      <Field l="Description"><input className={input} value={e.description} onChange={(x) => setE({ ...e, description: x.target.value })} /></Field>
      <div className="grid grid-cols-2 gap-2">
        <Field l="Kind"><select className={input} value={e.kind} onChange={(x) => setE({ ...e, kind: x.target.value as Edge['kind'] })}><option value="flow">flow</option><option value="loopback">loopback</option></select></Field>
        <Field l="Max uses"><input type="number" min={1} max={10} className={input} value={e.max_uses} onChange={(x) => setE({ ...e, max_uses: Number(x.target.value) })} /></Field>
      </div>
      <button className={btn.primary} disabled={!e.label || e.from === e.to} onClick={() => onAdd(e)}>Add to draft</button>
      <p className="text-[11px] text-gray-400">Live validation runs as you edit. Unsafe graphs can't be saved.</p>
    </div>
  )
}

function Guardrails({ policy, onTry }: { policy?: Record<string, any>; onTry: (fn: (g: DirectiveGraph) => void) => void }) {
  const rules = [
    'Only one agent holds the baton. Every pass must follow an enabled edge, within its use budget, the receiver’s turn budget and the run’s hop budget. Otherwise it is redirected and logged.',
    'Every path to Treasury must pass through a Validator and an Approver; only an Approver or Auditor may hand the baton to Treasury.',
    'Decisions are clamped to the hard-policy ceiling: no agent can approve an invoice with a blocking error.',
    'Treasury pays only if: decision approved, ceiling approved, Audit signed off on that exact decision, amount > 0, no blocking errors, never paid before.',
    'Agents can write memory only to their own bank. The firm bank is written by the system and humans.',
    'Agents can only append to wiki vendor dossiers and precedents, one entry per turn. Playbooks and concepts are human-curated.',
    'LLM findings are capped at “warning”: only deterministic checks can block payment.',
  ]
  return (
    <div className="space-y-3">
      <div className="flex items-center gap-1.5 text-sm font-semibold"><ShieldCheck className="h-4 w-4 text-emerald-600" /> System guardrails</div>
      <p className="text-[11px] text-gray-500">These live in code, not in the graph. Agents and graph edits can't change them.</p>
      <ul className="space-y-1.5">{rules.map((r, i) => <li key={i} className="flex gap-2 text-xs text-gray-700 dark:text-gray-300"><Lock className="mt-0.5 h-3 w-3 shrink-0 text-gray-400" />{r}</li>)}</ul>
      {policy && (
        <div className="rounded-lg border border-gray-100 p-2.5 text-xs dark:border-gray-800">
          <div className={label}>Policy thresholds</div>
          <div>Scrutiny above <b>${policy.scrutiny_threshold?.toLocaleString()}</b> · always-human above <b>${policy.human_threshold?.toLocaleString()}</b></div>
          <div>Reject at <b>{policy.fraud_signals_to_reject}</b> fraud signals · price variance warn at <b>{Math.round(policy.price_variance_warn * 100)}%</b></div>
        </div>
      )}
      <div className={label}>Try to break it</div>
      <div className="flex flex-col gap-1.5">
        <button className={btn.tiny} onClick={() => onTry((g) => { g.edges.push({ from: 'validator', to: 'treasury', label: 'fast_track', kind: 'flow', description: 'skip approval', max_uses: 1, enabled: true }) })}>Let the Validator pay directly</button>
        <button className={btn.tiny} onClick={() => onTry((g) => { const e = g.edges.find((x) => x.from === 'auditor' && x.to === 'treasury'); if (e) e.enabled = false })}>Disable Audit → Treasury</button>
        <button className={btn.tiny} onClick={() => onTry((g) => { g.edges.push({ from: 'treasury', to: 'vp', label: 'reconsider', kind: 'flow', description: '', max_uses: 1, enabled: true }) })}>Create a flow cycle</button>
      </div>
    </div>
  )
}
