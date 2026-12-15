import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Fragment, useEffect, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { api, type CaseResult, type ValidationRun } from '../api'
import { JobPanel, useEnvironment, useJob, useProject } from '../hooks'
import { Button, cx, Empty, ErrorText, Field, fmtNum, fmtTime, fmtVals, inputCls, KV, Loading, Notice, PageHeader, Section, StatusBadge } from '../ui'

const STATUS_TEXT: Record<string, string> = {
  validated: 'Every case was executed and matched the reference within tolerance.',
  partially_validated: 'Some cases matched the reference; others failed or could not be compared.',
  not_validated: 'No case matched the reference.',
  executed_not_validated: 'The C code ran on every case, but there were no reference outputs to compare against.',
  compiled: 'The code compiled but was not executed.',
  not_compiled: 'The validation harness did not compile.',
}

export default function ValidationPage() {
  const id = Number(useParams().id)
  const qc = useQueryClient()
  const pq = useProject(id)
  const env = useEnvironment()
  const settings = useQuery({ queryKey: ['settings'], queryFn: api.settings })
  const convs = useQuery({ queryKey: ['conversions', id], queryFn: () => api.conversions(id) })
  const suites = useQuery({ queryKey: ['suites', id], queryFn: () => api.suites(id) })
  const runs = useQuery({ queryKey: ['validations', id], queryFn: () => api.validations(id) })
  const [convId, setConvId] = useState<number | null>(null)
  const [suiteId, setSuiteId] = useState<number | null>(null)
  const [engine, setEngine] = useState<string | null>(null)
  const [tol, setTol] = useState<{ abs_tol: string; rel_tol: string; rel_mode: string } | null>(null)
  const [jobId, setJobId] = useState<number | null>(null)
  const [runSel, setRunSel] = useState<number | null>(null)

  const usable = convs.data?.filter((c) => c.status === 'generated' || c.status === 'compile_failed') ?? []
  const cid = convId ?? usable[0]?.id ?? null
  useEffect(() => {
    if (settings.data && !tol) {
      const v = settings.data.validation
      setTol({ abs_tol: String(v.abs_tol), rel_tol: String(v.rel_tol), rel_mode: v.rel_mode })
      setEngine(v.reference_engine)
    }
  }, [settings.data, tol])

  const activeRun = runs.data?.find((r) => r.status === 'queued' || r.status === 'running')
  const job = useJob(jobId ?? activeRun?.job_id, [['validations', id], ['validation']])
  const start = useMutation({
    mutationFn: () =>
      api.validate(cid!, {
        suite_id: suiteId ?? undefined,
        reference_engine: engine ?? undefined,
        tolerance: tol ? { abs_tol: Number(tol.abs_tol), rel_tol: Number(tol.rel_tol), rel_mode: tol.rel_mode } : undefined,
      }),
    onSuccess: (r) => {
      setJobId(r.job.id)
      setRunSel(r.validation.id)
      qc.invalidateQueries({ queryKey: ['validations', id] })
      qc.invalidateQueries({ queryKey: ['suites', id] })
    },
  })
  const rid = runSel ?? runs.data?.[0]?.id ?? null
  const rq = useQuery({ queryKey: ['validation', rid], queryFn: () => api.validation(rid!), enabled: !!rid })
  const busy = !!job.data && (job.data.status === 'queued' || job.data.status === 'running')
  const e = env.data
  const engineOk = engine === 'none' || (engine === 'matlab' ? e?.matlab.available : e?.octave.available)

  return (
    <div className="space-y-5">
      <PageHeader title="Validation" subtitle={pq.data?.name} />
      <Section title="Run validation" description="The generated C and the original MATLAB run on the same test inputs; outputs are compared case by case.">
        {usable.length === 0 ? (
          <Empty>No generated code to validate. <Link className="text-accent hover:underline" to={`/app/p/${id}/code`}>Generate code</Link> first.</Empty>
        ) : (
          <>
            <div className="grid gap-x-5 gap-y-3 md:grid-cols-3 xl:grid-cols-6">
              <Field label="Conversion">
                <select className={inputCls} value={cid ?? ''} onChange={(ev) => setConvId(Number(ev.target.value))}>
                  {usable.map((c) => <option key={c.id} value={c.id}>#{c.id} ({String(c.config.real_type)}, {fmtTime(c.created_at)})</option>)}
                </select>
              </Field>
              <Field label="Test suite" hint={suites.data?.length ? undefined : 'A suite is generated automatically.'}>
                <select className={inputCls} value={suiteId ?? ''} onChange={(ev) => setSuiteId(ev.target.value ? Number(ev.target.value) : null)}>
                  <option value="">Latest suite</option>
                  {suites.data?.map((s) => <option key={s.id} value={s.id}>#{s.id} {s.name} ({s.case_count} cases)</option>)}
                </select>
              </Field>
              <Field label="Reference">
                <select className={inputCls} value={engine ?? ''} onChange={(ev) => setEngine(ev.target.value)}>
                  <option value="matlab">MATLAB {!e ? '(checking)' : e.matlab.available ? e.matlab.version : '(not available)'}</option>
                  <option value="octave">GNU Octave {!e ? '(checking)' : e.octave.available ? e.octave.version : '(not installed)'}</option>
                  <option value="none">None (execute C only)</option>
                </select>
              </Field>
              <Field label="Absolute tolerance">
                <input className={cx(inputCls, 'num')} value={tol?.abs_tol ?? ''} onChange={(ev) => setTol({ ...tol!, abs_tol: ev.target.value })} />
              </Field>
              <Field label="Relative tolerance">
                <input className={cx(inputCls, 'num')} value={tol?.rel_tol ?? ''} onChange={(ev) => setTol({ ...tol!, rel_tol: ev.target.value })} />
              </Field>
              <Field label="Relative error basis">
                <select className={inputCls} value={tol?.rel_mode ?? 'element'} onChange={(ev) => setTol({ ...tol!, rel_mode: ev.target.value })}>
                  <option value="element">per element</option>
                  <option value="max">largest reference magnitude</option>
                </select>
              </Field>
            </div>
            <p className="mt-2 text-[12.5px] text-ink-3">
              A case passes when |C - reference| &le; abs + rel &times; |reference| for every element; integer and logical outputs must match exactly. For float conversions the single-precision tolerances from Settings apply.
            </p>
            {engine === 'octave' && <Notice tone="warn" className="mt-2">Octave is a different implementation from MATLAB. Agreement with Octave is reported as such and is not MATLAB validation.</Notice>}
            {engine === 'matlab' && e?.matlab.available && <p className="mt-1 text-[12.5px] text-ink-3">MATLAB takes about 40 s to start. Reference outputs are cached per source and case set, so repeat runs are faster.</p>}
            {e && !engineOk && <Notice tone="warn" className="mt-2">The selected reference is not available on the worker. The run will execute the C code and report the cases as not validated.</Notice>}
            <div className="mt-3">
              <Button variant="primary" disabled={!cid || busy || start.isPending} onClick={() => start.mutate()}>Run validation</Button>
            </div>
            <ErrorText error={start.error} />
          </>
        )}
      </Section>

      {job.data && (busy || jobId) && <JobPanel job={job.data} title="Validation job" />}

      <Section
        title="Results"
        actions={
          runs.data && runs.data.length > 0 ? (
            <select className="h-8 rounded border border-line-strong px-2 text-[13px]" value={rid ?? ''} onChange={(ev) => setRunSel(Number(ev.target.value))}>
              {runs.data.map((r) => <option key={r.id} value={r.id}>Run #{r.id}: {r.status.replace(/_/g, ' ')} ({fmtTime(r.created_at)})</option>)}
            </select>
          ) : null
        }
      >
        {runs.isLoading || rq.isLoading ? <Loading /> : !rq.data ? <Empty>No validation runs yet.</Empty> : <RunView run={rq.data} />}
      </Section>
    </div>
  )
}

function RunView({ run }: { run: ValidationRun }) {
  const [filter, setFilter] = useState<'all' | 'fail' | 'pass' | 'not_validated'>('all')
  const [open, setOpen] = useState<number | null>(null)
  const rec = run.record
  const s = run.summary
  if (!rec || !s) return <Empty>Run #{run.id} is {run.status}.</Empty>
  const cases = rec.cases.filter((c) => filter === 'all' || c.status === filter)
  const ref = rec.reference
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-3">
        <StatusBadge status={s.status} />
        <span className="text-[13px] text-ink-2">{STATUS_TEXT[s.status]}</span>
      </div>
      <div className="grid gap-6 lg:grid-cols-2">
        <KV
          rows={[
            ['Cases', <span className="num">{s.cases}</span>],
            ['Passed / failed / not compared', <span className="num">{s.passed} / {s.failed} / {s.not_validated}</span>],
            ['Largest absolute error', <span className="num">{fmtNum(s.max_abs_err)}{s.max_abs_err_case != null && <span className="text-ink-3"> (case {s.max_abs_err_case}; scales with the output magnitude)</span>}</span>],
            ['Largest relative error', <span className="num">{fmtNum(s.max_rel_err)}{s.max_rel_err_case != null && <span className="text-ink-3"> (case {s.max_rel_err_case})</span>}</span>],
            ['Largest relative error, passing cases', <span className="num">{fmtNum(s.max_rel_err_passed ?? null)}</span>],
            ['Tolerance', <span className="num">abs {String(rec.tolerance.abs_tol)}, rel {String(rec.tolerance.rel_tol)} ({String(rec.tolerance.rel_mode)})</span>],
          ]}
        />
        <KV
          rows={[
            ['Reference', ref.available ? `${ref.engine} ${ref.version ?? ''}${ref.cached ? ' (cached results)' : ''}` : `${ref.engine}: not available`],
            ['Reference problem', ref.error ?? null],
            ['Test suite', `#${rec.suite?.id} ${rec.suite?.name}`],
            ['Harness build', rec.harness?.ok ? 'compiled with bounds checks on' : 'failed'],
            ['Duration', `${rec.seconds} s`],
          ]}
        />
      </div>
      {Object.keys(s.failures_by_class).length > 0 && (
        <div className="text-[13px]">
          Failure classes:{' '}
          {Object.entries(s.failures_by_class).map(([k, n]) => <span key={k} className="mono mr-3 text-[12.5px]">{k} &times; {n}</span>)}
        </div>
      )}
      <div className="flex items-center gap-2 text-[13px]">
        Show
        {(['all', 'fail', 'pass', 'not_validated'] as const).map((f) => (
          <button key={f} onClick={() => setFilter(f)} className={cx('rounded border px-2 py-0.5', filter === f ? 'border-accent bg-accent-soft text-accent' : 'border-line-strong text-ink-2')}>
            {f === 'not_validated' ? 'not compared' : f} ({f === 'all' ? rec.cases.length : rec.cases.filter((c) => c.status === f).length})
          </button>
        ))}
      </div>
      <div className="max-h-[640px] overflow-auto rounded border border-line">
        <table className="data">
          <thead>
            <tr><th>Case</th><th>Category</th><th>Inputs</th><th>MATLAB output</th><th>C output</th><th>Abs error</th><th>Rel error</th><th>Tolerance</th><th>Result</th></tr>
          </thead>
          <tbody>
            {cases.map((c) => (
              <Fragment key={c.id}>
                <tr className={cx('clickable', open === c.id && 'selected')} onClick={() => setOpen(open === c.id ? null : c.id)}>
                  <td className="num">{c.id}</td>
                  <td className="text-ink-2">{c.category}</td>
                  <td className="mono max-w-[16rem] truncate text-[12px]">{Object.entries(c.inputs).map(([k, v]) => `${k}=${fmtVals(v, 3)}`).join('; ')}</td>
                  <td className="mono max-w-[14rem] truncate text-[12px]">{c.outputs.map((o) => fmtVals(o.ref, 3)).join('; ') || (c.ref_status ?? '-')}</td>
                  <td className="mono max-w-[14rem] truncate text-[12px]">{c.outputs.map((o) => fmtVals(o.c, 3)).join('; ') || (c.c_status ?? '-')}</td>
                  <td className="num">{fmtNum(c.max_abs_err ?? null, 3)}</td>
                  <td className="num">{fmtNum(c.max_rel_err ?? null, 3)}</td>
                  <td className="num text-[12px]">{tolText(c)}</td>
                  <td>
                    <StatusBadge status={c.status === 'not_validated' ? undefined : c.status} label={c.status === 'not_validated' ? 'Not compared' : undefined} tone={c.status === 'not_validated' ? 'neutral' : undefined} />
                    {c.classification && c.status !== 'pass' && <div className="mono mt-0.5 text-[11px] text-ink-3">{c.classification}</div>}
                  </td>
                </tr>
                {open === c.id && (
                  <tr>
                    <td colSpan={9} className="bg-panel">
                      <CaseDetail c={c} />
                    </td>
                  </tr>
                )}
              </Fragment>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  )
}

function tolText(c: CaseResult) {
  const t = c.outputs.map((o) => (o as { tolerance?: { abs: number; rel: number } }).tolerance).filter(Boolean) as { abs: number; rel: number }[]
  if (!t.length) return '-'
  const u = [...new Set(t.map((x) => (x.abs === 0 && x.rel === 0 ? 'exact' : `${x.abs} / ${x.rel}`)))]
  return u.join('; ')
}

function CaseDetail({ c }: { c: CaseResult }) {
  return (
    <div className="space-y-2 py-1 text-[12.5px]">
      <div><span className="text-ink-2">Description:</span> {c.description}</div>
      {c.explanation && <div><span className="text-ink-2">Explanation:</span> {c.explanation}</div>}
      <div><span className="text-ink-2">Expected behaviour:</span> {c.expect === 'reject' ? 'input should be rejected by the validators' : 'outputs compared'}; MATLAB status {c.ref_status ?? '-'}, C status {c.c_status ?? '-'}</div>
      <table className="data bg-white">
        <thead><tr><th>Input</th><th>Values (column-major)</th></tr></thead>
        <tbody>{Object.entries(c.inputs).map(([k, v]) => <tr key={k}><td className="mono">{k}</td><td className="mono text-[12px] break-all">{fmtVals(v, 64)}</td></tr>)}</tbody>
      </table>
      {c.outputs.length > 0 && (
        <table className="data bg-white">
          <thead><tr><th>Output</th><th>MATLAB</th><th>C</th><th>Max abs</th><th>Max rel</th><th>Worst element</th></tr></thead>
          <tbody>
            {c.outputs.map((o) => (
              <tr key={o.name}>
                <td className="mono">{o.name} <span className="text-ink-3">{o.class}</span></td>
                <td className="mono text-[12px] break-all">{fmtVals(o.ref, 32)}</td>
                <td className="mono text-[12px] break-all">{fmtVals(o.c, 32)}</td>
                <td className="num">{fmtNum(o.max_abs_err ?? null, 3)}</td>
                <td className="num">{fmtNum(o.max_rel_err ?? null, 3)}</td>
                <td className="num">{o.worst_index ?? '-'}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  )
}
