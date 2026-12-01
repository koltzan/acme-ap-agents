export type Decision = 'approved' | 'rejected' | 'escalated' | 'error'
export interface AgentNode { id: string; role: string; title: string; instruction: string; skills: string[]; model?: string | null; memory: boolean; wiki: boolean; max_turns: number }
export interface Edge { from: string; to: string; label: string; kind: 'flow' | 'loopback'; description: string; max_uses: number; enabled: boolean }
export interface DirectiveGraph { meta: { title?: string; description?: string }; entry: string; max_hops: number; nodes: AgentNode[]; edges: Edge[] }
export interface DirectivesPayload {
  version: number; graph: DirectiveGraph; rendered: string; errors: string[]; warnings: string[]; note?: string; updated_by?: string; updated_at?: string
  roles: Record<string, string>; skills: string[]; terminals: Record<string, string>; models: string[]; default_model: string
}
export interface RunRow {
  run_id: string; source_file: string; status: string; decision: Decision | null; invoice_number: string | null; vendor: string | null
  amount_usd: number | null; hops: number; llm_model: string; graph_version: number; started_at: string; finished_at: string | null; duration_ms: number | null; batch_id: string | null
}
export interface RunEvent { run_id: string; seq: number; ts: string; type: string; agent: string | null; data: Record<string, any> }
export interface Finding { code: string; severity: 'error' | 'warning' | 'info'; message: string; check: string }
export interface LineItem { item: string; quantity: number; unit_price: number | null; amount: number | null; note: string | null; sku: string | null }
export interface Invoice {
  invoice_number: string | null; vendor: string | null; vendor_address: string | null; invoice_date: string | null; due_date: string | null; due_date_raw: string | null
  currency: string; line_items: LineItem[]; subtotal: number | null; tax: number | null; shipping: number | null; total: number | null; payment_terms: string | null; revision: string | null
}
export interface Note { id: number; from: string; to: string; intent: string; body: string; in_reply_to: number | null; expects_action: boolean; resolution: string | null; ts: string }
export interface Hop {
  seq: number; agent: string; role: string; title: string; ms: number; summary: string; recalled: number; retained: string[]; llm_calls: any[]; detail: Record<string, any>
  guard: { allowed: boolean; reason: string; final_to: string; final_intent: string; proposed: { to: string; intent: string; message: string } }
}
export interface RunResult {
  run_id: string; source_file: string; status: string; decision: Decision; llm_model: string; graph_version: number; duration_ms: number
  baton: { hops: number; trail: Hop[]; notes: Note[]; status: string; error: string | null; turns: Record<string, number> }
  case: {
    raw_text: string
    extraction: { invoice: Invoice; method: string; source_format: string; attempts: number; corrections: string[]; content_hash: string } | null
    report: { findings: Finding[]; total_usd: number | null; fraud_score: number; summary: string } | null
    ctx: { amount_due_usd: number | null; fraud_signals: string[]; fx_rate: number } | null
    decision: string | null; reasoning: string; ceiling: string | null; ceiling_reasons: string[]
    audit_rounds: { round: number; proposal: string; reasoning: string; critic_agrees: boolean; critique: string }[]
    payment: { status: string; amount_usd: number | null; reference: string | null; message: string } | null
    final_decision: string | null
  }
}
export interface RunDetail extends RunRow { result: RunResult | null }
export interface MemoryItem {
  id: string; bank_id: string; content?: string; tags?: string[]; name?: string; kind?: string; attributes?: Record<string, any>
  statement?: string; scope?: string; label?: string; summary?: string; applies_when?: string; created_at: string; source?: string
}
export interface Bank { bank_id: string; memory_units: number; entities: number; directives: number; mental_models: number }
export interface WikiPageMeta { slug: string; section: string; title: string; updated_by: string; updated_at: string; revision: number; size: number }
export interface WikiPage { slug: string; section: string; title: string; body: string; updated_by: string; updated_at: string; revision: number }
export interface InboxRow {
  name: string; ext: string; bytes: number; received_at: string; invoice_number?: string | null; vendor?: string | null; invoice_date?: string | null
  total?: number | null; currency?: string; last_run: { run_id: string; status: string; decision: Decision | null; started_at: string } | null
}
