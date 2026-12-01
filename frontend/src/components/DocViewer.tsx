import clsx from 'clsx'
import { useMemo, useState, type ReactNode } from 'react'

type Mode = 'document' | 'raw'

/** Renders an invoice the way a person would want to read it: the real PDF, pretty JSON/XML, CSV as a table, text with line numbers. */
export function DocViewer({ name, ext, text }: { name: string; ext: string; text?: string }) {
  const [mode, setMode] = useState<Mode>('document')
  const isPdf = ext === 'pdf'
  const label = isPdf ? 'PDF' : ext === 'json' ? 'Formatted' : ext === 'csv' ? 'Table' : ext === 'xml' ? 'Tree' : 'Document'
  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="flex items-center gap-1 border-b border-gray-100 px-3 py-1.5 dark:border-gray-800">
        {(['document', 'raw'] as Mode[]).map((m) => (
          <button key={m} onClick={() => setMode(m)}
            className={clsx('rounded-md px-2 py-1 text-[11px] font-medium', mode === m ? 'bg-blue-600 text-white' : 'text-gray-500 hover:bg-gray-100 dark:hover:bg-gray-800')}>
            {m === 'document' ? label : isPdf ? 'Text layer' : 'Raw'}
          </button>
        ))}
        <a href={`/api/invoices/${encodeURIComponent(name)}/raw`} target="_blank" rel="noreferrer" className="ml-auto text-[11px] text-blue-600 hover:underline">Open original ↗</a>
      </div>
      <div className="min-h-0 flex-1 overflow-auto">
        {mode === 'document' && isPdf ? (
          <iframe title={name} src={`/api/invoices/${encodeURIComponent(name)}/raw#toolbar=0&navpanes=0&view=FitH`} className="h-full min-h-[480px] w-full bg-white" />
        ) : text == null ? (
          <div className="p-4 text-xs text-gray-400">Loading…</div>
        ) : mode === 'raw' || ext === 'txt' || ext === 'eml' || isPdf ? (
          <LineNumbered text={text} emailish={ext === 'txt' || ext === 'eml'} />
        ) : ext === 'json' ? (
          <JsonView text={text} />
        ) : ext === 'csv' ? (
          <CsvView text={text} />
        ) : ext === 'xml' ? (
          <XmlView text={text} />
        ) : (
          <LineNumbered text={text} />
        )}
      </div>
    </div>
  )
}

