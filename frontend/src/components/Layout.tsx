import { useQuery } from '@tanstack/react-query'
import clsx from 'clsx'
import { AlertTriangle, ChevronDown, Cpu, Moon, Sun } from 'lucide-react'
import { useEffect, useState, type ReactNode } from 'react'
import { Link, NavLink, useLocation } from 'react-router-dom'
import { ago, api } from '../api'

const NAV = [
  { to: '/', label: 'Inbox', emoji: '🧾', title: 'Inbox' },
  { to: '/runs', label: 'Logs', emoji: '📜', title: 'Logs' },
  { to: '/directives', label: 'Directives', emoji: '🧭', title: 'Directive graph' },
  { to: '/memory', label: 'Memory', emoji: '🧠', title: 'Agent memory' },
  { to: '/wiki', label: 'Wiki', emoji: '📚', title: 'Wiki' },
  { to: '/ledger', label: 'Ledger', emoji: '📒', title: 'Ledger' },
  { to: '/settings', label: 'Settings', emoji: '⚙️', title: 'Settings' },
]
const DOT: Record<string, string> = { approved: 'bg-emerald-400', rejected: 'bg-red-400', escalated: 'bg-amber-400', running: 'bg-sky-400', queued: 'bg-gray-400', error: 'bg-purple-400' }

