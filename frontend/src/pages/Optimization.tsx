import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { lazy, Suspense, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { api, type OptimizationRun } from '../api'
import { AINotes } from '../components/AINotes'
import { JobPanel, useEnvironment, useJob, useProject } from '../hooks'
import { Button, cx, Empty, ErrorText, Field, fmtNum, fmtTime, inputCls, KV, Loading, Notice, PageHeader, Section, StatusBadge, Tabs } from '../ui'

const CodeDiff = lazy(() => import('../components/Editors').then((m) => ({ default: m.CodeDiff })))

export default function OptimizationPage() {
  const id = Number(useParams().id)
  const qc = useQueryClient()
  const pq = useProject(id)
  const env = useEnvironment()
  const convs = useQuery({ queryKey: ['conversions', id], queryFn: () => api.conversions(id) })
  const runs = useQuery({ queryKey: ['optimizations', id], queryFn: () => api.optimizations(id) })
  const [opts, setOpts] = useState<string[]>(['licm', 'cse'])
  const [engine, setEngine] = useState('matlab')
  const [targets, setTargets] = useState<string[]>(['host', 'cortex-m4'])
  const [convId, setConvId] = useState<number | null>(null)
  const [jobId, setJobId] = useState<number | null>(null)
  const [sel, setSel] = useState<number | null>(null)
  const usable = convs.data?.filter((c) => c.status === 'generated') ?? []
  const cid = convId ?? usable[0]?.id ?? null
  const active = runs.data?.find((r) => r.status === 'queued' || r.status === 'running')
  const job = useJob(jobId ?? active?.job_id, [['optimizations', id], ['optimization']])
  const busy = !!job.data && (job.data.status === 'queued' || job.data.status === 'running')
  const start = useMutation({
    mutationFn: () => api.optimize(cid!, { options: opts, reference_engine: engine, targets }),
    onSuccess: (r) => {
      setJobId(r.job.id)
      setSel(r.optimization.id)
      qc.invalidateQueries({ queryKey: ['optimizations', id] })
    },
  })
  const rid = sel ?? runs.data?.[0]?.id ?? null
  const rq = useQuery({ queryKey: ['optimization', rid], queryFn: () => api.optimization(rid!), enabled: !!rid })
  const options = env.data?.optimization_options ?? {}
  const toggle = (list: string[], v: string) => (list.includes(v) ? list.filter((x) => x !== v) : [...list, v])

  return (
    <div className="space-y-5">
      <PageHeader title="Optimization" subtitle={pq.data?.name} />
      <Section
        title="Run"
        description="Findings are computed for every run. Selected rewrites are applied to a copy of the code; both versions are then regression-tested on the same cases and measured. A speed or size change is reported only when it exceeds the spread between repeated measurements."
      >
        {usable.length === 0 ? (
          <Empty>Optimization needs a conversion that compiled. <Link className="text-accent hover:underline" to={`/app/p/${id}/code`}>Generate code</Link>.</Empty>
        ) : (
          <>
            <div className="grid gap-6 lg:grid-cols-[1.3fr_1fr]">
              <div className="space-y-1.5">
                {Object.entries(options).map(([k, d]) => (
                  <label key={k} className="flex items-start gap-2 text-[13px]">
                    <input type="checkbox" className="mt-1" checked={opts.includes(k)} onChange={() => setOpts(toggle(opts, k))} />
                    <span><span className="mono">{k}</span> <span className="text-ink-2">{d}</span></span>
                  </label>
                ))}
                <p className="pt-1 text-[12.5px] text-ink-3">With no option selected, the run reports findings only.</p>
              </div>
              <div className="space-y-3">
                <Field label="Conversion">
                  <select className={inputCls} value={cid ?? ''} onChange={(e) => setConvId(Number(e.target.value))}>
                    {usable.map((c) => <option key={c.id} value={c.id}>#{c.id}, {fmtTime(c.created_at)}</option>)}
                  </select>
                </Field>
                <Field label="Regression reference">
                  <select className={inputCls} value={engine} onChange={(e) => setEngine(e.target.value)}>
                    <option value="matlab">MATLAB {!env.data ? '(checking)' : env.data.matlab.available ? env.data.matlab.version : '(not available)'}</option>
                    <option value="octave">GNU Octave</option>
                    <option value="none">None (compare original and optimized C only)</option>
                  </select>
                </Field>
                <div className="text-[13px]">
                  <div className="mb-1 font-medium text-ink-2">Measure size and stack for</div>
                  {(env.data?.targets ?? []).map((t) => (
                    <label key={t} className="mr-4 inline-flex items-center gap-1.5">
                      <input type="checkbox" checked={targets.includes(t)} onChange={() => setTargets(toggle(targets, t))} /> {t}
                    </label>
                  ))}
                </div>
              </div>
            </div>
            <div className="mt-3"><Button variant="primary" disabled={!cid || busy || start.isPending || targets.length === 0} onClick={() => start.mutate()}>Run optimization</Button></div>
            <ErrorText error={start.error} />
          </>
        )}
      </Section>
      {job.data && (busy || jobId) && <JobPanel job={job.data} title="Optimization job" />}
      <Section
        title="Results"
        actions={
          runs.data && runs.data.length > 0 ? (
            <select className="h-8 rounded border border-line-strong px-2 text-[13px]" value={rid ?? ''} onChange={(e) => setSel(Number(e.target.value))}>
              {runs.data.map((r) => <option key={r.id} value={r.id}>Run #{r.id}: {r.options.join(', ') || 'findings only'} ({fmtTime(r.created_at)})</option>)}
            </select>
          ) : null
        }
      >
        {runs.isLoading || rq.isLoading ? <Loading /> : !rq.data ? <Empty>No optimization runs yet.</Empty> : <RunView run={rq.data} projectId={id} />}
      </Section>
    </div>
  )
}

type Tab = 'findings' | 'regression' | 'measure' | 'diff' | 'ai'

function RunView({ run, projectId }: { run: OptimizationRun; projectId: number }) {
  const [tab, setTab] = useState<Tab>('findings')
  const [file, setFile] = useState<string | null>(null)
  const r = run.record
  if (!r) return <Empty>Run #{run.id} is {run.status}.</Empty>
  const reg = r.regression
  const b = r.benchmark
  const diffFiles = Object.keys(r.diff ?? {})
  const f = file ?? diffFiles.find((n) => n.endsWith('.c')) ?? diffFiles[0]
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-x-5 gap-y-2 text-[13px]">
        <StatusBadge status={r.status} />
        <span>Options: <span className="mono">{r.options.join(', ') || 'none'}</span></span>
        {reg && <span>Regression: {r.regression_passed ? <StatusBadge label="no new failures" tone="pass" /> : <StatusBadge label="new failures" tone="fail" />}</span>}
        {reg && <span>Bit-identical outputs in <span className="num">{reg.bit_identical_cases}/{reg.compared_cases}</span> cases</span>}
        {b && <span>Speed: {b.comparison.verdict}{b.comparison.significant && b.comparison.change_percent != null ? ` (${b.comparison.change_percent > 0 ? '+' : ''}${b.comparison.change_percent}% time)` : ''}</span>}
      </div>
      {r.error && <Notice tone="fail">{r.error}</Notice>}
      <Tabs<Tab>
        value={tab}
        onChange={setTab}
        tabs={[['findings', `Findings (${r.findings.length})`], ['regression', 'Regression'], ['measure', 'Time, size and stack'], ['diff', 'Code changes'], ['ai', 'AI review']]}
      />
      {tab === 'findings' && (
        r.findings.length === 0 ? <Empty>No findings.</Empty> : (
          <table className="data">
            <thead><tr><th>Severity</th><th>Category</th><th>Location</th><th>Finding</th><th>Recommendation</th><th>Automatic rewrite</th></tr></thead>
            <tbody>
              {r.findings.map((x) => (
                <tr key={x.id}>
                  <td><StatusBadge label={x.severity} tone={x.severity === 'high' ? 'fail' : x.severity === 'medium' ? 'warn' : 'neutral'} /></td>
                  <td className="text-ink-2">{x.category}</td>
                  <td className="mono text-[12.5px] whitespace-nowrap">{x.function}{x.line ? `:${x.line}` : ''}</td>
                  <td><div className="font-medium">{x.title}</div><div className="text-ink-2">{x.detail}</div></td>
                  <td className="text-ink-2">{x.recommendation}</td>
                  <td className="mono text-[12.5px]">{x.transform ?? '-'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )
      )}
      {tab === 'regression' && (
        !reg ? <Empty>No rewrites were selected, so there is nothing to regression-test.</Empty> : (
          <div className="space-y-3">
            <table className="data">
              <thead><tr><th>Variant</th><th>Status</th><th>Passed</th><th>Failed</th><th>Not compared</th><th>Max abs error</th><th>Max rel error</th></tr></thead>
              <tbody>
                {(['original', 'optimized'] as const).map((k) => (
                  <tr key={k}>
                    <td className="font-medium">{k}</td>
                    <td><StatusBadge status={reg[k].status} /></td>
                    <td className="num">{reg[k].passed}</td>
                    <td className="num">{reg[k].failed}</td>
                    <td className="num">{reg[k].not_validated}</td>
                    <td className="num">{fmtNum(reg[k].max_abs_err)}</td>
                    <td className="num">{fmtNum(reg[k].max_rel_err)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <KV rows={[
              ['Cases with bit-identical outputs', `${reg.bit_identical_cases} of ${reg.compared_cases}`],
              ['Cases that fail only after optimization', reg.new_failures.length ? reg.new_failures.join(', ') : 'none'],
            ]} />
            {reg.bit_identical_cases < reg.compared_cases && <Notice tone="warn">Some outputs changed. Rewrites such as reciprocal division or float precision change rounding; check the errors against your accuracy requirement before using the optimized code.</Notice>}
          </div>
        )
      )}
      {tab === 'measure' && (
        <div className="space-y-5">
          {b ? (
            <div>
              <h3 className="mb-1 text-[13.5px] font-medium">Execution time on {b.host}</h3>
              <table className="data">
                <thead><tr><th>Variant</th><th>Best of runs (ns per call)</th><th>Median (ns per call)</th><th>Iterations per run</th></tr></thead>
                <tbody>
                  {(['original', 'optimized'] as const).map((k) => (
                    <tr key={k}><td>{k}</td><td className="num">{b[k].best_ns?.toFixed(1) ?? b[k].error}</td><td className="num">{b[k].median_ns?.toFixed(1) ?? '-'}</td><td className="num">{b[k].iterations_per_rep ?? '-'}</td></tr>
                  ))}
                </tbody>
              </table>
              <p className="mt-1 text-[12.5px] text-ink-2">
                Measured in {b.comparison.rounds ?? 1} interleaved rounds. Median change {b.comparison.change_percent ?? '-'}%; the same code varies by {b.comparison.noise_percent ?? '-'}% between rounds.
                Verdict: <b>{b.comparison.verdict}</b>. A change is reported only when every round points the same way and it exceeds both that variation and 3%. {b.note}
              </p>
            </div>
          ) : <Empty>{r.options.length && diffFiles.length === 0 ? 'The rewrites did not change the code, so no timing comparison was made.' : 'No timing: no rewrites were selected or the benchmark did not run.'}</Empty>}
          {r.code_size && (
            <div>
              <h3 className="mb-1 text-[13.5px] font-medium">Code size, bytes (objects built with -Os)</h3>
              <table className="data">
                <thead><tr><th>Target</th><th>.text before</th><th>.text after</th><th>.rodata before</th><th>.rodata after</th><th>.bss before</th><th>.bss after</th></tr></thead>
                <tbody>
                  {Object.entries(r.code_size).map(([t, v]) => (
                    <tr key={t}>
                      <td>{t}</td>
                      <td className="num">{v.original.total?.text ?? 'error'}</td>
                      <td className={cx('num', delta(v.original.total?.text, v.optimized.total?.text))}>{v.optimized.total?.text ?? 'error'}</td>
                      <td className="num">{v.original.total?.rodata ?? '-'}</td>
                      <td className="num">{v.optimized.total?.rodata ?? '-'}</td>
                      <td className="num">{v.original.total?.bss ?? '-'}</td>
                      <td className="num">{v.optimized.total?.bss ?? '-'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {r.stack && (
            <div>
              <h3 className="mb-1 text-[13.5px] font-medium">Stack frame per function, bytes (from compiler assembly, -O2)</h3>
              <table className="data">
                <thead><tr><th>Target</th><th>Function</th><th>Before</th><th>After</th><th>Software double-precision calls</th></tr></thead>
                <tbody>
                  {Object.entries(r.stack).flatMap(([t, v]) =>
                    (v.original.functions ?? []).map((fo) => {
                      const fn = v.optimized.functions?.find((x) => x.function === fo.function)
                      return (
                        <tr key={t + fo.function}>
                          <td>{t}</td>
                          <td className="mono">{fo.function}</td>
                          <td className="num">{fo.frame_bytes}</td>
                          <td className={cx('num', delta(fo.frame_bytes, fn?.frame_bytes))}>{fn?.frame_bytes ?? '-'}</td>
                          <td className="num">{fo.softfloat_double_calls} before, {fn?.softfloat_double_calls ?? "-"} after</td>
                        </tr>
                      )
                    }),
                  )}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}
      {tab === 'diff' && (
        diffFiles.length === 0 ? <Empty>The optimized code is identical to the original.</Empty> : (
          <div className="space-y-2">
            <div className="flex gap-2">
              {diffFiles.map((n) => (
                <button key={n} onClick={() => setFile(n)} className={cx('mono rounded border px-2 py-0.5 text-[12.5px]', n === f ? 'border-accent bg-accent-soft text-accent' : 'border-line-strong')}>{n}</button>
              ))}
            </div>
            <div className="rounded border border-line">
              <div className="grid grid-cols-2 border-b border-line bg-panel text-[12.5px] text-ink-2"><span className="px-3 py-1">Original</span><span className="px-3 py-1">Optimized</span></div>
              <Suspense fallback={<Loading what="Loading diff" />}>
                <DiffFor run={run} file={f} />
              </Suspense>
            </div>
          </div>
        )
      )}
      {tab === 'ai' && <AINotes projectId={projectId} tasks={['optimization']} />}
    </div>
  )
}

function delta(a?: number, b?: number) {
  if (a == null || b == null || a === b) return ''
  return b < a ? 'text-pass' : 'text-fail'
}

function DiffFor({ run, file }: { run: OptimizationRun; file: string }) {
  const conv = useQuery({ queryKey: ['conversion', run.conversion_id], queryFn: () => api.conversion(run.conversion_id) })
  if (!conv.data) return <Loading />
  return <CodeDiff original={conv.data.files?.[file] ?? ''} modified={run.record?.optimized_files?.[file] ?? ''} height={600} />
}
