import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import clsx from 'clsx'
import { BookOpen, History, Lock, Pencil, Plus, Search, X } from 'lucide-react'
import { Fragment, useEffect, useState, type ReactNode } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { toast } from 'sonner'
import { ago, api } from '../api'
import { btn, card, Empty, input, label, ROLE_STYLE } from '../components/ui'

const SECTION_ICON: Record<string, string> = { index: '🏠', playbooks: '📘', concepts: '💡', vendors: '🏢', precedents: '⚖️' }

export default function WikiPage() {
  const params = useParams()
  const slug = params['*'] || 'index'
  const nav = useNavigate()
  const qc = useQueryClient()
  const wiki = useQuery({ queryKey: ['wiki'], queryFn: api.wiki, refetchInterval: 5000 })
  const page = useQuery({ queryKey: ['wiki-page', slug], queryFn: () => api.wikiPage(slug), retry: false, refetchInterval: 5000 })
  const revs = useQuery({ queryKey: ['wiki-revs', slug], queryFn: () => api.wikiRevisions(slug), enabled: page.isSuccess })
  const [q, setQ] = useState('')
  const hits = useQuery({ queryKey: ['wiki-search', q], queryFn: () => api.wikiSearch(q), enabled: q.length > 2 })
  const [showRevs, setShowRevs] = useState(false)
  const [oldRev, setOldRev] = useState<{ revision: number; body: string; author: string } | null>(null)
  const [edit, setEdit] = useState<{ section: string; title: string; body: string; slug?: string; note: string } | null>(null)
  useEffect(() => { setOldRev(null); setEdit(null) }, [slug])

  const save = useMutation({
    mutationFn: () => api.wikiSave({ ...edit!, slug: edit!.slug }),
    onSuccess: (p) => { toast.success('Saved'); setEdit(null); qc.invalidateQueries({ queryKey: ['wiki'] }); qc.invalidateQueries({ queryKey: ['wiki-page'] }); nav(`/wiki/${p.slug}`) },
    onError: (e) => toast.error('Could not save', { description: String(e) }),
  })

  const sections = wiki.data?.sections ?? {}
  const writable = new Set(wiki.data?.agent_writable ?? [])
  const p = page.data

  return (
    <div className="mx-auto flex h-full w-full max-w-[1300px] min-h-0 gap-5 px-6 pb-4 pt-5">
      <aside className="flex w-[250px] shrink-0 flex-col">
        <h2 className="text-xl font-bold text-gray-900 dark:text-white">Wiki</h2>
        <p className="mb-3 text-xs text-gray-500">Shared knowledge the agents read every turn and append to as they work.</p>
        <div className="relative mb-3">
          <Search className="absolute left-2 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-gray-400" />
          <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search the wiki" className="w-full rounded-md border border-gray-200 bg-white py-1 pl-7 pr-2 text-xs focus:border-blue-400 focus:outline-none focus:ring-1 focus:ring-blue-400 dark:border-gray-700 dark:bg-gray-900" />
        </div>
        <div className="min-h-0 flex-1 space-y-3 overflow-y-auto pr-1">
          {q.length > 2 ? (
            <div className="space-y-1">
              {hits.data?.map((h) => (
                <Link key={h.slug} to={`/wiki/${h.slug}`} onClick={() => setQ('')} className="block rounded-md px-2 py-1.5 hover:bg-gray-100 dark:hover:bg-gray-800">
                  <div className="text-xs font-medium">{h.title}</div>
                  <div className="line-clamp-2 text-[11px] text-gray-400">{h.snippet}</div>
                </Link>
              ))}
              {hits.data?.length === 0 && <div className="px-2 text-xs text-gray-400">No matches</div>}
            </div>
          ) : (
            Object.entries(sections).map(([sec, desc]) => {
              const pages = (wiki.data?.pages ?? []).filter((x) => x.section === sec)
              return (
                <div key={sec}>
                  <div className="flex items-center gap-1 px-1.5 py-1 text-[11px] font-semibold uppercase tracking-wider text-gray-400" title={desc}>
                    {SECTION_ICON[sec]} {sec}
                    <span className="font-normal normal-case">{pages.length}</span>
                    {writable.has(sec) ? <span className="ml-auto rounded-full bg-indigo-100 px-1.5 text-[9px] normal-case text-indigo-700 dark:bg-indigo-900/40 dark:text-indigo-300">agents append</span>
                      : <span className="ml-auto" title="Human-curated: agents read only"><Lock className="h-3 w-3" /></span>}
                  </div>
                  <div className="space-y-0.5">
                    {pages.map((x) => (
                      <Link key={x.slug} to={`/wiki/${x.slug}`}
                        className={clsx('flex items-center gap-2 rounded-md px-2 py-1 text-xs', x.slug === slug ? 'bg-blue-50 font-medium text-blue-700 dark:bg-blue-900/30 dark:text-blue-200' : 'text-gray-600 hover:bg-gray-100 dark:text-gray-400 dark:hover:bg-gray-800')}>
                        <span className="truncate">{x.title}</span>
                        <span className="ml-auto shrink-0 text-[10px] text-gray-400">r{x.revision}</span>
                      </Link>
                    ))}
                    {!pages.length && <div className="mx-1 rounded-md border border-dashed border-gray-200 px-2 py-1.5 text-[11px] text-gray-400 dark:border-gray-800">Agents fill this as invoices run</div>}
                  </div>
                </div>
              )
            })
          )}
        </div>
        <button className={clsx(btn.tiny, 'mt-3 self-start')} onClick={() => setEdit({ section: 'playbooks', title: '', body: '', note: '' })}><Plus className="h-3 w-3" /> New page</button>
      </aside>

      <div className="flex min-w-0 flex-1 gap-4">
        <div className={clsx(card, 'min-w-0 flex-1 overflow-y-auto px-7 py-6')}>
          {edit ? (
            <div className="space-y-3">
              <div className="flex items-center gap-2"><Pencil className="h-4 w-4" /><span className="text-sm font-semibold">{edit.slug ? 'Edit page' : 'New page'}</span>
                <button className={clsx(btn.tiny, 'ml-auto')} onClick={() => setEdit(null)}><X className="h-3 w-3" /> Cancel</button></div>
              <div className="grid grid-cols-[160px_1fr] gap-2">
                <label><span className={label}>Section</span>
                  <select className={input} value={edit.section} disabled={!!edit.slug} onChange={(e) => setEdit({ ...edit, section: e.target.value })}>
                    {Object.keys(sections).filter((s) => s !== 'index' || edit.slug === 'index').map((s) => <option key={s}>{s}</option>)}
                  </select></label>
                <label><span className={label}>Title</span><input className={input} value={edit.title} onChange={(e) => setEdit({ ...edit, title: e.target.value })} /></label>
              </div>
              <label className="block"><span className={label}>Markdown · link pages with [[section/slug]]</span>
                <textarea className={clsx(input, 'min-h-[380px] font-mono leading-relaxed')} value={edit.body} onChange={(e) => setEdit({ ...edit, body: e.target.value })} /></label>
              <div className="flex gap-2">
                <input className={input} placeholder="What changed?" value={edit.note} onChange={(e) => setEdit({ ...edit, note: e.target.value })} />
                <button className={btn.primary} disabled={!edit.title || !edit.body || save.isPending} onClick={() => save.mutate()}>Save</button>
              </div>
            </div>
          ) : page.isError ? (
            <Empty icon={<BookOpen className="h-10 w-10" />} title="This page doesn't exist yet" sub={slug} />
          ) : p ? (
            <>
              <div className="mb-1 flex items-center gap-2 text-[11px] text-gray-400">
                <span>{SECTION_ICON[p.section]} {p.section}</span><span className="font-mono">{p.slug}</span>
                <span className="ml-auto">rev {p.revision} · {p.updated_by} · {ago(p.updated_at)}</span>
              </div>
              <div className="mb-4 flex items-center gap-2">
                <h1 className="font-serif text-[26px] font-semibold tracking-[-0.3px]">{p.title}</h1>
                <div className="ml-auto flex gap-1.5">
                  <button className={clsx(btn.tiny, showRevs && 'border-blue-400 text-blue-700')} onClick={() => setShowRevs((v) => !v)}><History className="h-3 w-3" /> History</button>
                  <button className={btn.tiny} onClick={() => setEdit({ section: p.section, title: p.title, body: p.body, slug: p.slug, note: '' })}><Pencil className="h-3 w-3" /> Edit</button>
                </div>
              </div>
              {oldRev && (
                <div className="mb-3 flex items-center justify-between rounded-lg border border-amber-300 bg-amber-50 px-3 py-2 text-xs text-amber-700 dark:border-amber-600/50 dark:bg-amber-950/30 dark:text-amber-300">
                  Viewing revision {oldRev.revision} by {oldRev.author}
                  <button className={btn.tiny} onClick={() => setOldRev(null)}>Back to latest</button>
                </div>
              )}
              <Markdown text={oldRev?.body ?? p.body} />
            </>
          ) : (
            <div className="text-sm text-gray-400">Loading…</div>
          )}
        </div>
        {showRevs && p && !edit && (
          <aside className="w-[240px] shrink-0 space-y-1.5 overflow-y-auto">
            <div className={label}>Revisions</div>
            {revs.data?.map((r) => (
              <button key={r.id} onClick={async () => { const x = await api.wikiRevision(slug, r.revision); setOldRev({ revision: r.revision, body: x.body, author: r.author }) }}
                className={clsx('block w-full rounded-lg border px-2.5 py-2 text-left', (oldRev?.revision ?? p.revision) === r.revision ? 'border-blue-400 bg-blue-50 dark:bg-blue-950/40' : 'border-gray-200 hover:bg-gray-50 dark:border-gray-800 dark:hover:bg-gray-800')}>
                <div className="flex items-center gap-1.5 text-xs font-semibold">
                  {ROLE_STYLE[r.author] ? ROLE_STYLE[r.author].emoji : r.author === 'human' ? '🧑' : '🤖'} r{r.revision} · {r.author}
                  <span className="ml-auto text-[10px] font-normal text-gray-400">{ago(r.created_at)}</span>
                </div>
                <div className="truncate text-[11px] text-gray-500">{r.note}</div>
                {r.run_id && <Link to={`/runs/${r.run_id}`} onClick={(e) => e.stopPropagation()} className="text-[10px] text-blue-600 hover:underline">run {r.run_id}</Link>}
              </button>
            ))}
          </aside>
        )}
      </div>
    </div>
  )
}

