import clsx from 'clsx'
import dagre from 'dagre'
import { Maximize2, Minus, Plus } from 'lucide-react'
import { useEffect, useMemo, useRef, useState } from 'react'
import type { DirectiveGraph, Edge } from '../types'
import { ROLE_STYLE } from './ui'

export const edgeKey = (e: Pick<Edge, 'from' | 'to' | 'label'>) => `${e.from}>${e.to}:${e.label}`

export interface BatonState {
  holder?: string | null
  visited?: Record<string, number>          // node id -> turns held
  traversed?: Record<string, number>       // edge key -> times used
  redirected?: Set<string>                  // edge keys a guard proposed-but-blocked
  terminal?: string | null
}

const NODE_W = 184
const NODE_H = 84
const TERM_W = 112
const TERM_H = 40
const TERMINALS: Record<string, { label: string; emoji: string }> = { done: { label: 'Case closed', emoji: '✅' }, human: { label: 'Human queue', emoji: '🙋' } }

export function BatonGraph({
  graph, baton, selectedNode, selectedEdge, onSelectNode, onSelectEdge, height = 420, dim = false,
}: {
  graph: DirectiveGraph
  baton?: BatonState
  selectedNode?: string | null
  selectedEdge?: string | null
  onSelectNode?: (id: string) => void
  onSelectEdge?: (key: string) => void
  height?: number
  dim?: boolean
}) {
  const layout = useMemo(() => {
    const g = new dagre.graphlib.Graph({ multigraph: true })
    g.setGraph({ rankdir: 'LR', nodesep: 40, ranksep: 58, marginx: 24, marginy: 24 })
    g.setDefaultEdgeLabel(() => ({}))
    graph.nodes.forEach((n) => g.setNode(n.id, { width: NODE_W, height: NODE_H }))
    const usedTerms = new Set(graph.edges.filter((e) => e.to in TERMINALS).map((e) => e.to))
    usedTerms.forEach((t) => g.setNode(t, { width: TERM_W, height: TERM_H }))
    graph.edges.filter((e) => e.kind === 'flow').forEach((e) => g.setEdge(e.from, e.to, { label: e.label }, edgeKey(e)))
    dagre.layout(g)
    const pos: Record<string, { x: number; y: number; w: number; h: number }> = {}
    g.nodes().forEach((id) => {
      const n = g.node(id)
      if (n) pos[id] = { x: n.x, y: n.y, w: n.width, h: n.height }
    })
    const flow: Record<string, { x: number; y: number }[]> = {}
    g.edges().forEach((ed) => {
      flow[ed.name as string] = g.edge(ed).points
    })
    const gi = g.graph() as { width?: number; height?: number }
    return { pos, flow, width: (gi.width ?? 600) + 40, height: (gi.height ?? 300) + 120 }
  }, [graph])

  // pan / zoom (drag to pan, ctrl/⌘ + wheel or buttons to zoom, auto-fit until the user interacts)
  const wrap = useRef<HTMLDivElement>(null)
  const [view, setView] = useState({ x: 0, y: 0, k: 1 })
  const [touched, setTouched] = useState(false)
  const drag = useRef<{ x: number; y: number; vx: number; vy: number } | null>(null)
  const fit = () => {
    const el = wrap.current
    if (!el) return
    const k = Math.min(1.25, Math.max(0.15, Math.min(el.clientWidth / layout.width, height / layout.height)))
    setView({ k, x: (el.clientWidth - layout.width * k) / 2, y: (height - layout.height * k) / 2 + 30 * k })
  }
  useEffect(() => {
    if (!touched) fit()
    const ro = new ResizeObserver(() => !touched && fit())
    if (wrap.current) ro.observe(wrap.current)
    return () => ro.disconnect()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [layout, touched, height])

  const zoom = (f: number) => {
    setTouched(true)
    setView((v) => ({ ...v, k: Math.min(1.75, Math.max(0.12, v.k * f)) }))
  }

  const loopPath = (e: Edge) => {
    const a = layout.pos[e.from], b = layout.pos[e.to]
    if (!a || !b) return ''
    const bulge = 70 + Math.abs(a.x - b.x) * 0.12
    const sx = a.x, sy = a.y - a.h / 2, tx = b.x, ty = b.y - b.h / 2
    return `M ${sx} ${sy} C ${sx} ${sy - bulge}, ${tx} ${ty - bulge}, ${tx} ${ty}`
  }
  const loopMid = (e: Edge) => {
    const a = layout.pos[e.from], b = layout.pos[e.to]
    if (!a || !b) return { x: 0, y: 0 }
    const bulge = 70 + Math.abs(a.x - b.x) * 0.12
    return { x: (a.x + b.x) / 2, y: Math.min(a.y - a.h / 2, b.y - b.h / 2) - bulge * 0.75 }
  }

  const visited = baton?.visited ?? {}
  const traversed = baton?.traversed ?? {}

  return (
    <div
      ref={wrap}
      className={clsx('graph-grid relative overflow-hidden rounded-xl border border-gray-200 bg-gray-50/50 dark:border-gray-800 dark:bg-gray-900/40', dim && 'opacity-60')}
      style={{ height }}
      onMouseDown={(e) => {
        if ((e.target as HTMLElement).closest('[data-node],[data-edge]')) return
        drag.current = { x: e.clientX, y: e.clientY, vx: view.x, vy: view.y }
      }}
      onMouseMove={(e) => {
        if (!drag.current) return
        setTouched(true)
        setView((v) => ({ ...v, x: drag.current!.vx + e.clientX - drag.current!.x, y: drag.current!.vy + e.clientY - drag.current!.y }))
      }}
      onMouseUp={() => (drag.current = null)}
      onMouseLeave={() => (drag.current = null)}
      onWheel={(e) => {
        if (e.ctrlKey || e.metaKey) zoom(e.deltaY < 0 ? 1.08 : 0.92)
      }}
    >
      <svg width="100%" height="100%" className="cursor-grab active:cursor-grabbing">
        <defs>
          {[
            ['arrow', 'fill-gray-400 dark:fill-gray-500'],
            ['arrow-amber', 'fill-amber-500'],
            ['arrow-live', 'fill-blue-600 dark:fill-blue-400'],
          ].map(([id, c]) => (
            <marker key={id} id={id} viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
              <path d="M 0 0 L 10 5 L 0 10 z" className={c} />
            </marker>
          ))}
        </defs>
        <g transform={`translate(${view.x},${view.y}) scale(${view.k})`}>
          {/* flow edges */}
          {graph.edges.filter((e) => e.kind === 'flow').map((e) => {
            const pts = layout.flow[edgeKey(e)]
            if (!pts) return null
            const k = edgeKey(e)
            const used = traversed[k] ?? 0
            const sel = selectedEdge === k
            const d = pts.map((p, i) => `${i ? 'L' : 'M'} ${p.x} ${p.y}`).join(' ')
            const mid = pts[Math.floor(pts.length / 2)]
            return (
              <g key={k} data-edge onClick={() => onSelectEdge?.(k)} className={clsx(onSelectEdge && 'cursor-pointer')}>
                <path d={d} fill="none" stroke="transparent" strokeWidth={14} />
                <path
                  d={d}
                  fill="none"
                  strokeWidth={used ? 2.25 : 1.5}
                  markerEnd={used ? 'url(#arrow-live)' : 'url(#arrow)'}
                  className={clsx(
                    !e.enabled && 'opacity-30',
                    used ? 'stroke-blue-600 dark:stroke-blue-400' : 'stroke-gray-400 dark:stroke-gray-500',
                    used && baton?.holder && 'edge-flow',
                    sel && 'stroke-blue-500',
                  )}
                  strokeDasharray={!e.enabled ? '3 4' : undefined}
                />
                <EdgeLabel x={mid.x} y={mid.y - 8} text={e.label} count={used} max={e.max_uses} tone={sel ? 'sel' : used ? 'live' : 'flow'} />
              </g>
            )
          })}
          {/* loopback (rework) edges */}
          {graph.edges.filter((e) => e.kind === 'loopback').map((e) => {
            const k = edgeKey(e)
            const used = traversed[k] ?? 0
            const sel = selectedEdge === k
            const m = loopMid(e)
            return (
              <g key={k} data-edge onClick={() => onSelectEdge?.(k)} className={clsx(onSelectEdge && 'cursor-pointer')}>
                <path d={loopPath(e)} fill="none" stroke="transparent" strokeWidth={14} />
                <path
                  d={loopPath(e)}
                  fill="none"
                  strokeWidth={used ? 2.25 : 1.5}
                  strokeDasharray="5 4"
                  markerEnd="url(#arrow-amber)"
                  className={clsx('stroke-amber-500/80', !e.enabled && 'opacity-30', used && 'stroke-amber-600', sel && 'stroke-blue-500')}
                />
                <EdgeLabel x={m.x} y={m.y} text={`⤴ ${e.label}`} count={used} max={e.max_uses} tone={sel ? 'sel' : 'loop'} />
              </g>
            )
          })}
          {/* agent nodes */}
          {graph.nodes.map((n) => {
            const p = layout.pos[n.id]
            if (!p) return null
            const s = ROLE_STYLE[n.role] ?? ROLE_STYLE.intake
            const holding = baton?.holder === n.id
            const turns = visited[n.id] ?? 0
            const sel = selectedNode === n.id
            return (
              <foreignObject key={n.id} x={p.x - p.w / 2} y={p.y - p.h / 2} width={p.w} height={p.h} data-node onClick={() => onSelectNode?.(n.id)}>
                <div
                  className={clsx(
                    'relative h-full w-full overflow-hidden rounded-xl border px-3 py-2 shadow-sm transition-colors',
                    onSelectNode && 'cursor-pointer',
                    sel ? 'border-blue-500 bg-blue-50 dark:border-blue-400 dark:bg-blue-950/50'
                      : holding ? 'border-blue-500 bg-white ring-4 ring-blue-500/20 dark:bg-gray-900'
                      : turns ? 'border-gray-300 bg-white dark:border-gray-600 dark:bg-gray-900'
                      : 'border-gray-200 bg-white hover:border-blue-300 dark:border-gray-700 dark:bg-gray-900 dark:hover:border-blue-600',
                    baton && !turns && !holding && 'opacity-70',
                  )}
                >
                  <div className="flex items-center gap-2">
                    <span className={clsx('inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-full text-[12px]', s.bg)}>{s.emoji}</span>
                    <div className="min-w-0">
                      <div className="truncate text-[13px] font-semibold leading-tight text-gray-800 dark:text-gray-100">{n.title}</div>
                      <div className="truncate font-mono text-[10px] text-gray-400">{n.id === n.role ? n.id : `${n.id} · ${n.role}`}</div>
                    </div>
                    {holding && (
                      <span className="ml-auto flex items-center gap-1 rounded-full bg-blue-600 px-1.5 py-0.5 text-[9px] font-semibold uppercase tracking-wide text-white animate-baton-pulse">
                        🏁 baton
                      </span>
                    )}
                    {!holding && turns > 0 && <span className="ml-auto rounded-full bg-gray-100 px-1.5 py-0.5 text-[9px] text-gray-500 dark:bg-gray-800">{turns}×</span>}
                  </div>
                  <div className="mt-1.5 flex gap-1 overflow-hidden whitespace-nowrap">
                    <span className={clsx('rounded-full px-1.5 py-0.5 text-[9px] font-medium', n.role !== 'treasury' ? 'bg-blue-100 text-blue-700 dark:bg-blue-900/40 dark:text-blue-300' : 'bg-gray-100 text-gray-500 dark:bg-gray-800')}>
                      {n.role !== 'treasury' ? (n.model ? n.model.replace('grok-4.20-0309-', 'grok ') : 'default model') : 'payment gate'}
                    </span>
                    {n.memory && <span className="rounded-full bg-emerald-100 px-1.5 py-0.5 text-[9px] font-medium text-emerald-700 dark:bg-emerald-900/40 dark:text-emerald-300">🧠 memory</span>}
                    {n.wiki && n.role !== 'treasury' && <span className="rounded-full bg-indigo-100 px-1.5 py-0.5 text-[9px] font-medium text-indigo-700 dark:bg-indigo-900/40 dark:text-indigo-300">📚 wiki</span>}
                    {n.skills.length > 0 && <span className="rounded-full bg-gray-100 px-1.5 py-0.5 text-[9px] text-gray-500 dark:bg-gray-800">⚡ {n.skills.length}</span>}
                  </div>
                </div>
              </foreignObject>
            )
          })}
          {/* terminals */}
          {Object.entries(TERMINALS).map(([id, t]) => {
            const p = layout.pos[id]
            if (!p) return null
            const reached = baton?.terminal === id
            return (
              <foreignObject key={id} x={p.x - p.w / 2} y={p.y - p.h / 2} width={p.w} height={p.h}>
                <div
                  className={clsx(
                    'flex h-full w-full items-center justify-center gap-1.5 rounded-full border text-[11px] font-medium',
                    reached
                      ? id === 'done' ? 'border-emerald-400 bg-emerald-50 text-emerald-800 dark:bg-emerald-900/40 dark:text-emerald-200' : 'border-amber-400 bg-amber-50 text-amber-800 dark:bg-amber-900/40 dark:text-amber-200'
                      : 'border-dashed border-gray-300 bg-white text-gray-500 dark:border-gray-700 dark:bg-gray-900',
                  )}
                >
                  <span>{t.emoji}</span> {t.label}
                </div>
              </foreignObject>
            )
          })}
        </g>
      </svg>
      <div className="absolute bottom-2 right-2 flex items-center gap-0.5 rounded-lg border border-gray-200 bg-white/90 p-1 shadow-sm backdrop-blur dark:border-gray-700 dark:bg-gray-900/90">
        <button className="flex h-6 w-6 items-center justify-center rounded-md hover:bg-gray-100 dark:hover:bg-gray-800" onClick={() => zoom(0.85)}><Minus className="h-3 w-3" /></button>
        <span className="w-9 text-center text-[11px] tabular-nums text-gray-500">{Math.round(view.k * 100)}%</span>
        <button className="flex h-6 w-6 items-center justify-center rounded-md hover:bg-gray-100 dark:hover:bg-gray-800" onClick={() => zoom(1.15)}><Plus className="h-3 w-3" /></button>
        <button className="flex h-6 w-6 items-center justify-center rounded-md hover:bg-gray-100 dark:hover:bg-gray-800" onClick={() => { setTouched(false); fit() }} title="Fit"><Maximize2 className="h-3 w-3" /></button>
      </div>
      <div className="absolute bottom-2 left-2 rounded-md bg-white/80 px-2 py-1 text-[10px] text-gray-400 backdrop-blur dark:bg-gray-900/80">
        drag to pan · ⌘/ctrl + scroll to zoom · <span className="text-amber-600">dashed amber</span> = rework loop
      </div>
    </div>
  )
}

function EdgeLabel({ x, y, text, count, max, tone }: { x: number; y: number; text: string; count: number; max: number; tone: 'flow' | 'loop' | 'live' | 'sel' }) {
  const w = text.length * 6 + (count ? 26 : 10) + 8
  return (
    <g transform={`translate(${x - w / 2},${y - 9})`}>
      <rect width={w} height={18} rx={9}
        className={clsx(
          tone === 'loop' ? 'fill-amber-50 stroke-amber-300 dark:fill-amber-950 dark:stroke-amber-800'
            : tone === 'live' ? 'fill-blue-50 stroke-blue-300 dark:fill-blue-950 dark:stroke-blue-800'
            : tone === 'sel' ? 'fill-blue-100 stroke-blue-500 dark:fill-blue-900'
            : 'fill-white stroke-gray-200 dark:fill-gray-900 dark:stroke-gray-700',
        )}
      />
      <text x={8} y={12.5} className={clsx('text-[10px]', tone === 'loop' ? 'fill-amber-700 dark:fill-amber-400' : tone === 'live' ? 'fill-blue-700 dark:fill-blue-300' : 'fill-gray-500 dark:fill-gray-400')}>
        {text}{count ? ` ${count}/${max}` : ''}
      </text>
    </g>
  )
}
