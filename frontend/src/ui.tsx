// Shared UI primitives. Plain bordered sections, dense tables, text status labels.
import { useEffect, useState, type ButtonHTMLAttributes, type ReactNode } from 'react'
import type { Num } from './api'

export function cx(...c: (string | false | null | undefined)[]) {
  return c.filter(Boolean).join(' ')
}

type Variant = 'primary' | 'secondary' | 'ghost' | 'danger'
export function Button({ variant = 'secondary', small, className, ...p }: ButtonHTMLAttributes<HTMLButtonElement> & { variant?: Variant; small?: boolean }) {
  const v = {
    primary: 'bg-accent text-white border-accent hover:bg-accent-hover disabled:bg-ink-3 disabled:border-ink-3',
    secondary: 'bg-white text-ink border-line-strong hover:bg-panel disabled:text-ink-3',
    ghost: 'bg-transparent text-accent border-transparent hover:bg-accent-soft disabled:text-ink-3',
    danger: 'bg-white text-fail border-line-strong hover:bg-fail-soft disabled:text-ink-3',
  }[variant]
  return (
    <button
      {...p}
      className={cx(
        'inline-flex items-center gap-1.5 rounded border font-medium whitespace-nowrap disabled:cursor-not-allowed',
        small ? 'h-7 px-2.5 text-[12.5px]' : 'h-8 px-3 text-[13px]',
        v,
        className,
      )}
    />
  )
}

const STATUS: Record<string, [string, string]> = {
  // validation
  validated: ['Numerically validated', 'pass'],
  partially_validated: ['Partially validated', 'warn'],
  not_validated: ['Not validated', 'fail'],
  executed_not_validated: ['Executed, not validated', 'neutral'],
  compiled: ['Compiled only', 'neutral'],
  not_compiled: ['Not compiled', 'fail'],
  // per case
  pass: ['Pass', 'pass'],
  fail: ['Fail', 'fail'],
  // analysis
  convertible: ['Convertible', 'pass'],
  convertible_with_warnings: ['Convertible, with warnings', 'warn'],
  not_convertible: ['Not convertible', 'fail'],
  // conversion
  generated: ['Generated and compiled', 'pass'],
  compile_failed: ['Generated, compile failed', 'fail'],
  // jobs
  queued: ['Queued', 'neutral'],
  running: ['Running', 'info'],
  succeeded: ['Finished', 'pass'],
  failed: ['Failed', 'fail'],
  completed: ['Completed', 'pass'],
  analysis_only: ['Findings only', 'neutral'],
}

const TONE: Record<string, string> = {
  pass: 'bg-pass-soft text-pass border-pass/25',
  fail: 'bg-fail-soft text-fail border-fail/25',
  warn: 'bg-warn-soft text-warn border-warn/25',
  info: 'bg-info-soft text-info border-info/25',
  neutral: 'bg-panel-2 text-ink-2 border-line-strong',
}

export function StatusBadge({ status, label, tone }: { status?: string | null; label?: string; tone?: string }) {
  if (!status && !label) return <span className="text-ink-3">-</span>
  const [l, t] = STATUS[status ?? ''] ?? [label ?? (status ?? '').replace(/_/g, ' '), tone ?? 'neutral']
  return (
    <span className={cx('inline-flex items-center rounded-sm border px-1.5 py-px text-[12px] font-medium whitespace-nowrap', TONE[tone ?? t])}>
      {label ?? l}
    </span>
  )
}

export function Section({ title, actions, children, className, description }: { title: ReactNode; actions?: ReactNode; children: ReactNode; className?: string; description?: ReactNode }) {
  return (
    <section className={cx('border-t border-line pt-3', className)}>
      <div className="mb-2 flex items-start justify-between gap-4">
        <div>
          <h2 className="text-[14.5px] font-semibold">{title}</h2>
          {description && <p className="mt-0.5 max-w-3xl text-[13px] text-ink-2">{description}</p>}
        </div>
        {actions && <div className="flex shrink-0 items-center gap-2">{actions}</div>}
      </div>
      {children}
    </section>
  )
}

