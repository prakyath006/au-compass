export function Brand({ subtitle = 'Verified guide · Savings, FD & LIT Card' }: { subtitle?: string }) {
  return <div className="brand">
    <span className="brand-mark" aria-hidden="true"><span /></span>
    <div><strong>AU Compass</strong><span>{subtitle}</span></div>
  </div>
}
