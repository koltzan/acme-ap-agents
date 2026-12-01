import clsx from 'clsx'
import type { ReactNode } from 'react'

// Shared class strings (inline Tailwind, no component library).
export const btn = {
  primary:
    'inline-flex items-center gap-1.5 rounded-md bg-blue-600 px-3 py-1.5 text-xs font-semibold text-white transition-colors hover:bg-blue-700 disabled:cursor-not-allowed disabled:opacity-50',
  primaryMd:
    'inline-flex items-center gap-2 rounded-lg bg-blue-600 px-4 py-2 text-sm font-semibold text-white shadow-sm transition-colors hover:bg-blue-700 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-400 focus-visible:ring-offset-2 disabled:cursor-not-allowed disabled:opacity-60 dark:focus-visible:ring-offset-gray-900',
  secondary:
    'inline-flex items-center gap-1.5 rounded-md border border-gray-200 bg-white px-3 py-1.5 text-xs font-medium text-gray-700 hover:bg-gray-50 disabled:cursor-not-allowed disabled:opacity-60 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-200 dark:hover:bg-gray-800',
  tiny: 'inline-flex items-center gap-1 rounded-md border border-gray-200 bg-white px-2 py-1 text-[11px] font-medium text-gray-700 hover:bg-gray-50 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-200 dark:hover:bg-gray-700',
  danger: 'inline-flex items-center gap-1.5 rounded-md bg-red-600 px-3 py-1.5 text-xs font-medium text-white shadow-sm hover:bg-red-700 disabled:opacity-60',
  ghost: 'rounded-lg p-2 text-gray-400 transition-colors hover:bg-gray-100 hover:text-gray-600 dark:hover:bg-gray-800 dark:hover:text-gray-300',
}
export const input =
  'w-full rounded-lg border border-gray-200 bg-white px-3 py-2 text-xs text-gray-900 focus:outline-none focus:ring-2 focus:ring-blue-500 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-100'
export const card = 'rounded-xl border border-gray-200 bg-white dark:border-gray-800 dark:bg-gray-900'
export const label = 'block text-[11px] font-semibold uppercase tracking-wider text-gray-400 mb-1'

const BADGE: Record<string, string> = {
  default: 'bg-gray-100 text-gray-700 dark:bg-gray-800 dark:text-gray-300',
  blue: 'bg-blue-50 text-blue-700 dark:bg-blue-900/30 dark:text-blue-300',
  amber: 'bg-amber-50 text-amber-700 dark:bg-amber-900/30 dark:text-amber-300',
  green: 'bg-emerald-50 text-emerald-700 dark:bg-emerald-900/30 dark:text-emerald-300',
  red: 'bg-red-50 text-red-700 dark:bg-red-900/30 dark:text-red-300',
  purple: 'bg-purple-50 text-purple-700 dark:bg-purple-900/30 dark:text-purple-300',
  sky: 'bg-sky-50 text-sky-700 dark:bg-sky-900/30 dark:text-sky-300',
  teal: 'bg-teal-50 text-teal-700 dark:bg-teal-900/30 dark:text-teal-300',
}
export function Badge({ tone = 'default', children, className }: { tone?: keyof typeof BADGE | string; children: ReactNode; className?: string }) {
  return <span className={clsx('inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-xs font-medium', BADGE[tone] ?? BADGE.default, className)}>{children}</span>
}

const DECISION: Record<string, { tone: string; dot: string; text: string; ring: string }> = {
  approved: { tone: 'bg-emerald-50 text-emerald-800 ring-emerald-200 dark:bg-emerald-900/40 dark:text-emerald-200 dark:ring-emerald-800/60', dot: 'bg-emerald-500', text: 'Approved', ring: '' },
  rejected: { tone: 'bg-red-50 text-red-800 ring-red-200 dark:bg-red-900/40 dark:text-red-200 dark:ring-red-800/60', dot: 'bg-red-500', text: 'Rejected', ring: '' },
  escalated: { tone: 'bg-amber-50 text-amber-800 ring-amber-200 dark:bg-amber-900/40 dark:text-amber-200 dark:ring-amber-800/60', dot: 'bg-amber-500', text: 'Held for human', ring: '' },
  running: { tone: 'bg-sky-50 text-sky-800 ring-sky-200 dark:bg-sky-900/40 dark:text-sky-200 dark:ring-sky-800/60', dot: 'bg-sky-500 animate-pulse', text: 'Running', ring: '' },
  queued: { tone: 'bg-gray-100 text-gray-700 ring-gray-200 dark:bg-gray-800 dark:text-gray-300 dark:ring-gray-700', dot: 'bg-gray-400', text: 'Queued', ring: '' },
  error: { tone: 'bg-purple-50 text-purple-800 ring-purple-200 dark:bg-purple-900/40 dark:text-purple-200 dark:ring-purple-800/60', dot: 'bg-purple-500', text: 'Error', ring: '' },
}
export function DecisionPill({ decision, status, size = 'sm' }: { decision?: string | null; status?: string; size?: 'sm' | 'xs' }) {
  const key = status === 'running' || status === 'queued' ? status : decision || status || 'queued'
  const d = DECISION[key] ?? DECISION.queued
  return (
    <span className={clsx('inline-flex items-center gap-1 rounded-full font-medium ring-1 ring-inset', d.tone, size === 'xs' ? 'px-1.5 py-0.5 text-[10px]' : 'px-2 py-0.5 text-[11px]')}>
      <span className={clsx('h-1.5 w-1.5 rounded-full', d.dot)} />
      {d.text}
    </span>
  )
}

