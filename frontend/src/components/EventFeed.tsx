import clsx from 'clsx'
import { ArrowRight, ShieldAlert, ShieldCheck } from 'lucide-react'
import { useEffect, useRef } from 'react'
import type { RunEvent } from '../types'
import { AgentAvatar, ROLE_STYLE } from './ui'

type Who = Record<string, { title: string; role: string }>
const TERM: Who = { done: { title: 'Case closed', role: 'treasury' }, human: { title: 'Human queue', role: 'auditor' } }

/** Live baton feed: every hand-off, note, memory/wiki access and guard decision as it happens. */
export function EventFeed({ events, who, live, showGuardOk = false }: { events: RunEvent[]; who: Who; live: boolean; showGuardOk?: boolean }) {
  const end = useRef<HTMLDivElement>(null)
  const box = useRef<HTMLOListElement>(null)
  useEffect(() => {
    const el = box.current
    if (el && el.scrollHeight - el.scrollTop - el.clientHeight < 80) end.current?.scrollIntoView({ block: 'end' })
  }, [events.length])
  const name = (id?: string | null) => (id ? (who[id] ?? TERM[id])?.title ?? id : '')
  const role = (id?: string | null) => (id ? (who[id] ?? TERM[id])?.role ?? 'intake' : 'intake')

  return (
    <div className="flex h-full min-h-0 flex-col rounded-xl border border-sky-200 bg-gradient-to-br from-sky-50 via-sky-50 to-blue-50 shadow-sm dark:border-sky-900/50 dark:from-sky-950/40 dark:via-sky-950/30 dark:to-blue-950/40">
      <div className="flex items-center gap-2 px-3 py-2.5">
        <span className="relative flex h-2 w-2">
          {live && <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-sky-400 opacity-75" />}
          <span className={clsx('relative inline-flex h-2 w-2 rounded-full', live ? 'bg-sky-500' : 'bg-gray-300 dark:bg-gray-600')} />
        </span>
        <span className="text-sm font-semibold text-sky-900 dark:text-sky-100">{live ? 'Agents are passing the baton…' : 'Baton trail'}</span>
        <span className="ml-auto text-[10px] text-sky-700/60 dark:text-sky-300/60">{events.length} events</span>
      </div>
      <ol ref={box} className="min-h-0 flex-1 space-y-1.5 overflow-y-auto border-t border-sky-200/70 bg-white/60 px-3 py-3 dark:border-sky-900/50 dark:bg-gray-950/30">
        {events.map((e) => {
          const d = e.data
          switch (e.type) {
            case 'run_started':
              return <Sys key={e.seq}>Run started on <b>{d.file}</b> · directive graph v{d.graph_version} · {d.llm}</Sys>
            case 'baton_received':
              return (
                <li key={e.seq} className="flex animate-fade-slide-in items-center gap-2 pt-1">
                  <AgentAvatar role={role(e.agent)} title={name(e.agent)} size="sm" />
                  <span className="text-[13px] font-semibold text-sky-900 dark:text-sky-100">{name(e.agent)}</span>
                  <span className="rounded-full bg-sky-100 px-1.5 py-0.5 text-[9px] font-medium uppercase tracking-wide text-sky-700 dark:bg-sky-900/50 dark:text-sky-300">
                    holds the baton · turn {d.turn}
                  </span>
                  {d.notes?.length > 0 && <span className="text-[10px] text-sky-700/60">reading note {d.notes.map((n: number) => `#${n}`).join(', ')}</span>}
                </li>
              )
            case 'memory_recalled':
              return (
                <li key={e.seq} className="animate-fade-slide-in pl-8">
                  <details className="group">
                    <summary className="inline-flex cursor-pointer list-none items-center gap-1 rounded-md bg-emerald-100 px-1.5 py-0.5 font-mono text-[11px] text-emerald-800 dark:bg-emerald-900/40 dark:text-emerald-200">
                      🧠 memory.recall · {d.count} item{d.count === 1 ? '' : 's'}
                    </summary>
                    <ul className="mt-1 space-y-0.5 pl-2 text-[11px] text-emerald-900/80 dark:text-emerald-200/80">
                      {(d.memories ?? []).map((m: string, i: number) => <li key={i}>• {m}</li>)}
                      {(d.entities ?? []).map((m: string, i: number) => <li key={`e${i}`}>• entity: {m}</li>)}
                      {!d.memories?.length && !d.entities?.length && <li className="italic">only standing firm directives</li>}
                    </ul>
                  </details>
                </li>
              )
            case 'memory_retained':
              return (
                <li key={e.seq} className="animate-fade-slide-in pl-8 text-[11px] text-emerald-800 dark:text-emerald-300">
                  <span className="rounded-md bg-emerald-100 px-1.5 py-0.5 font-mono dark:bg-emerald-900/40">📝 memory.retain</span> {d.facts?.join(' · ')}
                </li>
              )
            case 'wiki_read':
              return d.pages?.length ? (
                <li key={e.seq} className="animate-fade-slide-in pl-8 text-[11px] text-indigo-800 dark:text-indigo-300">
                  <span className="rounded-md bg-indigo-100 px-1.5 py-0.5 font-mono dark:bg-indigo-900/40">📚 wiki.read</span>{' '}
                  {d.pages.map((p: { slug: string; title: string }, i: number) => (
                    <a key={p.slug} href={`/wiki/${p.slug}`} className="hover:underline">{i ? ' · ' : ''}{p.title}</a>
                  ))}
                </li>
              ) : null
            case 'wiki_written':
              return (
                <li key={e.seq} className="animate-fade-slide-in pl-8 text-[11px] text-indigo-800 dark:text-indigo-300">
                  <span className="rounded-md bg-indigo-100 px-1.5 py-0.5 font-mono dark:bg-indigo-900/40">✍️ wiki.append</span>{' '}
                  <a href={`/wiki/${d.slug}`} className="font-medium hover:underline">{d.title}</a> <span className="opacity-80">{d.entry}</span>
                </li>
              )
            case 'guard_wiki_blocked':
              return (
                <li key={e.seq} className="ml-8 flex animate-fade-slide-in items-start gap-1.5 rounded-lg border border-amber-300 bg-amber-50 px-2.5 py-1.5 text-[12px] text-amber-800 dark:border-amber-600/50 dark:bg-amber-950/30 dark:text-amber-200">
                  <ShieldAlert className="mt-0.5 h-3.5 w-3.5 shrink-0" /><span><b>Wiki write blocked.</b> {d.reason}</span>
                </li>
              )
            case 'guard_pass':
              return showGuardOk ? (
                <li key={e.seq} className="flex animate-fade-slide-in items-center gap-1 pl-8 text-[11px] text-sky-700/70"><ShieldCheck className="h-3 w-3" /> guard ok</li>
              ) : null
            case 'guard_redirect':
              return (
                <li key={e.seq} className="ml-8 flex animate-fade-slide-in items-start gap-1.5 rounded-lg border border-amber-300 bg-amber-50 px-2.5 py-1.5 text-[12px] text-amber-800 dark:border-amber-600/50 dark:bg-amber-950/30 dark:text-amber-200">
                  <ShieldAlert className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                  <span><b>Guardrail redirect.</b> {name(e.agent)} proposed → {name(d.proposed?.to)} ({d.proposed?.intent}). {d.reason}</span>
                </li>
              )
            case 'guard_clamp':
              return (
                <li key={e.seq} className="ml-8 flex animate-fade-slide-in items-start gap-1.5 rounded-lg border border-amber-300 bg-amber-50 px-2.5 py-1.5 text-[12px] text-amber-800 dark:border-amber-600/50 dark:bg-amber-950/30 dark:text-amber-200">
                  <ShieldAlert className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                  <span><b>Policy clamp.</b> Proposed “{d.proposed}” exceeds the hard ceiling “{d.ceiling}”: {d.reasons?.join('; ')}</span>
                </li>
              )
            case 'baton_passed': {
              const s = ROLE_STYLE[role(e.agent)] ?? ROLE_STYLE.intake
              return (
                <li key={e.seq} className="animate-fade-slide-in pl-8">
                  <div className="rounded-lg border border-gray-200 bg-white px-3 py-2 shadow-sm dark:border-gray-800 dark:bg-gray-900">
                    <div className="mb-1 flex flex-wrap items-center gap-1.5 text-[11px]">
                      <span className={clsx('font-semibold', s.text)}>{name(e.agent)}</span>
                      <ArrowRight className="h-3 w-3 text-gray-400" />
                      <span className="font-semibold text-gray-700 dark:text-gray-200">{name(d.to)}</span>
                      <span className="rounded-full bg-gray-100 px-1.5 py-0.5 font-mono text-[10px] text-gray-600 dark:bg-gray-800 dark:text-gray-300">{d.intent}</span>
                      <span className="font-mono text-[10px] text-gray-400">note #{d.note?.id}{d.note?.in_reply_to ? ` ↩ #${d.note.in_reply_to}` : ''}</span>
                      <span className="ml-auto text-[10px] tabular-nums text-gray-400">{d.ms} ms{d.llm_calls ? ` · ${d.llm_calls} LLM call${d.llm_calls > 1 ? 's' : ''}` : ''}</span>
                    </div>
                    <p className="whitespace-pre-wrap text-[13px] leading-relaxed text-gray-800 dark:text-gray-200">{d.note?.body}</p>
                  </div>
                </li>
              )
            }
            case 'agent_error':
            case 'run_error':
              return <li key={e.seq} className="pl-8 font-mono text-[11px] text-rose-700 dark:text-rose-300">⚠ {e.agent ? `${name(e.agent)}: ` : ''}{d.error}</li>
            case 'run_closed':
              return <Sys key={e.seq}>Baton reached <b>{name(d.terminal)}</b> · final decision: <b>{d.decision}</b></Sys>
            case 'run_finished':
              return <Sys key={e.seq}>Finished in {(d.ms / 1000).toFixed(1)} s</Sys>
            default:
              return null
          }
        })}
        {live && (
          <li className="flex items-center gap-1 pl-8 pt-1">
            {[0, 1, 2].map((i) => <span key={i} className="h-1.5 w-1.5 animate-bounce rounded-full bg-sky-400" style={{ animationDelay: `${i * 0.15}s` }} />)}
          </li>
        )}
        <div ref={end} />
      </ol>
    </div>
  )
}

function Sys({ children }: { children: React.ReactNode }) {
  return <li className="animate-fade-slide-in text-[11px] italic text-sky-700/70 dark:text-sky-300/60">{children}</li>
}
