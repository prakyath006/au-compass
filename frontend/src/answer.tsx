import type { ReactNode } from 'react'

type Truth = 'TRUE' | 'FALSE' | 'UNKNOWN'

interface Citation {
  id: string
  url: string
  title: string
  excerpt: string
  source_version: string
  locator: string
  checked_at: string
}
interface Claim { text: string; citation_ids: string[] }
interface ProductMatch {
  product: string
  satisfied: string[]
  unsatisfied: string[]
  unknown: string[]
  citation_ids?: string[]
}
interface ExecutionTrace {
  rule_id: string
  product: string
  kind: 'eligibility' | 'fee'
  applicable: Truth
  outcome: Truth
  conditions: { field: string; operator: string; expected: string; outcome: Truth }[]
  provided: Record<string, string | boolean | number>
  missing: string[]
  amount: string | null
  currency: string | null
  evidence_ids: string[]
}
export interface QueryResponse {
  request_id: string
  session_id: string
  status: 'answered' | 'clarification' | 'abstained'
  mode: 'fixture' | 'live' | 'deterministic-only'
  answer: string
  citations: Citation[]
  claims?: Claim[]
  answer_ref?: string | null
  knowledge_release?: string
  language?: 'en' | 'hi' | 'hinglish'
  clarification?: string | null
  product_matches?: ProductMatch[]
  execution_traces?: ExecutionTrace[]
  suggested_followups?: string[]
}

const conditionLabel = { TRUE: 'Satisfied', FALSE: 'Not met', UNKNOWN: 'Needed' }
const ruleLabel = { TRUE: 'Applies', FALSE: 'Does not apply', UNKNOWN: 'Needs details' }
const operators: Record<string, string> = { eq: '=', ne: '≠', gte: '≥', gt: '>', lte: '≤', lt: '<' }
const fieldLabel = (field: string) => field.replaceAll('_', ' ')

function financialText(text: string) {
  return text.split(/((?:INR\s+|₹\s*)\d[\d,]*(?:\.\d+)?|\d+(?:\.\d+)?%)/g).map((part, index) =>
    index % 2 === 0 ? part : <strong className="financial-value" key={index}>{part}</strong>)
}

type Comparison = { summary: Claim[]; rows: Map<string, Map<string, Claim[]>> }

function alignedComparison(data: QueryResponse): Comparison | null {
  const matches = data.product_matches ?? []
  const claims = data.claims ?? []
  if (matches.length < 2 || !claims.length || claims.map(claim => claim.text).join('\n') !== data.answer) return null

  const summary: Claim[] = []
  const rows = new Map<string, Map<string, Claim[]>>()
  for (const claim of claims) {
    const match = matches.find(item => claim.text.toLowerCase().startsWith(`${item.product.toLowerCase()} — `) &&
      claim.citation_ids.some(id => item.citation_ids?.includes(id)))
    if (!match) {
      if (rows.size === 0 && claim.citation_ids.length > 0) {
        summary.push(claim)
        continue
      }
      return null
    }
    const evidence = data.citations.find(citation => claim.citation_ids.includes(citation.id) && match?.citation_ids?.includes(citation.id))
    const attribute = evidence?.locator.split(' / ').at(-1)?.replace(/\s*\[\d+\]$/, '')
    if (!attribute) return null
    const row = rows.get(attribute) ?? new Map<string, Claim[]>()
    const cell = row.get(match.product) ?? []
    cell.push({ ...claim, text: claim.text.slice(match.product.length + 3) })
    row.set(match.product, cell)
    rows.set(attribute, row)
  }
  return rows.size > 0 ? { summary, rows } : null
}

function RuleTrace({ trace, references }: { trace: ExecutionTrace; references: (ids: string[]) => ReactNode }) {
  return <section className="rule-card">
    <div className="rule-heading">
      <h4 className="product-name">{trace.product} · {trace.kind === 'fee' ? 'Fee estimate' : 'Eligibility check'}</h4>
      {references(trace.evidence_ids)}
    </div>
    <p className="rule-badges">
      <span className={`tag truth-${trace.applicable.toLowerCase()}`}>{ruleLabel[trace.applicable]}</span>
      {trace.kind === 'eligibility' && trace.applicable !== 'FALSE' && <span className={`tag truth-${trace.outcome.toLowerCase()}`}>{conditionLabel[trace.outcome]}</span>}
    </p>
    {trace.amount !== null && <dl className="fee-result"><dt>Estimated monthly fee</dt><dd className="rule-amount">{trace.currency} {trace.amount}</dd></dl>}
    {trace.missing.length > 0 && <p className="muted">Still needed: {trace.missing.map(fieldLabel).join(', ')}</p>}
    <details className="disclosure">
      <summary>Conditions evaluated</summary>
      {Object.keys(trace.provided).length > 0 && <p className="muted">Inputs used: {Object.entries(trace.provided).map(([field, value]) => `${fieldLabel(field)}: ${String(value)}`).join(' · ')}</p>}
      <ul className="condition-list">{trace.conditions.map((condition, index) => <li key={index}>
        <span>{fieldLabel(condition.field)} {operators[condition.operator] ?? condition.operator} {condition.expected}</span>
        <span className={`tag truth-${condition.outcome.toLowerCase()}`}>{conditionLabel[condition.outcome]}</span>
      </li>)}</ul>
    </details>
  </section>
}

