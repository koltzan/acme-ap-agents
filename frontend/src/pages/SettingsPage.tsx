import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import clsx from 'clsx'
import { CheckCircle2, Eye, EyeOff, KeyRound, Lock, ShieldCheck, Trash2 } from 'lucide-react'
import { useEffect, useState } from 'react'
import { toast } from 'sonner'
import { api, ApiError, type Provider, type Settings } from '../api'
import { btn, card, input, label } from '../components/ui'

const PROVIDERS: Record<Provider, { name: string; prefix: string; console: string; note: string }> = {
  xai: { name: 'xAI (Grok)', prefix: 'xai-…', console: 'console.x.ai', note: 'Used by grok-* models.' },
  anthropic: {
    name: 'Anthropic (Claude)', prefix: 'sk-ant-api…', console: 'console.anthropic.com',
    note: 'Used by claude-* models. Needs an API key: Claude Code and claude.ai login tokens can’t be used by apps.',
  },
}
const MODEL_NOTES: Record<string, string> = {
  'grok-4.20-0309-reasoning': 'Reasoning model. About 1 minute per invoice end to end.',
  'grok-4.7': 'Deepest Grok reasoning. About 2–3 minutes per invoice.',
  'grok-4.20-0309-non-reasoning': 'Fastest Grok (~20 s per invoice), no reasoning step.',
  'claude-opus-5-5': 'Anthropic’s most capable default model, with adaptive thinking. Best judgment on hard calls.',
  'claude-sonnet-5-5': 'Faster and cheaper than Opus; strong on everyday agent work.',
  'claude-haiku-5-5': 'Fastest and cheapest Claude; fine for extraction, lighter on judgment.',
}
const providerOf = (m: string): Provider => (m.startsWith('claude') ? 'anthropic' : 'xai')

