import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useMemo, useRef, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { api, DEMO, experimentReportUrl, type Experiment, type ReportFormat } from '../api'
import { JobPanel, useJob } from '../hooks'
import { Button, cx, Empty, ErrorText, Field, fmtBytes, fmtTime, inputCls, KV, Loading, Notice, PageHeader, Section, StatusBadge } from '../ui'

// ---------------------------------------------------------------- formatting
function ns(v: number | null | undefined) {
  if (v == null) return 'not measured'
  if (v >= 1e9) return `${(v / 1e9).toFixed(3)} s`
  if (v >= 1e6) return `${(v / 1e6).toFixed(3)} ms`
  if (v >= 1e3) return `${(v / 1e3).toFixed(3)} µs`
  return `${v.toFixed(1)} ns`
}
function num(v: number | null | undefined, d = 4) {
  if (v == null) return 'not measured'
  if (v === 0) return '0'
  const a = Math.abs(v)
  return a >= 1e5 || a < 1e-3 ? v.toExponential(d - 1) : String(Number(v.toPrecision(d)))
}

const FORMATS: [ReportFormat, string][] = [['pdf', 'PDF'], ['docx', 'DOCX'], ['json', 'JSON'], ['csv-tests', 'CSV tests'], ['csv-benchmarks', 'CSV benchmarks']]

// ---------------------------------------------------------------- list + new experiment
export default function ExperimentsPage() {
  const { id } = useParams()
  if (id) return <ExperimentDetail id={Number(id)} />
  return <ExperimentList />
}

