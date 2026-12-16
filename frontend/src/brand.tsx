export function Brand({ subtitle = 'Personal banking assistant' }: { subtitle?: string }) {
  return <div className="brand">
    <span className="brand-mark" aria-hidden="true"><span /></span>
    <div><strong>AU Compass</strong><span>{subtitle}</span></div>
  </div>
}