function LineNumbered({ text, emailish }: { text: string; emailish?: boolean }) {
  const lines = text.replace(/\s+$/, '').split('\n')
  return (
    <table className="w-full border-collapse font-mono text-[11.5px] leading-[1.6]">
      <tbody>
        {lines.map((l, i) => {
          const header = emailish && /^(From|To|Subject|Date|Cc):/i.test(l)
          const label = /^\s*[A-Za-z][A-Za-z #.]{1,24}:/.exec(l)
          return (
            <tr key={i} className="align-top hover:bg-blue-50/40 dark:hover:bg-blue-900/10">
              <td className="w-9 select-none border-r border-gray-100 pr-2 text-right text-[10px] text-gray-300 dark:border-gray-800 dark:text-gray-600">{i + 1}</td>
              <td className={clsx('whitespace-pre-wrap break-words pl-3 pr-3 text-gray-700 dark:text-gray-300', header && 'bg-sky-50/60 text-sky-800 dark:bg-sky-900/20 dark:text-sky-300')}>
                {label && !header ? <><span className="font-semibold text-gray-900 dark:text-gray-100">{label[0]}</span>{l.slice(label[0].length)}</> : l || ' '}
              </td>
            </tr>
          )
        })}
      </tbody>
    </table>
  )
}

function JsonView({ text }: { text: string }) {
  const parsed = useMemo(() => { try { return JSON.parse(text) } catch { return undefined } }, [text])
  if (parsed === undefined) return <LineNumbered text={text} />
  return <pre className="px-4 py-3 font-mono text-[11.5px] leading-[1.65]">{renderJson(parsed, 0)}</pre>
}

function renderJson(v: unknown, depth: number): ReactNode {
  const pad = '  '.repeat(depth + 1), close = '  '.repeat(depth)
  if (v === null) return <span className="text-purple-600 dark:text-purple-400">null</span>
  if (typeof v === 'number') return <span className="text-amber-700 dark:text-amber-300">{v}</span>
  if (typeof v === 'boolean') return <span className="text-purple-600 dark:text-purple-400">{String(v)}</span>
  if (typeof v === 'string') return <span className="text-emerald-700 dark:text-emerald-400">"{v}"</span>
  if (Array.isArray(v)) {
    if (!v.length) return '[]'
    return <>[{'\n'}{v.map((x, i) => <span key={i}>{pad}{renderJson(x, depth + 1)}{i < v.length - 1 ? ',' : ''}{'\n'}</span>)}{close}]</>
  }
  const entries = Object.entries(v as Record<string, unknown>)
  if (!entries.length) return '{}'
  return <>{'{'}{'\n'}{entries.map(([k, x], i) => (
    <span key={k}>{pad}<span className="text-blue-700 dark:text-blue-300">"{k}"</span>: {renderJson(x, depth + 1)}{i < entries.length - 1 ? ',' : ''}{'\n'}</span>
  ))}{close}{'}'}</>
}

function CsvView({ text }: { text: string }) {
  const rows = useMemo(() => text.trim().split(/\r?\n/).map(parseCsvLine), [text])
  const [head, ...body] = rows
  return (
    <div className="p-3">
      <table className="min-w-full border-collapse text-[11.5px]">
        <thead><tr>{head.map((h, i) => <th key={i} className="border border-gray-200 bg-gray-50 px-2 py-1 text-left font-semibold dark:border-gray-700 dark:bg-gray-800">{h}</th>)}</tr></thead>
        <tbody>
          {body.map((r, i) => (
            <tr key={i} className="even:bg-gray-50/60 dark:even:bg-gray-900/40">
              {head.map((_, j) => <td key={j} className={clsx('border border-gray-200 px-2 py-1 dark:border-gray-700', /^-?[\d,.]+$/.test(r[j] ?? '') && 'text-right tabular-nums', !r[j] && 'text-gray-300')}>{r[j] || '·'}</td>)}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function parseCsvLine(line: string): string[] {
  const out: string[] = []
  let cur = '', q = false
  for (const ch of line) {
    if (ch === '"') q = !q
    else if (ch === ',' && !q) { out.push(cur.trim()); cur = '' }
    else cur += ch
  }
  out.push(cur.trim())
  return out
}

function XmlView({ text }: { text: string }) {
  const doc = useMemo(() => new DOMParser().parseFromString(text, 'application/xml'), [text])
  if (doc.querySelector('parsererror')) return <LineNumbered text={text} />
  return <pre className="px-4 py-3 font-mono text-[11.5px] leading-[1.65]">{renderXml(doc.documentElement, 0)}</pre>
}

function renderXml(el: Element, depth: number): ReactNode {
  const pad = '  '.repeat(depth)
  const kids = Array.from(el.children)
  const tag = (t: string, closing = false) => <span className="text-blue-700 dark:text-blue-300">&lt;{closing ? '/' : ''}{t}&gt;</span>
  if (!kids.length) {
    return <span>{pad}{tag(el.tagName)}<span className="text-emerald-700 dark:text-emerald-400">{el.textContent}</span>{tag(el.tagName, true)}{'\n'}</span>
  }
  return <span>{pad}{tag(el.tagName)}{'\n'}{kids.map((k, i) => <span key={i}>{renderXml(k, depth + 1)}</span>)}{pad}{tag(el.tagName, true)}{'\n'}</span>
}