export default function SettingsPage() {
  const qc = useQueryClient()
  const settings = useQuery({ queryKey: ['settings'], queryFn: api.settings })
  const health = useQuery({ queryKey: ['health'], queryFn: api.health })
  const [model, setModel] = useState('')
  useEffect(() => { if (settings.data) setModel(settings.data.model) }, [settings.data])
  const refresh = () => ['settings', 'health', 'directives'].forEach((k) => qc.invalidateQueries({ queryKey: [k] }))
  const saveModel = useMutation({
    mutationFn: () => api.saveSettings({ model }),
    onSuccess: () => { refresh(); toast.success(`Default model: ${model}`) },
    onError: (e: ApiError) => toast.error('Could not change the model', { description: e.message }),
  })

  const s = settings.data
  const p = health.data?.policy
  const keyFor = (prov: Provider) => (prov === 'xai' ? s?.xai_key_set : s?.anthropic_key_set)

  return (
    <div className="mx-auto w-full max-w-3xl space-y-5 px-6 py-6">
      <div>
        <h2 className="text-xl font-bold text-gray-900 dark:text-white">Settings</h2>
        <p className="text-xs text-gray-500">Connect a reasoning engine and choose the default model. Every agent except Treasury reasons with it.</p>
      </div>

      {s && (['xai', 'anthropic'] as Provider[]).map((prov) => <KeyCard key={prov} provider={prov} s={s} onChange={refresh} />)}

      <section className={clsx(card, 'p-5')}>
        <h3 className="mb-1 text-sm font-semibold">Default model</h3>
        <p className="mb-3 text-[11px] text-gray-500">The model picks the provider. Agents can override it individually on the Directives page, so you can mix Grok and Claude.</p>
        {(['xai', 'anthropic'] as Provider[]).map((prov) => (
          <div key={prov} className="mb-3">
            <div className={clsx(label, 'flex items-center gap-2')}>{PROVIDERS[prov].name}{!keyFor(prov) && <span className="normal-case tracking-normal text-amber-600">· add a key above to use these</span>}</div>
            <div className="space-y-1.5">
              {(s?.models ?? []).filter((m) => providerOf(m) === prov).map((m) => (
                <label key={m} className={clsx('flex items-start gap-3 rounded-lg border px-3 py-2', keyFor(prov) ? 'cursor-pointer' : 'cursor-not-allowed opacity-50',
                  model === m ? 'border-blue-400 bg-blue-50 dark:border-blue-500 dark:bg-blue-950/40' : 'border-gray-200 hover:bg-gray-50 dark:border-gray-800 dark:hover:bg-gray-800/40')}>
                  <input type="radio" name="model" className="mt-0.5 accent-blue-600" checked={model === m} disabled={!keyFor(prov)} onChange={() => setModel(m)} />
                  <span>
                    <span className="block font-mono text-xs font-medium">{m}{m === s?.model && <span className="ml-2 rounded-full bg-emerald-100 px-1.5 font-sans text-[9px] text-emerald-700">current</span>}</span>
                    <span className="block text-[11px] text-gray-500">{MODEL_NOTES[m]}</span>
                  </span>
                </label>
              ))}
            </div>
          </div>
        ))}
        <button className={btn.primary} disabled={!s || model === s.model || saveModel.isPending} onClick={() => saveModel.mutate()}>Save default model</button>
      </section>

      {p && (
        <section className={clsx(card, 'p-5')}>
          <div className="mb-2 flex items-center gap-2"><ShieldCheck className="h-4 w-4 text-emerald-600" /><h3 className="text-sm font-semibold">Guardrail policy</h3>
            <span className="ml-auto text-[10px] text-gray-400">read-only · set in invoice_agents/config.py</span></div>
          <dl className="grid grid-cols-2 gap-x-6 gap-y-1.5 text-xs">
            <dt className="text-gray-500">Extra scrutiny above</dt><dd className="tabular-nums">${p.scrutiny_threshold?.toLocaleString()}</dd>
            <dt className="text-gray-500">Always a human above</dt><dd className="tabular-nums">${p.human_threshold?.toLocaleString()}</dd>
            <dt className="text-gray-500">Reject at fraud signals</dt><dd className="tabular-nums">{p.fraud_signals_to_reject}</dd>
            <dt className="text-gray-500">Price variance warning</dt><dd className="tabular-nums">{Math.round(p.price_variance_warn * 100)}%</dd>
            <dt className="text-gray-500">Max audit objections</dt><dd className="tabular-nums">{p.max_critique_rounds}</dd>
          </dl>
        </section>
      )}
    </div>
  )
}