/** Minimal markdown: headings, lists, bold/italic/code, and [[wiki links]]. */
function Markdown({ text }: { text: string }) {
  const blocks: ReactNode[] = []
  let list: string[] = []
  const flush = () => {
    if (list.length) blocks.push(<ul key={`ul${blocks.length}`} className="mb-3 list-disc space-y-1 pl-5">{list.map((li, i) => <li key={i}>{inline(li)}</li>)}</ul>)
    list = []
  }
  text.split('\n').forEach((line, i) => {
    const l = line.trimEnd()
    if (/^\s*[-*] /.test(l)) { list.push(l.replace(/^\s*[-*] /, '')); return }
    flush()
    if (!l.trim()) return
    const h = l.match(/^(#{1,3}) (.*)$/)
    if (h) {
      const cls = h[1].length === 1 ? 'text-lg font-semibold mt-4 mb-2' : h[1].length === 2 ? 'text-base font-semibold mt-4 mb-1.5' : 'mt-4 mb-1 text-[13px] font-semibold text-gray-500 border-t border-gray-100 pt-3 dark:border-gray-800'
      blocks.push(<div key={i} className={cls}>{inline(h[2])}</div>)
      return
    }
    blocks.push(<p key={i} className="mb-2">{inline(l)}</p>)
  })
  flush()
  return <div className="text-sm leading-relaxed text-gray-800 dark:text-gray-200">{blocks}</div>
}

function inline(s: string): ReactNode {
  const parts = s.split(/(\[\[[^\]]+\]\]|\*\*[^*]+\*\*|`[^`]+`|_[^_]+_)/g)
  return parts.map((p, i) => {
    if (p.startsWith('[[')) { const slug = p.slice(2, -2); return <Link key={i} to={`/wiki/${slug}`} className="text-blue-600 hover:underline">{slug.split('/').pop()}</Link> }
    if (p.startsWith('**')) return <b key={i}>{p.slice(2, -2)}</b>
    if (p.startsWith('`')) return <code key={i} className="rounded bg-gray-100 px-1 font-mono text-[12px] dark:bg-gray-800">{p.slice(1, -1)}</code>
    if (p.startsWith('_') && p.endsWith('_') && p.length > 2) return <i key={i} className="text-gray-500">{p.slice(1, -1)}</i>
    return <Fragment key={i}>{p}</Fragment>
  })
}
