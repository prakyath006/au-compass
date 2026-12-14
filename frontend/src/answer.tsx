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
}

export interface QueryResponse {
  status: 'answered' | 'clarification' | 'abstained'
  mode: 'fixture' | 'live' | 'deterministic-only'
  answer: string
  citations: Citation[]
  claims?: { text: string; citation_ids: string[] }[]
  session_id: string
  knowledge_release?: string
  language?: 'en' | 'hi' | 'hinglish'
  clarification?: string | null
  product_matches?: ProductMatch[]
  execution_traces?: ExecutionTrace[]
}

const conditionLabel = { TRUE: 'Satisfied', FALSE: 'Unsatisfied', UNKNOWN: 'Unknown' }
const ruleLabel = { TRUE: 'Applies', FALSE: 'Does not apply', UNKNOWN: 'Applicability unknown' }
const operators: Record<string, string> = { eq: '=', ne: '≠', gte: '≥', gt: '>', lte: '≤', lt: '<' }
const fieldLabel = (field: string) => field.replaceAll('_', ' ')

function RuleTrace({ trace }: { trace: ExecutionTrace }) {
  return <section className="rule-card">
    <h3 className="product-name">{trace.product} · {trace.kind === 'fee' ? 'Fee calculation' : 'Eligibility assessment'}</h3>
    <p><span className={`tag truth-${trace.applicable.toLowerCase()}`}>{ruleLabel[trace.applicable]}</span>{trace.kind === 'eligibility' && trace.applicable !== 'FALSE' && <span className={`tag truth-${trace.outcome.toLowerCase()}`}>{conditionLabel[trace.outcome]}</span>}</p>
    {trace.amount !== null && <p className="rule-amount">{trace.currency} {trace.amount}</p>}
    {trace.missing.length > 0 && <p className="muted">Missing details: {trace.missing.map(fieldLabel).join(', ')}</p>}
    <details className="disclosure"><summary>Conditions evaluated</summary>
      {Object.keys(trace.provided).length > 0 && <p className="muted">Provided: {Object.entries(trace.provided).map(([field, value]) => `${fieldLabel(field)}: ${String(value)}`).join(' · ')}</p>}
      <ul className="condition-list">{trace.conditions.map((condition, index) => <li key={index}>
        <span>{fieldLabel(condition.field)} {operators[condition.operator] ?? condition.operator} {condition.expected}</span>
        <span className={`tag truth-${condition.outcome.toLowerCase()}`}>{conditionLabel[condition.outcome]}</span>
      </li>)}</ul>
    </details>
  </section>
}

export function Answer({ data, heading, evidence }: { data: QueryResponse; heading: string; evidence: string }) {
  const matches = data.product_matches ?? []
  const claims = data.claims ?? []
  const comparison = matches.length > 1 && claims.length > 0 && claims.map(claim => claim.text).join('\n') === data.answer &&
    matches.every(match => claims.some(claim => claim.text.toLowerCase().startsWith(`${match.product.toLowerCase()} — `) && claim.citation_ids.some(id => match.citation_ids?.includes(id)))) &&
    claims.every(claim => matches.some(match => claim.text.toLowerCase().startsWith(`${match.product.toLowerCase()} — `) && claim.citation_ids.some(id => match.citation_ids?.includes(id))))

  return <section className={`answer-card state-${data.status}`} aria-labelledby="result-heading">
    <div className="answer-heading"><span className="answer-symbol" aria-hidden="true">{data.status === 'answered' ? '✦' : data.status === 'clarification' ? '?' : '–'}</span><h2 id="result-heading">{heading}</h2></div>
    {!comparison && <p className="answer-text">{data.answer}</p>}
    {data.clarification && <p className="clarification">{data.clarification}</p>}
    {comparison && <h3 className="section-label">Product comparison</h3>}
    {matches.length > 0 && <div className="product-grid">{matches.map(match => {
      const facts = comparison ? claims.filter(claim => claim.text.toLowerCase().startsWith(`${match.product.toLowerCase()} — `) && claim.citation_ids.some(id => match.citation_ids?.includes(id))) : []
      if (!facts.length && !match.satisfied.length && !match.unsatisfied.length && !match.unknown.length) return null
      return <section className="product-card" key={match.product}>
        <h3 className="product-name">{match.product}</h3>
        {facts.length > 0 && <ul>{facts.map(claim => <li key={claim.text}>{claim.text.slice(match.product.length + 3)}</li>)}</ul>}
        {match.satisfied.length > 0 && <p><strong>Satisfied</strong> · {match.satisfied.join(', ')}</p>}
        {match.unsatisfied.length > 0 && <p><strong>Unsatisfied</strong> · {match.unsatisfied.join(', ')}</p>}
        {match.unknown.length > 0 && <p><strong>Unknown</strong> · {match.unknown.join(', ')}</p>}
      </section>
    })}</div>}
    {data.execution_traces?.map(trace => <RuleTrace key={trace.rule_id} trace={trace} />)}
    {data.citations.length > 0 && <div className="evidence">
      <h3>{evidence} <span className="count">{data.citations.length}</span></h3>
      <ol>{data.citations.map(citation => <li key={citation.id}>
        <details className="disclosure" open={!comparison}>
          <summary><span>{citation.title}</span><small>{citation.locator}</small></summary>
          <blockquote>{citation.excerpt}</blockquote>
          <dl className="evidence-meta"><dt>Source URL</dt><dd>{citation.url}</dd><dt>Source version</dt><dd>{citation.source_version}</dd><dt>Source checked</dt><dd>{new Date(citation.checked_at).toLocaleString()}</dd></dl>
        </details>
      </li>)}</ol>
    </div>}
    {data.knowledge_release && <details className="release-id"><summary>Knowledge release</summary><code>{data.knowledge_release}</code></details>}
  </section>
}