export function PageHeader({ title, subtitle, actions }: { title: ReactNode; subtitle?: ReactNode; actions?: ReactNode }) {
  return (
    <header className="mb-5 flex flex-wrap items-end justify-between gap-x-6 gap-y-3 border-b border-line pb-3">
      <div className="min-w-[12rem] flex-1">
        <h1 className="text-[19px] font-semibold">{title}</h1>
        {subtitle && <div className="mt-0.5 text-[13px] text-ink-2">{subtitle}</div>}
      </div>
      {actions && <div className="flex shrink-0 items-center gap-2">{actions}</div>}
    </header>
  )
}

export function KV({ rows, className }: { rows: [ReactNode, ReactNode][]; className?: string }) {
  return (
    <dl className={cx('grid grid-cols-[max-content_1fr] gap-x-6 gap-y-1 text-[13px]', className)}>
      {rows.map(([k, v], i) => (
        <div key={i} className="contents">
          <dt className="text-ink-2">{k}</dt>
          <dd className="min-w-0 break-words">{v ?? <span className="text-ink-3">-</span>}</dd>
        </div>
      ))}
    </dl>
  )
}

export function Notice({ tone = 'info', children, className }: { tone?: 'info' | 'warn' | 'fail' | 'pass'; children: ReactNode; className?: string }) {
  const t = { info: 'border-info/30 bg-info-soft', warn: 'border-warn/30 bg-warn-soft', fail: 'border-fail/30 bg-fail-soft', pass: 'border-pass/30 bg-pass-soft' }[tone]
  return <div className={cx('rounded border px-3 py-2 text-[13px]', t, className)}>{children}</div>
}

export function ErrorText({ error }: { error: unknown }) {
  if (!error) return null
  const msg = error instanceof Error ? error.message : String(error)
  return <Notice tone="fail">{msg}</Notice>
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="py-6 text-[13px] text-ink-2">{children}</div>
}

export function Loading({ what = 'Loading' }: { what?: string }) {
  return <div className="py-6 text-[13px] text-ink-3">{what}…</div>
}

export function Field({ label, hint, children }: { label: string; hint?: ReactNode; children: ReactNode }) {
  return (
    <label className="block text-[13px]">
      <span className="mb-1 block font-medium text-ink-2">{label}</span>
      {children}
      {hint && <span className="mt-1 block text-[12px] text-ink-3">{hint}</span>}
    </label>
  )
}

export const inputCls = 'h-8 w-full rounded border border-line-strong bg-white px-2 text-[13px] focus:border-accent focus:outline-none'

export function Tabs<T extends string>({ value, onChange, tabs }: { value: T; onChange: (v: T) => void; tabs: [T, ReactNode][] }) {
  return (
    <div className="mb-3 flex gap-0 border-b border-line">
      {tabs.map(([k, l]) => (
        <button
          key={k}
          onClick={() => onChange(k)}
          className={cx('-mb-px border-b-2 px-3 py-1.5 text-[13px]', value === k ? 'border-accent font-medium text-ink' : 'border-transparent text-ink-2 hover:text-ink')}
        >
          {l}
        </button>
      ))}
    </div>
  )
}

export function fmtNum(v: Num | undefined, digits = 4): string {
  if (v === null || v === undefined) return '-'
  if (typeof v === 'string') return v
  if (v === 0) return '0'
  const a = Math.abs(v)
  if (a >= 1e5 || a < 1e-3) return v.toExponential(Math.max(1, digits - 2))
  return Number(v.toPrecision(digits)).toString()
}

export function fmtVals(v: Num[] | null | undefined, max = 6): string {
  if (!v) return '-'
  const s = v.slice(0, max).map((x) => fmtNum(x, 6))
  return v.length > max ? `[${s.join(', ')}, … ${v.length} values]` : v.length === 1 ? s[0] : `[${s.join(', ')}]`
}

export function fmtBytes(n: number | null | undefined) {
  if (n === null || n === undefined) return '-'
  if (n < 1024) return `${n} B`
  return `${(n / 1024).toFixed(1)} KB`
}

export function fmtTime(iso: string | null | undefined) {
  if (!iso) return '-'
  const d = new Date(iso)
  return d.toLocaleString(undefined, { year: 'numeric', month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' })
}

export function Elapsed({ since }: { since: string | null }) {
  const [, tick] = useState(0)
  useEffect(() => {
    const t = setInterval(() => tick((x) => x + 1), 1000)
    return () => clearInterval(t)
  }, [])
  if (!since) return null
  const s = Math.max(0, Math.round((Date.now() - new Date(since).getTime()) / 1000))
  return <span className="num">{s} s</span>
}