function Sidebar() {
  const [openRecent, setOpenRecent] = useState(true)
  const runs = useQuery({ queryKey: ['runs'], queryFn: api.runs, refetchInterval: 2500 })
  return (
    <aside className="relative z-40 flex w-[240px] shrink-0 flex-col overflow-hidden border-r border-gray-200 bg-white dark:border-gray-800 dark:bg-gray-950">
      <Link to="/" className="flex items-center gap-2 border-b border-gray-200 px-3 py-3.5 dark:border-gray-800">
        <svg viewBox="0 0 32 32" className="h-5 w-5 rounded shadow-sm">
          <rect width="32" height="32" rx="7" fill="#0F172A" />
          <path d="M9 22l7-12 7 12" stroke="#5C7CFA" strokeWidth="3" fill="none" strokeLinecap="round" />
        </svg>
        <span className="text-base font-bold tracking-tight text-gray-900 dark:text-white">Acme AP</span>
        <span className="ml-auto rounded-full bg-gray-100 px-1.5 py-0.5 text-[9px] font-medium uppercase tracking-wide text-gray-500 dark:bg-gray-800">agents</span>
      </Link>
      <nav className="px-2 pt-3">
        {NAV.map((n) => (
          <NavLink
            key={n.to}
            to={n.to}
            end={n.to === '/'}
            className={({ isActive }) =>
              clsx(
                'mb-0.5 flex items-center gap-2 rounded-md px-2 py-1.5 text-sm transition-colors',
                isActive ? 'bg-blue-50 font-medium text-blue-700 dark:bg-blue-900/30 dark:text-blue-200' : 'text-gray-600 hover:bg-gray-100 dark:text-gray-400 dark:hover:bg-gray-800',
              )
            }
          >
            <span className="text-base leading-none">{n.emoji}</span>
            {n.label}
          </NavLink>
        ))}
      </nav>
      <div className="mt-4 min-h-0 flex-1 overflow-y-auto px-2 pb-3">
        <button
          onClick={() => setOpenRecent((v) => !v)}
          className="flex w-full items-center gap-1 rounded px-1.5 py-1 text-[11px] font-semibold uppercase tracking-wider text-gray-400 hover:text-gray-600 dark:text-gray-500"
        >
          <ChevronDown className={clsx('h-3 w-3 transition-transform', !openRecent && '-rotate-90')} />
          Recent runs
          <span className="font-normal normal-case">{runs.data?.length ?? ''}</span>
        </button>
        {openRecent && (
          <div className="mt-1 space-y-0.5">
            {(runs.data ?? []).slice(0, 14).map((r) => (
              <NavLink
                key={r.run_id}
                to={`/runs/${r.run_id}`}
                className={({ isActive }) =>
                  clsx('group flex items-center gap-2 rounded-md px-2 py-1.5 text-xs', isActive ? 'bg-gray-100 dark:bg-gray-800' : 'hover:bg-gray-50 dark:hover:bg-gray-900')
                }
              >
                <span className="relative flex h-1.5 w-1.5">
                  {r.status === 'running' && <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-sky-400 opacity-75" />}
                  <span className={clsx('relative inline-flex h-1.5 w-1.5 rounded-full', DOT[r.status === 'running' || r.status === 'queued' ? r.status : r.decision ?? 'queued'])} />
                </span>
                <span className="min-w-0 flex-1 leading-tight" title={r.source_file}>
                  <span className="block truncate text-gray-700 dark:text-gray-200">{r.vendor ?? (r.status === 'running' || r.status === 'queued' ? 'Reading…' : r.status === 'error' ? 'Run interrupted' : 'No vendor on invoice')}</span>
                  <span className="block truncate text-[10px] text-gray-400">{r.invoice_number ?? r.source_file} · {ago(r.started_at)}</span>
                </span>
              </NavLink>
            ))}
            {!runs.data?.length && <div className="mx-1 rounded-md border border-dashed border-gray-200 px-2 py-2 text-[11px] text-gray-400 dark:border-gray-800">No runs yet</div>}
          </div>
        )}
      </div>
    </aside>
  )
}

function Header() {
  const loc = useLocation()
  const health = useQuery({ queryKey: ['health'], queryFn: api.health, refetchInterval: 15000 })
  const [dark, setDark] = useState(() => document.documentElement.classList.contains('dark'))
  useEffect(() => {
    document.documentElement.classList.toggle('dark', dark)
    localStorage.setItem('acme-theme', dark ? 'dark' : 'light')
  }, [dark])
  const title = loc.pathname.startsWith('/runs/') ? 'Run' : loc.pathname.startsWith('/wiki') ? 'Wiki' : NAV.find((n) => n.to === loc.pathname)?.title ?? ''
  return (
    <header className="sticky top-0 z-30 border-b border-gray-200 bg-white/95 px-4 py-1.5 backdrop-blur dark:border-gray-800 dark:bg-gray-900/95">
      <div className="flex h-9 items-center gap-2">
        <h1 className="text-sm font-semibold text-gray-900 dark:text-white">{title}</h1>
        <div className="ml-auto flex items-center gap-2">
          {health.data && (health.data.llm_available ? (
            <Link to="/settings" className="inline-flex items-center gap-1.5 rounded-full bg-blue-50 px-2.5 py-1 text-xs font-medium text-blue-700 hover:bg-blue-100 dark:bg-blue-900/30 dark:text-blue-300" title="Reasoning engine for every agent (change in Settings)">
              <Cpu className="h-3.5 w-3.5" /> {health.data.provider === 'anthropic' ? 'Claude' : 'Grok'} · <span className="font-mono text-[10px]">{health.data.llm}</span>
            </Link>
          ) : (
            <Link to="/settings" className="inline-flex items-center gap-1.5 rounded-full bg-amber-50 px-2.5 py-1 text-xs font-medium text-amber-700 hover:bg-amber-100 dark:bg-amber-900/30 dark:text-amber-300">
              <AlertTriangle className="h-3.5 w-3.5" /> No API key: agents can't reason. Add one in Settings
            </Link>
          ))}
          <button className="rounded-lg p-2 text-gray-400 transition-colors hover:bg-gray-100 hover:text-gray-600 dark:hover:bg-gray-800" onClick={() => setDark((d) => !d)} title="Toggle theme">
            {dark ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
          </button>
        </div>
      </div>
    </header>
  )
}

export function Layout({ children }: { children: ReactNode }) {
  return (
    <>
      <div className="flex h-screen flex-col bg-gray-50 dark:bg-gray-950">
        <div className="flex min-h-0 flex-1 overflow-hidden">
          <Sidebar />
          <div className="flex min-w-0 flex-1 flex-col overflow-hidden">
            <Header />
            <main className="flex min-h-0 flex-1 flex-col overflow-y-auto">{children}</main>
          </div>
        </div>
      </div>
    </>
  )
}
