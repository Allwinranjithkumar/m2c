import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useMemo, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { api, apiHref, type CompileCheck, type Conversion } from '../api'
import { SourceEditor } from '../components/Editors'
import { JobPanel, useJob, useProject } from '../hooks'
import { Button, cx, Empty, ErrorText, Field, fmtBytes, fmtTime, inputCls, KV, Loading, Notice, PageHeader, Section, StatusBadge, Tabs } from '../ui'

const FIELDS: { key: string; label: string; options?: string[]; hint: string; type?: 'bool' | 'number' | 'text' }[] = [
  { key: 'c_standard', label: 'C standard', options: ['c99', 'c11'], hint: 'Passed to the compiler as -std.' },
  { key: 'real_type', label: 'MATLAB double maps to', options: ['double', 'float'], hint: 'float changes numerical results; validation tolerances switch to single precision.' },
  { key: 'index_type', label: 'Loop counter type', options: ['int32_t', 'int', 'int16_t'], hint: 'int16_t is rejected if any loop or array is too long for it.' },
  { key: 'local_arrays', label: 'Local arrays', options: ['stack', 'static'], hint: 'static lowers stack use but makes functions non-reentrant.' },
  { key: 'target_arch', label: 'Target architecture', options: ['host', 'cortex-m4', 'cortex-m0', 'riscv32'], hint: 'Cross targets are compile-only checks.' },
  { key: 'target_compiler', label: 'Compiler', options: ['clang', 'gcc'], hint: 'The bundled clang is used; gcc only if installed on the worker.' },
  { key: 'stack_budget_bytes', label: 'Stack budget (bytes)', type: 'number', hint: 'Memory constraint used for warnings.' },
  { key: 'function_prefix', label: 'Exported name prefix', type: 'text', hint: 'Optional, e.g. dsp_' },
  { key: 'bounds_checks', label: 'Index checks (MC_IDX, active with -DM2C_BOUNDS_CHECK)', type: 'bool', hint: '' },
  { key: 'trace_comments', label: 'MATLAB line comments in C', type: 'bool', hint: '' },
  { key: 'emit_validate', label: 'Generate input check function from validators', type: 'bool', hint: '' },
]