function KeyCard({ provider, s, onChange }: { provider: Provider; s: Settings; onChange: () => void }) {
  const meta = PROVIDERS[provider]
  const isSet = provider === 'xai' ? s.xai_key_set : s.anthropic_key_set
  const hint = provider === 'xai' ? s.xai_key_hint : s.anthropic_key_hint
  const field = provider === 'xai' ? 'xai_api_key' : 'anthropic_api_key'
  const [key, setKey] = useState('')
  const [show, setShow] = useState(false)
  const [tested, setTested] = useState<string[] | null>(null)
  const err = (title: string) => (e: ApiError) => toast.error(title, { description: e.message })

  const test = useMutation({
    mutationFn: () => api.testSettings(provider, key || undefined),
    onSuccess: (r) => { setTested(r.models); toast.success('Key works', { description: `${r.models.length} models available.` }) },
    onError: err('Key check failed'),
  })
  const save = useMutation({
    mutationFn: () => api.saveSettings({ [field]: key }),
    onSuccess: () => { setKey(''); setTested(null); onChange(); toast.success(`${meta.name} key saved`, { description: 'Agents use it from their next turn.' }) },
    onError: err('Could not save the key'),
  })
  const remove = useMutation({
    mutationFn: () => api.saveSettings({ [field]: '' }),
    onSuccess: () => { onChange(); toast(`${meta.name} key removed`) },
    onError: err('Could not remove the key'),
  })

  return (
    <section className={clsx(card, 'p-5')}>
      <div className="mb-4 flex items-center gap-2">
        <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-blue-50 text-blue-600 dark:bg-blue-900/30 dark:text-blue-300"><KeyRound className="h-4 w-4" /></span>
        <div>
          <h3 className="text-sm font-semibold">{meta.name} API key</h3>
          <p className="text-[11px] text-gray-500">{meta.note}</p>
        </div>
        <span className="ml-auto shrink-0">
          {isSet ? (
            <span className="inline-flex items-center gap-1 rounded-full bg-emerald-50 px-2 py-0.5 text-[11px] font-medium text-emerald-700 ring-1 ring-inset ring-emerald-200 dark:bg-emerald-900/40 dark:text-emerald-200 dark:ring-emerald-800/60">
              <span className="h-1.5 w-1.5 rounded-full bg-emerald-500" /> Connected · <span className="font-mono">{hint}</span>
            </span>
          ) : (
            <span className="inline-flex items-center gap-1 rounded-full bg-gray-100 px-2 py-0.5 text-[11px] font-medium text-gray-600 ring-1 ring-inset ring-gray-200 dark:bg-gray-800 dark:text-gray-300 dark:ring-gray-700">
              <span className="h-1.5 w-1.5 rounded-full bg-gray-400" /> Not set
            </span>
          )}
        </span>
      </div>
      <label className="block">
        <span className={label}>{isSet ? 'Replace key' : `Paste a key from ${meta.console}`}</span>
        <div className="flex gap-2">
          <div className="relative flex-1">
            <input type={show ? 'text' : 'password'} autoComplete="off" spellCheck={false} className={clsx(input, 'pr-9 font-mono')} placeholder={meta.prefix}
              value={key} onChange={(e) => { setKey(e.target.value.trim()); setTested(null) }} />
            <button type="button" className="absolute right-2 top-1/2 -translate-y-1/2 text-gray-400 hover:text-gray-600" onClick={() => setShow((v) => !v)} title={show ? 'Hide' : 'Show'}>
              {show ? <EyeOff className="h-3.5 w-3.5" /> : <Eye className="h-3.5 w-3.5" />}
            </button>
          </div>
          <button className={btn.secondary} disabled={(!key && !isSet) || test.isPending} onClick={() => test.mutate()}>{test.isPending ? 'Testing…' : 'Test'}</button>
          <button className={btn.primary} disabled={!key || save.isPending} onClick={() => save.mutate()}>{save.isPending ? 'Verifying…' : 'Save key'}</button>
        </div>
      </label>
      {tested && (
        <div className="mt-3 flex flex-wrap items-center gap-1.5 text-[11px] text-emerald-700 dark:text-emerald-300">
          <CheckCircle2 className="h-3.5 w-3.5" /> Key accepted. Models:
          {tested.slice(0, 12).map((m) => <span key={m} className="rounded-full bg-gray-100 px-1.5 py-0.5 font-mono text-[10px] text-gray-600 dark:bg-gray-800 dark:text-gray-300">{m}</span>)}
        </div>
      )}
      <div className="mt-4 flex items-start gap-2 rounded-lg bg-gray-50 px-3 py-2 text-[11px] text-gray-500 dark:bg-gray-950/50">
        <Lock className="mt-0.5 h-3.5 w-3.5 shrink-0" />
        <span>Verified with the provider before saving, then stored in <code className="font-mono">.env</code> on this machine (gitignored, owner-only). The key is never sent back to the browser.</span>
      </div>
      {isSet && (
        <button className={clsx(btn.tiny, 'mt-3 text-red-600 dark:text-red-400')} disabled={remove.isPending}
          onClick={() => confirm(`Remove the ${meta.name} key? Agents on ${provider === 'xai' ? 'grok' : 'claude'} models will stop and new cases go to the human queue.`) && remove.mutate()}>
          <Trash2 className="h-3 w-3" /> Remove key
        </button>
      )}
    </section>
  )
}