export const ROLE_STYLE: Record<string, { bg: string; text: string; ring: string; emoji: string; chip: string }> = {
  intake: { bg: 'bg-sky-500', text: 'text-sky-700 dark:text-sky-300', ring: 'ring-sky-400', emoji: '📄', chip: 'sky' },
  validator: { bg: 'bg-teal-500', text: 'text-teal-700 dark:text-teal-300', ring: 'ring-teal-400', emoji: '🔍', chip: 'teal' },
  approver: { bg: 'bg-blue-500', text: 'text-blue-700 dark:text-blue-300', ring: 'ring-blue-400', emoji: '⚖️', chip: 'blue' },
  auditor: { bg: 'bg-purple-500', text: 'text-purple-700 dark:text-purple-300', ring: 'ring-purple-400', emoji: '🕵️', chip: 'purple' },
  treasury: { bg: 'bg-emerald-500', text: 'text-emerald-700 dark:text-emerald-300', ring: 'ring-emerald-400', emoji: '💸', chip: 'green' },
}

export function AgentAvatar({ role, title, size = 'md', active }: { role: string; title: string; size?: 'sm' | 'md' | 'lg'; active?: boolean }) {
  const s = ROLE_STYLE[role] ?? ROLE_STYLE.intake
  const dims = size === 'sm' ? 'h-6 w-6 text-[11px]' : size === 'lg' ? 'h-10 w-10 text-base' : 'h-8 w-8 text-sm'
  return (
    <span
      title={title}
      className={clsx('inline-flex shrink-0 items-center justify-center rounded-full ring-2', dims, s.bg, active ? `${s.ring} animate-pulse` : 'ring-white dark:ring-gray-900')}
    >
      <span className="leading-none">{s.emoji}</span>
    </span>
  )
}

export function Empty({ icon, title, sub, children }: { icon?: ReactNode; title: string; sub?: string; children?: ReactNode }) {
  return (
    <div className="rounded-lg border border-dashed border-gray-300 bg-gray-50 p-8 text-center text-sm text-gray-500 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-400">
      {icon && <div className="mx-auto mb-2 flex justify-center text-gray-300 dark:text-gray-600">{icon}</div>}
      <div className="text-sm text-gray-500">{title}</div>
      {sub && <div className="mt-1 text-xs text-gray-400">{sub}</div>}
      {children && <div className="mt-3">{children}</div>}
    </div>
  )
}

export function SectionTitle({ children, right }: { children: ReactNode; right?: ReactNode }) {
  return (
    <div className="mb-3 flex items-center gap-2">
      <h3 className="text-sm font-semibold text-gray-900 dark:text-gray-100">{children}</h3>
      <div className="h-px flex-1 bg-gray-200 dark:bg-gray-800" />
      {right}
    </div>
  )
}

export function Stat({ label: l, value, sub, tone }: { label: string; value: ReactNode; sub?: ReactNode; tone?: 'green' | 'amber' | 'red' }) {
  const color = tone === 'green' ? 'text-emerald-700 dark:text-emerald-400' : tone === 'amber' ? 'text-amber-700 dark:text-amber-400' : tone === 'red' ? 'text-red-700 dark:text-red-400' : 'text-gray-900 dark:text-white'
  return (
    <div className={clsx(card, 'px-4 py-3')}>
      <div className="text-[10px] font-bold uppercase tracking-wide text-gray-500">{l}</div>
      <div className={clsx('mt-1 text-[21px] font-bold tabular-nums tracking-tight', color)}>{value}</div>
      {sub && <div className="mt-0.5 text-[11px] text-gray-400">{sub}</div>}
    </div>
  )
}

export function Skeleton({ className }: { className?: string }) {
  return <div className={clsx('animate-pulse rounded bg-gray-100 dark:bg-gray-800', className)} />
}