export default function CodeGen() {
  const id = Number(useParams().id)
  const qc = useQueryClient()
  const pq = useProject(id)
  const settings = useQuery({ queryKey: ['settings'], queryFn: api.settings })
  const list = useQuery({ queryKey: ['conversions', id], queryFn: () => api.conversions(id) })
  const [sel, setSel] = useState<number | null>(null)
  const [cfg, setCfg] = useState<Record<string, unknown> | null>(null)
  const [jobId, setJobId] = useState<number | null>(null)
  const convId = sel ?? list.data?.[0]?.id ?? null
  const cq = useQuery({ queryKey: ['conversion', convId], queryFn: () => api.conversion(convId!), enabled: !!convId })
  const job = useJob(jobId ?? (cq.data && (cq.data.status === 'queued' || cq.data.status === 'running') ? cq.data.job_id : null), [['conversions', id], ['conversion', convId]])

  useEffect(() => {
    if (!cfg && settings.data) setCfg({ ...settings.data.codegen, ...(list.data?.[0]?.config ?? {}) })
  }, [settings.data, list.data, cfg])

  const start = useMutation({
    mutationFn: () => {
      const c = { ...cfg }
      delete c.entry
      return api.convert(id, c)
    },
    onSuccess: (r) => {
      setJobId(r.job.id)
      setSel(r.conversion.id)
      qc.invalidateQueries({ queryKey: ['conversions', id] })
    },
  })

  return (
    <div className="space-y-5">
      <PageHeader title="Code generation" subtitle={pq.data?.name} />
      {pq.data && !pq.data.analysis && <Notice tone="warn">Run the analysis first. <Link className="text-accent hover:underline" to={`/app/p/${id}/analysis`}>Open analysis</Link></Notice>}
      {pq.data?.analysis?.status === 'not_convertible' && <Notice tone="fail">The latest analysis reports blocking errors, so conversion will be refused until they are fixed.</Notice>}

      <Section title="Settings" description="Defaults come from Settings; changes here apply to this conversion only.">
        {!cfg ? (
          <Loading />
        ) : (
          <div className="grid gap-x-6 gap-y-3 md:grid-cols-2 xl:grid-cols-4">
            {FIELDS.map((f) =>
              f.type === 'bool' ? (
                <label key={f.key} className="flex items-start gap-2 text-[13px] md:col-span-2">
                  <input type="checkbox" className="mt-1" checked={!!cfg[f.key]} onChange={(e) => setCfg({ ...cfg, [f.key]: e.target.checked })} />
                  <span>{f.label}</span>
                </label>
              ) : (
                <Field key={f.key} label={f.label} hint={f.hint}>
                  {f.options ? (
                    <select className={inputCls} value={String(cfg[f.key])} onChange={(e) => setCfg({ ...cfg, [f.key]: e.target.value })}>
                      {f.options.map((o) => <option key={o}>{o}</option>)}
                    </select>
                  ) : (
                    <input
                      className={inputCls}
                      type={f.type === 'number' ? 'number' : 'text'}
                      value={String(cfg[f.key] ?? '')}
                      onChange={(e) => setCfg({ ...cfg, [f.key]: f.type === 'number' ? Number(e.target.value) : e.target.value })}
                    />
                  )}
                </Field>
              ),
            )}
          </div>
        )}
        <div className="mt-4 flex items-center gap-3">
          <Button variant="primary" disabled={!cfg || start.isPending || (job.data && (job.data.status === 'queued' || job.data.status === 'running'))} onClick={() => start.mutate()}>
            Generate and compile
          </Button>
          <span className="text-[12.5px] text-ink-3">Generation and compilation run on the worker; the page updates when the job ends.</span>
        </div>
        <ErrorText error={start.error} />
      </Section>

      {job.data && (job.data.status !== 'succeeded' || jobId) && <JobPanel job={job.data} title="Conversion job" />}

      <Section
        title="Generated code"
        actions={
          list.data && list.data.length > 0 ? (
            <select className="h-8 rounded border border-line-strong px-2 text-[13px]" value={convId ?? ''} onChange={(e) => setSel(Number(e.target.value))}>
              {list.data.map((c) => <option key={c.id} value={c.id}>Conversion #{c.id}, {fmtTime(c.created_at)}, {c.status.replace('_', ' ')}</option>)}
            </select>
          ) : null
        }
      >
        {list.isLoading || (convId && cq.isLoading) ? <Loading /> : !cq.data ? <Empty>No conversion yet.</Empty> : <ConversionView c={cq.data} />}
      </Section>
    </div>
  )
}

function ConversionView({ c }: { c: Conversion }) {
  const names = useMemo(() => Object.keys(c.files ?? {}).sort((a, b) => (a.endsWith('.c') === b.endsWith('.c') ? a.localeCompare(b) : a.endsWith('.c') ? -1 : 1)), [c.files])
  const [file, setFile] = useState<string | null>(null)
  const [tab, setTab] = useState<'code' | 'build' | 'map' | 'memory' | 'decisions'>('code')
  const f = file && c.files?.[file] !== undefined ? file : names[0]
  if (c.status === 'queued' || c.status === 'running') return <Empty>Conversion #{c.id} is {c.status}.</Empty>
  if (c.status === 'failed')
    return (
      <div className="space-y-2">
        <StatusBadge status="failed" />
        <Notice tone="fail">
          {c.error?.message}
          {c.error?.file ? ` (${c.error.file}:${c.error.line})` : ''}
        </Notice>
        {c.error?.diagnostics?.map((d, i) => <div key={i} className="text-[13px]">{d.file}:{d.line} {d.message}</div>)}
      </div>
    )
  const host = c.compile?.host
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-x-6 gap-y-2 text-[13px]">
        <StatusBadge status={c.status} />
        <span>Host compile: {host ? (host.ok ? `ok, ${host.warnings.length} warning(s)` : 'failed') : '-'}</span>
        {Object.entries(c.compile?.targets ?? {}).map(([t, r]) => <span key={t}>{t}: {r.ok ? 'compiles' : 'failed'}</span>)}
        <span className="mono text-[12.5px]">{c.entry_signature}</span>
        <a className="ml-auto text-accent hover:underline" href={apiHref(`/api/conversions/${c.id}/download`)}>Download .c/.h (zip)</a>
      </div>
      <Tabs
        value={tab}
        onChange={setTab}
        tabs={[['code', 'Files'], ['build', 'Compiler output'], ['map', 'Function mapping'], ['memory', 'Memory'], ['decisions', `Conversion decisions (${c.decisions?.length ?? 0})`]]}
      />
      {tab === 'code' && (
        <div className="grid gap-3 lg:grid-cols-[220px_1fr]">
          <div className="self-start">
            {names.map((n) => (
              <button key={n} onClick={() => setFile(n)} className={cx('mono block w-full rounded px-2 py-1 text-left text-[12.5px]', n === f ? 'bg-accent-soft text-accent' : 'hover:bg-panel')}>
                {n}
                <span className="float-right text-ink-3">{(c.files?.[n] ?? '').split('\n').length}</span>
              </button>
            ))}
          </div>
          <div className="min-w-0 rounded border border-line">{f && <SourceEditor value={c.files?.[f] ?? ''} language="c" height={620} />}</div>
        </div>
      )}
      {tab === 'build' && (
        <div className="space-y-4">
          {host && <BuildResult r={host} title="Host" />}
          {Object.entries(c.compile?.targets ?? {}).map(([t, r]) => <BuildResult key={t} r={r} title={`${t} (compile-only)`} />)}
        </div>
      )}
      {tab === 'map' && (
        <table className="data">
          <thead><tr><th>MATLAB function</th><th>MATLAB lines</th><th>C function</th><th>C lines</th><th>Linkage</th><th>Signature</th></tr></thead>
          <tbody>
            {c.functions?.map((m) => (
              <tr key={m.c_function}>
                <td className="mono">{m.matlab_function}</td>
                <td className="mono text-[12.5px]">{m.matlab_file}:{m.matlab_lines[0]}-{m.matlab_lines[1]}</td>
                <td className="mono">{m.c_function}</td>
                <td className="mono text-[12.5px]">{m.c_file}:{m.c_lines[0]}-{m.c_lines[1]}</td>
                <td>{m.linkage}</td>
                <td className="mono text-[12px]">{m.signature}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {tab === 'memory' && c.memory && (
        <div className="space-y-3">
          <KV
            rows={[
              ['Dynamic allocation', c.memory.dynamic_allocation ? 'yes' : 'none'],
              ['Worst-case stack, declared locals', fmtBytes(c.memory.worst_case_stack_bytes_estimate)],
              ['Stack budget', `${fmtBytes(c.memory.stack_budget_bytes)} (${c.memory.within_budget ? 'within budget' : 'exceeded'})`],
              ['Static RAM', fmtBytes(c.memory.static_bytes)],
              ['Constant tables (ROM)', fmtBytes(c.memory.rom_bytes)],
            ]}
          />
          <p className="text-[12.5px] text-ink-3">{c.memory.note}</p>
          <table className="data">
            <thead><tr><th>C function</th><th>Stack (declared)</th><th>Static</th><th>ROM</th></tr></thead>
            <tbody>
              {c.functions?.map((m) => (
                <tr key={m.c_function}><td className="mono">{m.c_function}</td><td className="num">{m.memory.stack_bytes}</td><td className="num">{m.memory.static_bytes}</td><td className="num">{m.memory.rom_bytes}</td></tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {tab === 'decisions' && (
        c.decisions?.length ? (
          <table className="data">
            <thead><tr><th>Location</th><th>Kind</th><th>Decision</th></tr></thead>
            <tbody>{c.decisions.map((d, i) => <tr key={i}><td className="mono text-[12.5px] whitespace-nowrap">{d.file}:{d.line}</td><td className="text-ink-2">{d.kind}</td><td>{d.text}</td></tr>)}</tbody>
          </table>
        ) : <Empty>No special decisions were needed.</Empty>
      )}
    </div>
  )
}

function BuildResult({ r, title }: { r: CompileCheck; title: string }) {
  const diags = [...r.errors.map((d) => ({ ...d, level: 'error' })), ...r.warnings]
  return (
    <div>
      <div className="mb-1 flex items-center gap-3 text-[13px]">
        <span className="font-medium">{title}</span>
        <StatusBadge label={r.ok ? 'compiled' : 'failed'} tone={r.ok ? 'pass' : 'fail'} />
        <span className="text-ink-3">{r.compiler}, {r.seconds} s</span>
      </div>
      <pre className="overflow-auto rounded border border-line bg-panel px-2 py-1 text-[12px] text-ink-2">{r.command.join(' ')}</pre>
      {r.gate_violations.length > 0 && <Notice tone="fail" className="mt-2">Source gate: {r.gate_violations.map((g) => `${g.file}:${g.line} ${g.reason}`).join('; ')}</Notice>}
      {diags.length === 0 ? (
        <p className="mt-1 text-[13px] text-ink-2">No warnings or errors with -Wall -Wextra -pedantic.</p>
      ) : (
        <table className="data mt-2">
          <thead><tr><th>Level</th><th>Location</th><th>Message</th></tr></thead>
          <tbody>{diags.map((d, i) => <tr key={i}><td>{d.level}</td><td className="mono text-[12.5px]">{d.file}:{d.line}</td><td>{d.message}</td></tr>)}</tbody>
        </table>
      )}
    </div>
  )
}