function ExperimentList() {
  const q = useQuery({ queryKey: ['experiments'], queryFn: () => api.experiments(), refetchInterval: (qq) => (qq.state.data?.some((e) => e.status === 'queued' || e.status === 'running') ? 2000 : false) })
  const nav = useNavigate()
  return (
    <div className="space-y-6">
      <PageHeader
        title="Engineering reports"
        subtitle="Experiments measure one conversion end to end (original MATLAB run, validation, benchmarks, optimization, quality checks) and produce versioned reports from the stored results."
      />
      <Section title="Experiments">
        {q.isLoading ? <Loading /> : q.error ? <ErrorText error={q.error} /> : !q.data?.length ? (
          <Empty>No experiments yet. Start one below from a project with a converted and validated entry function.</Empty>
        ) : (
          <div className="overflow-auto">
            <table className="data">
              <thead><tr><th>#</th><th>Experiment</th><th>Project</th><th>Status</th><th>Validation</th><th>MATLAB / C (median)</th><th>Optimization</th><th>Reports</th><th>Created</th></tr></thead>
              <tbody>
                {q.data.map((e) => (
                  <tr key={e.id} className="clickable" onClick={() => nav(`/app/experiments/${e.id}`)}>
                    <td className="num">{e.id}</td>
                    <td className="font-medium">{e.title}</td>
                    <td>{e.project}</td>
                    <td><StatusBadge status={e.status} /></td>
                    <td>{e.brief?.validation_status ? <span className="flex items-center gap-2"><StatusBadge status={e.brief.validation_status} /><span className="num text-[12px]">{e.brief.passed}/{e.brief.cases}</span></span> : '-'}</td>
                    <td className="num">{e.brief?.speedup_median != null ? `${e.brief.speedup_median.toFixed(1)}×` : '-'}</td>
                    <td>{e.brief?.optimization_verdict ?? '-'}</td>
                    <td className="num">{e.reports.length ? `v${e.reports[0].version}` : 'none'}</td>
                    <td className="text-ink-2">{fmtTime(e.created_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Section>
      <NewExperiment />
    </div>
  )
}

function NewExperiment() {
  const qc = useQueryClient()
  const nav = useNavigate()
  const projects = useQuery({ queryKey: ['projects'], queryFn: api.projects })
  const [pid, setPid] = useState<number | null>(null)
  const convs = useQuery({ queryKey: ['conversions', pid], queryFn: () => api.conversions(pid!), enabled: !!pid })
  const vals = useQuery({ queryKey: ['validations', pid], queryFn: () => api.validations(pid!), enabled: !!pid })
  const opts = useQuery({ queryKey: ['optimizations', pid], queryFn: () => api.optimizations(pid!), enabled: !!pid })
  const analysis = useQuery({ queryKey: ['analysis', pid], queryFn: () => api.analysis(pid!), enabled: !!pid })
  const [cid, setCid] = useState<number | null>(null)
  const [vid, setVid] = useState<number | null>(null)
  const [oid, setOid] = useState<number | null>(null)
  const [driver, setDriver] = useState('')
  const [bench, setBench] = useState<number | null>(null)
  const [title, setTitle] = useState('')
  const [jobId, setJobId] = useState<number | null>(null)
  const job = useJob(jobId, [['experiments']])

  const okConvs = (convs.data ?? []).filter((c) => c.status === 'generated')
  const conv = cid ?? okConvs[0]?.id ?? null
  const runVals = (vals.data ?? []).filter((v) => v.conversion_id === conv && v.summary)
  const val = runVals.find((v) => v.id === vid) ?? runVals[0]
  const runOpts = (opts.data ?? []).filter((o) => o.conversion_id === conv && o.status === 'completed' && o.options.length)
  const opt = oid === -1 ? null : runOpts.find((o) => o.id === oid) ?? runOpts[0] ?? null
  const suite = useQuery({ queryKey: ['suite', val?.suite_id], queryFn: () => api.suite(val!.suite_id!), enabled: !!val?.suite_id })
  const scripts = (analysis.data?.report?.files ?? []).filter((f) => f.is_script).map((f) => f.name.replace(/\.m$/, ''))
  const cases = suite.data?.cases ?? []
  const benchCase = bench ?? cases[0]?.case_no ?? null

  const start = useMutation({
    mutationFn: () => api.startExperiment(pid!, { title: title.trim() || `${projects.data?.find((p) => p.id === pid)?.name}: conversion #${conv}`, conversion_id: conv!, validation_id: val!.id, optimization_id: opt?.id ?? null, driver_script: driver || null, bench_case_id: benchCase! }),
    onSuccess: (r) => {
      setJobId(r.job.id)
      qc.invalidateQueries({ queryKey: ['experiments'] })
    },
  })
  useEffect(() => {
    if (job.data?.status === 'succeeded' && start.data) nav(`/app/experiments/${start.data.experiment.id}`)
  }, [job.data?.status, start.data, nav])

  return (
    <Section title="New experiment" description="Uses stored platform records: a conversion, a finished validation run of it and, optionally, an optimization run. The experiment adds the original MATLAB run, MATLAB and C timings on one test case, error metrics and quality checks.">
      <div className="grid gap-4 md:grid-cols-3">
        <Field label="Project">
          <select className={inputCls} value={pid ?? ''} onChange={(e) => { setPid(e.target.value ? Number(e.target.value) : null); setCid(null); setVid(null); setOid(null); setBench(null); setDriver('') }}>
            <option value="">Select a project…</option>
            {projects.data?.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
          </select>
        </Field>
        <Field label="Conversion">
          <select className={inputCls} value={conv ?? ''} disabled={!pid} onChange={(e) => { setCid(Number(e.target.value)); setVid(null); setOid(null) }}>
            {okConvs.length === 0 && <option value="">no generated conversion</option>}
            {okConvs.map((c) => <option key={c.id} value={c.id}>#{c.id}, {fmtTime(c.created_at)}</option>)}
          </select>
        </Field>
        <Field label="Validation run">
          <select className={inputCls} value={val?.id ?? ''} disabled={!runVals.length} onChange={(e) => { setVid(Number(e.target.value)); setBench(null) }}>
            {runVals.length === 0 && <option value="">no finished run of this conversion</option>}
            {runVals.map((v) => <option key={v.id} value={v.id}>#{v.id}: {v.status.replace(/_/g, ' ')} ({v.summary?.passed}/{v.summary?.cases}, {v.reference_engine})</option>)}
          </select>
        </Field>
        <Field label="Optimization run">
          <select className={inputCls} value={opt?.id ?? -1} disabled={!pid} onChange={(e) => setOid(Number(e.target.value))}>
            <option value={-1}>none</option>
            {runOpts.map((o) => <option key={o.id} value={o.id}>#{o.id}: {o.options.join(', ')}</option>)}
          </select>
        </Field>
        <Field label="Original driver script" hint="Run unmodified in MATLAB, warm-up plus timed runs. Only if no project file has forbidden calls.">
          <select className={inputCls} value={driver} disabled={!pid} onChange={(e) => setDriver(e.target.value)}>
            <option value="">none</option>
            {scripts.map((s) => <option key={s}>{s}</option>)}
          </select>
        </Field>
        <Field label="Benchmark case" hint="MATLAB, generated C and optimized C are timed on these inputs.">
          <select className={inputCls} value={benchCase ?? ''} disabled={!cases.length} onChange={(e) => setBench(Number(e.target.value))}>
            {cases.map((c) => <option key={c.id} value={c.case_no}>{c.case_no}: {c.category}, {c.description.slice(0, 60)}</option>)}
          </select>
        </Field>
        <div className="md:col-span-3">
          <Field label="Title">
            <input className={inputCls} value={title} maxLength={200} placeholder="Defaults to the project name and conversion" onChange={(e) => setTitle(e.target.value)} />
          </Field>
        </div>
      </div>
      <div className="mt-3 flex items-center gap-3">
        <Button variant="primary" disabled={!pid || !conv || !val || !benchCase || start.isPending || (!!jobId && job.data?.status !== 'failed')} onClick={() => start.mutate()}>Start experiment</Button>
        <span className="text-[12.5px] text-ink-3">MATLAB starts once (about 40 s); the C benchmarks run five interleaved rounds.</span>
      </div>
      <ErrorText error={start.error} />
      {job.data && <div className="mt-3"><JobPanel job={job.data} title="Experiment job" /></div>}
    </Section>
  )
}

// ---------------------------------------------------------------- detail
function ExperimentDetail({ id }: { id: number }) {
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['experiment', id], queryFn: () => api.experiment(id), refetchInterval: (qq) => (qq.state.data && ['queued', 'running'].includes(qq.state.data.status) ? 2000 : false) })
  const [rid, setRid] = useState<number | null>(null)
  const [note, setNote] = useState('')
  const make = useMutation({
    mutationFn: () => api.createExperimentReport(id, note),
    onSuccess: (r) => {
      setRid(r.id)
      setNote('')
      qc.invalidateQueries({ queryKey: ['experiment', id] })
      qc.invalidateQueries({ queryKey: ['experiments'] })
    },
  })
  if (q.isLoading) return <Loading />
  if (q.error) return <ErrorText error={q.error} />
  const e = q.data!
  // The hosted demo records only the newest report version of each experiment (demo_snapshot.py), so older
  // versions are listed for the record but have no files to open there.
  const recorded = (id: number) => !DEMO || id === e.reports[0]?.id
  const report = e.reports.find((r) => r.id === rid && recorded(r.id)) ?? e.reports[0]
  return (
    <div className="space-y-6">
      <PageHeader
        title={e.title}
        subtitle={<>Experiment #{e.id} on <Link className="text-accent hover:underline" to={`/app/p/${e.project_id}`}>{e.project}</Link>, {fmtTime(e.created_at)}</>}
        actions={<Link to="/app/experiments" className="text-[13px] text-accent hover:underline">All experiments</Link>}
      />
      {e.status !== 'completed' ? (
        <Notice tone={e.status === 'failed' ? 'fail' : 'info'}>Experiment status: {e.status}. {e.status === 'failed' ? 'See the job log on the project for the reason.' : 'Results appear when the job finishes.'}</Notice>
      ) : (
        <Results e={e} />
      )}
      {e.status === 'completed' && (
        <Section
          title="Report"
          description={DEMO
            ? 'Each version is rendered from the stored experiment record and kept. This hosted demo includes the files of the newest version only; earlier versions are listed so the history stays visible.'
            : 'Each version is rendered from the stored experiment record and kept, so earlier versions stay available exactly as they were exported.'}
          actions={
            <div className="flex items-center gap-2">
              <input className={cx(inputCls, 'w-56')} placeholder="Note for this version" value={note} maxLength={200} onChange={(ev) => setNote(ev.target.value)} />
              <Button variant="primary" disabled={make.isPending} onClick={() => make.mutate()}>{make.isPending ? 'Rendering…' : 'Generate new version'}</Button>
            </div>
          }
        >
          <ErrorText error={make.error} />
          {!report ? <Empty>No report yet.</Empty> : (
            <>
              <table className="data mb-4">
                <thead><tr><th>Version</th><th>Created</th><th>Note</th><th>Record hash</th><th>Export</th></tr></thead>
                <tbody>
                  {e.reports.map((r) => (
                    <tr key={r.id} className={cx(recorded(r.id) && 'clickable', r.id === report.id && 'selected')}
                      onClick={() => recorded(r.id) && setRid(r.id)}>
                      <td className="num">v{r.version}</td>
                      <td className="text-ink-2">{fmtTime(r.created_at)}</td>
                      <td>{r.note || '-'}</td>
                      <td className="mono text-[12px] text-ink-3">{r.record_sha256.slice(0, 12)}</td>
                      <td onClick={(ev) => ev.stopPropagation()}>
                        <div className="flex flex-wrap gap-x-3 gap-y-1 text-[12.5px]">
                          {recorded(r.id)
                            ? FORMATS.map(([f, l]) => <a key={f} className="text-accent hover:underline" href={experimentReportUrl(r.id, f, true)}>{l}</a>)
                            : <span className="text-ink-3">Not included in the demo</span>}
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <ReportPreview rid={report.id} />
            </>
          )}
        </Section>
      )}
    </div>
  )
}

function Results({ e }: { e: Experiment }) {
  const r = e.record
  const va = r.validation
  const vs = va.summary ?? {}
  const vm = va.metrics ?? {}
  const b = r.benchmarks ?? {}
  const host = r.conversion?.compile?.host ?? {}
  const o = r.optimization
  const orun = r.original_run ?? {}
  const sp = b.speedup_matlab_over_c
  const imp = b.optimization_improvement_percent
  const ocmp = o?.stored_benchmark?.comparison
  // the generated/optimized pair is measured twice: by the optimization run and again by the experiment
  const verdicts = [ocmp && `${ocmp.verdict} in optimization run #${o.id} (${ocmp.change_percent} %)`, b.c_vs_opt && `${b.c_vs_opt.verdict} in this experiment's re-measurement (${b.c_vs_opt.change_percent} %)`].filter(Boolean).join('; ')
  const benchRows: [string, string, Record<string, number> | undefined][] = [
    ['MATLAB (original)', 'matlab', b.matlab?.per_call_ns],
    ['Generated C', 'c', b.c?.per_call_ns],
    ['Optimized C', 'c_opt', b.c_opt?.per_call_ns],
  ]
  return (
    <>
      <Section title="Status">
        <table className="data">
          <tbody>
            <tr><td className="w-48 text-ink-2">Source</td><td>{r.project?.source_info ? <a className="text-accent hover:underline" href={r.project.source_info.url} target="_blank" rel="noreferrer">{r.project.source_info.url}</a> : r.project?.name} {r.project?.source_info?.commit && <span className="mono text-[12px] text-ink-3">at {r.project.source_info.commit.slice(0, 12)}, {r.project.source_info.license_spdx}</span>}</td></tr>
            <tr><td className="text-ink-2">Original MATLAB run</td><td>{orun.output ? <>driver <span className="mono">{orun.driver}</span> printed <span className="mono">{JSON.stringify(orun.output.trim())}</span>; median {num(orun.timed_runs_stats?.median)} s over {orun.timed_runs_stats?.n} runs</> : orun.error ?? 'not run'}</td></tr>
            <tr><td className="text-ink-2">Conversion</td><td>#{r.conversion.id}: {Object.keys(r.conversion.files ?? {}).length} files generated for <span className="mono">{r.project.entry}</span></td></tr>
            <tr><td className="text-ink-2">Compilation</td><td><StatusBadge status={host.ok ? 'succeeded' : 'failed'} label={host.ok ? 'Compiled' : 'Failed'} /> <span className="ml-2">{(host.warnings ?? []).length} warnings ({r.quality?.strict_compile?.warnings} with strict flags); static analyzer {r.quality?.static_analysis?.canary_detected ? `${(r.quality.static_analysis.findings ?? []).length} findings` : 'not verified'}</span></td></tr>
            <tr><td className="text-ink-2">Validation</td><td><span className="inline-flex items-center gap-2"><StatusBadge status={vs.status} /> {vs.passed}/{vs.cases} cases passed against {va.reference?.engine === 'matlab' ? 'MATLAB' : va.reference?.engine} {va.reference?.version}</span></td></tr>
            <tr><td className="text-ink-2">Optimization</td><td>{o ? <>{o.options.join(', ')}: regression {o.regression_passed ? 'passed' : 'new failures'}, {o.regression?.bit_identical_cases}/{o.regression?.compared_cases} outputs bit-identical; timing: {verdicts || 'not measured'}</> : 'not part of this experiment'}</td></tr>
          </tbody>
        </table>
      </Section>
      <div className="grid gap-6 xl:grid-cols-2">
        <Section title="Numerical validation">
          <KV rows={[
            ['Values compared', `${vm.elements_compared} (${vm.nonfinite_elements} non-finite)`],
            ['MAE', num(vm.mae)],
            ['RMSE', num(vm.rmse)],
            ['Max absolute error', `${num(vm.max_abs)} (case ${vm.max_abs_case})`],
            ['Max relative error', `${num(vm.max_rel)} (case ${vm.max_rel_case})`],
            ['Tolerance', `abs ${va.tolerance?.abs_tol}, rel ${va.tolerance?.rel_tol}`],
            ['Optimized C, max abs error', o?.metrics ? num(o.metrics.max_abs) : '-'],
          ]} />
        </Section>
        <Section title="Benchmarks" description={`Case ${b.case_id}: MATLAB and C timed in alternating rounds in one session; time per call of the entry function.`}>
          <table className="data">
            <thead><tr><th>Implementation</th><th>Min</th><th>Median</th><th>Max</th><th>CV</th></tr></thead>
            <tbody>
              {benchRows.map(([l, k, st]) => (
                <tr key={k}><td>{l}</td><td className="num">{ns(st?.min)}</td><td className="num">{ns(st?.median)}</td><td className="num">{ns(st?.max)}</td><td className="num">{st?.cv_percent != null ? `${st.cv_percent.toFixed(1)} %` : '-'}</td></tr>
              ))}
            </tbody>
          </table>
          <div className="mt-2 text-[13px] text-ink-2">
            {sp ? <>MATLAB time / generated C time, per round: median {sp.median.toFixed(2)}× (range {sp.min_round.toFixed(2)}–{sp.max_round.toFixed(2)}); generated C faster in {sp.rounds_favouring} of {sp.rounds} rounds. </> : null}
            {imp ? <>Optimized C {Math.abs(imp.median).toFixed(1)} % {imp.median >= 0 ? 'less' : 'more'} time than generated C (median per round, faster in {imp.rounds_favouring} of {imp.rounds}); C-only rule: {verdicts}. </> : null}
            C process peak {fmtBytes(r.memory?.c_benchmark_process_peak_bytes)}. Host timings only; not measured on a target.
          </div>
        </Section>
      </div>
    </>
  )
}

function ReportPreview({ rid }: { rid: number }) {
  const meta = useQuery({ queryKey: ['xreport', rid], queryFn: () => api.experimentReport(rid) })
  const html = useQuery({
    queryKey: ['xreportHtml', rid],
    queryFn: async () => {
      const r = await fetch(experimentReportUrl(rid, 'html'))
      if (!r.ok) throw new Error(`report could not be loaded (HTTP ${r.status})`)
      return r.text()
    },
  })
  const frame = useRef<HTMLIFrameElement>(null)
  const sections = useMemo(() => meta.data?.sections ?? [], [meta.data])
  // The frame has no script permission; same-origin access lets this page scroll it to a section.
  const go = (anchor: string) => frame.current?.contentDocument?.getElementById(anchor)?.scrollIntoView({ block: 'start' })
  return (
    <div className="grid gap-4 lg:grid-cols-[240px_1fr]">
      <nav className="self-start rounded border border-line p-2 text-[13px] lg:sticky lg:top-2">
        <div className="px-1.5 pb-1 font-medium text-ink-2">Sections</div>
        {sections.map((s) => (
          <button key={s.anchor} onClick={() => go(s.anchor)} className="block w-full rounded px-1.5 py-1 text-left hover:bg-panel-2">{s.title}</button>
        ))}
      </nav>
      <div className="min-w-0 rounded border border-line">
        {html.isLoading ? <Loading what="Loading report" /> : html.error ? <div className="p-3"><ErrorText error={html.error} /></div> : (
          <iframe ref={frame} title="engineering report preview" sandbox="allow-same-origin" className="h-[80vh] w-full bg-white" srcDoc={html.data} />
        )}
      </div>
    </div>
  )
}