export function Answer({ turnId, data, question, heading, evidence }: { turnId: string; data: QueryResponse; question: string; heading: string; evidence: string }) {
  const matches = data.product_matches ?? []
  const claims = data.claims ?? []
  const comparison = alignedComparison(data)
  const hasClaimText = claims.length > 0 && [claims.map(claim => claim.text).join('\n'), claims.map(claim => claim.text).join('\n\n')].includes(data.answer)
  const balanceQuestion = /\b(?:minimum\b.*\bbalance|monthly minimum)\b/i.test(question)
  const balanceClaims = balanceQuestion && data.status === 'answered' && hasClaimText ? claims.filter(claim =>
    data.citations.some(citation => claim.citation_ids.includes(citation.id) && /\/ Monthly minimum \[\d+\]$/.test(citation.locator))) : []
  const leadClaim = balanceClaims.length === 1 ? balanceClaims[0] : undefined
  const orderedClaims = leadClaim ? [leadClaim, ...claims.filter(claim => claim !== leadClaim)] : claims

  function openSource(index: number) {
    const drawer = document.getElementById(`sources-drawer-${turnId}`)
    if (drawer instanceof HTMLDetailsElement) drawer.open = true
    const details = document.getElementById(`turn-${turnId}-source-${index + 1}`)
    if (details instanceof HTMLDetailsElement) {
      details.open = true
      details.querySelector('summary')?.focus({ preventScroll: true })
      details.scrollIntoView({ block: 'nearest' })
    }
  }

  function references(ids: string[]) {
    const citations = data.citations.flatMap((citation, index) => ids.includes(citation.id) ? [{ citation, index }] : [])
    if (!citations.length) return null
    return <span className="inline-references">{citations.map(({ citation, index }) => <button
      key={citation.id} type="button" aria-label={`Open source ${index + 1}`} onClick={() => openSource(index)}>{index + 1}</button>)}</span>
  }

  return <div className={`answer-card state-${data.status}`}>
    <div className="answer-heading">
      <h3 className="answer-status-heading">{heading}</h3>
    </div>
    {comparison ? <>
      {comparison.summary.map((claim, index) => <p key={index} className="answer-text">{financialText(claim.text)} {references(claim.citation_ids)}</p>)}
      <div className="comparison-scroll" role="region" aria-label="Scrollable product comparison" tabIndex={0}>
        <table className={matches.length > 2 ? 'comparison-table comparison-wide' : 'comparison-table'}>
          <caption>Product comparison</caption>
          <thead><tr><th scope="col">Feature</th>{matches.map(match => <th scope="col" key={match.product}>{match.product}</th>)}</tr></thead>
          <tbody>{[...comparison.rows].map(([attribute, cells]) => <tr key={attribute}>
            <th scope="row">{attribute}</th>{matches.map(match => <td key={match.product}>
              {cells.get(match.product)?.map(claim => <p key={claim.text}>{financialText(claim.text)} {references(claim.citation_ids)}</p>) ?? <span className="muted">—</span>}
            </td>)}
          </tr>)}</tbody>
        </table>
      </div>
    </> : hasClaimText ? <div className="answer-claims">{orderedClaims.map((claim, index) => <div key={index}>
      {leadClaim && index === 1 && <h4 className="related-heading">Related conditions</h4>}
      <p><span>{financialText(claim.text)}</span> {references(claim.citation_ids)}</p>
    </div>)}</div> : <p className="answer-text">{financialText(data.answer)}</p>}

    {data.clarification && <p className="clarification">{data.clarification}</p>}

    {matches.some(match => match.satisfied.length || match.unsatisfied.length || match.unknown.length) &&
      <div className="product-grid">{matches.filter(match => match.satisfied.length || match.unsatisfied.length || match.unknown.length).map(match => <section className="product-card" key={match.product}>
        <h4 className="product-name">{match.product} {references(match.citation_ids ?? [])}</h4>
        {match.satisfied.length > 0 && <p><strong>Meets criteria:</strong> {match.satisfied.join(', ')}</p>}
        {match.unsatisfied.length > 0 && <p><strong>Does not meet:</strong> {match.unsatisfied.join(', ')}</p>}
        {match.unknown.length > 0 && <p><strong>Needs confirmation:</strong> {match.unknown.join(', ')}</p>}
      </section>)}</div>}

    {data.execution_traces?.map(trace => <RuleTrace key={trace.rule_id} trace={trace} references={references} />)}

    {data.citations.length > 0 && <details id={`sources-drawer-${turnId}`} className="evidence-drawer">
      <summary className="evidence-summary">
        <span>{evidence}</span>
        <span className="count">{data.citations.length}</span>
      </summary>
      <div className="evidence">
        <ol>{data.citations.map((citation, index) => <li key={citation.id}>
          <details id={`turn-${turnId}-source-${index + 1}`} className="disclosure" open={data.citations.length === 1}>
            <summary><span className="source-number" aria-hidden="true">{index + 1}</span><span>{citation.title}<small>{citation.locator}</small></span></summary>
            <blockquote>{citation.excerpt}</blockquote>
            <dl className="evidence-meta"><dt>Source URL</dt><dd>{citation.url}</dd><dt>Checked</dt><dd>{new Date(citation.checked_at).toLocaleDateString()}</dd></dl>
          </details>
        </li>)}</ol>
      </div>
    </details>}
  </div>
}
