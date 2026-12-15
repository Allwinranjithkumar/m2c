import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import { api, type Settings } from '../api'
import { useEnvironment } from '../hooks'
import { Button, cx, ErrorText, Field, inputCls, Loading, Notice, PageHeader, Section } from '../ui'

export default function SettingsPage() {
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['settings'], queryFn: api.settings })
  const env = useEnvironment()
  const [s, setS] = useState<Settings | null>(null)
  const [saved, setSaved] = useState(false)
  useEffect(() => {
    if (q.data && !s) setS(q.data)
  }, [q.data, s])
  const save = useMutation({
    mutationFn: () => api.putSettings(s!),
    onSuccess: (d) => {
      setS(d)
      setSaved(true)
      qc.setQueryData(['settings'], d)
    },
  })
  if (!s) return <Loading />
  const cg = s.codegen as Record<string, string | number | boolean>
  const setCg = (k: string, v: unknown) => { setSaved(false); setS({ ...s, codegen: { ...s.codegen, [k]: v } }) }
  const setV = (k: string, v: unknown) => { setSaved(false); setS({ ...s, validation: { ...s.validation, [k]: v } }) }
  const e = env.data
  return (
    <div className="max-w-5xl space-y-6">
      <PageHeader title="Settings" subtitle="Defaults for new conversions, validation and optimization runs. Existing results keep the settings they were made with." />
      <Section title="Code generation defaults">
        <div className="grid gap-4 md:grid-cols-3">
          {([
            ['c_standard', 'C standard', ['c99', 'c11']],
            ['real_type', 'MATLAB double maps to', ['double', 'float']],
            ['index_type', 'Loop counter type', ['int32_t', 'int', 'int16_t']],
            ['local_arrays', 'Local arrays', ['stack', 'static']],
            ['target_arch', 'Target architecture', ['host', 'cortex-m4', 'cortex-m0', 'riscv32']],
            ['target_compiler', 'Compiler', ['clang', 'gcc']],
          ] as [string, string, string[]][]).map(([k, l, o]) => (
            <Field key={k} label={l}>
              <select className={inputCls} value={String(cg[k])} onChange={(ev) => setCg(k, ev.target.value)}>
                {o.map((x) => <option key={x}>{x}</option>)}
              </select>
            </Field>
          ))}
          <Field label="Stack budget (bytes)"><input className={cx(inputCls, 'num')} type="number" value={Number(cg.stack_budget_bytes)} onChange={(ev) => setCg('stack_budget_bytes', Number(ev.target.value))} /></Field>
          <Field label="Exported name prefix"><input className={inputCls} value={String(cg.function_prefix ?? '')} onChange={(ev) => setCg('function_prefix', ev.target.value)} /></Field>
        </div>
        <div className="mt-3 space-y-1 text-[13px]">
          {([['bounds_checks', 'Index checks (MC_IDX macro)'], ['trace_comments', 'MATLAB line comments in C'], ['emit_validate', 'Input check function from validators']] as [string, string][]).map(([k, l]) => (
            <label key={k} className="flex items-center gap-2"><input type="checkbox" checked={!!cg[k]} onChange={(ev) => setCg(k, ev.target.checked)} />{l}</label>
          ))}
        </div>
      </Section>
      <Section title="Validation defaults">
        <div className="grid gap-4 md:grid-cols-4">
          <Field label="Reference engine">
            <select className={inputCls} value={s.validation.reference_engine} onChange={(ev) => setV('reference_engine', ev.target.value)}>
              <option value="matlab">MATLAB</option><option value="octave">GNU Octave</option><option value="none">None</option>
            </select>
          </Field>
          <Field label="Absolute tolerance (double)"><input className={cx(inputCls, 'num')} value={s.validation.abs_tol} onChange={(ev) => setV('abs_tol', ev.target.value)} /></Field>
          <Field label="Relative tolerance (double)"><input className={cx(inputCls, 'num')} value={s.validation.rel_tol} onChange={(ev) => setV('rel_tol', ev.target.value)} /></Field>
          <Field label="Relative error basis">
            <select className={inputCls} value={s.validation.rel_mode} onChange={(ev) => setV('rel_mode', ev.target.value)}>
              <option value="element">per element</option><option value="max">largest reference magnitude</option>
            </select>
          </Field>
          <Field label="Absolute tolerance (single)"><input className={cx(inputCls, 'num')} value={s.validation.single_abs_tol} onChange={(ev) => setV('single_abs_tol', ev.target.value)} /></Field>
          <Field label="Relative tolerance (single)"><input className={cx(inputCls, 'num')} value={s.validation.single_rel_tol} onChange={(ev) => setV('single_rel_tol', ev.target.value)} /></Field>
          <Field label="Random nominal cases per suite"><input className={cx(inputCls, 'num')} type="number" value={s.validation.n_nominal} onChange={(ev) => setV('n_nominal', Number(ev.target.value))} /></Field>
          <Field label="Default seed"><input className={cx(inputCls, 'num')} type="number" value={s.validation.seed} onChange={(ev) => setV('seed', Number(ev.target.value))} /></Field>
        </div>
      </Section>
      <Section title="Optimization defaults">
        <div className="text-[13px]">
          <div className="mb-1 font-medium text-ink-2">Targets measured for size and stack</div>
          {(e?.targets ?? []).map((t) => (
            <label key={t} className="mr-4 inline-flex items-center gap-1.5">
              <input
                type="checkbox"
                checked={s.optimization.targets.includes(t)}
                onChange={() => { setSaved(false); setS({ ...s, optimization: { ...s.optimization, targets: s.optimization.targets.includes(t) ? s.optimization.targets.filter((x) => x !== t) : [...s.optimization.targets, t] } }) }}
              />
              {t}
            </label>
          ))}
        </div>
      </Section>
      <div className="flex items-center gap-3">
        <Button variant="primary" disabled={save.isPending} onClick={() => save.mutate()}>Save settings</Button>
        {saved && <span className="text-[13px] text-pass">Saved.</span>}
      </div>
      <ErrorText error={save.error} />

      <Section title="Tools on the worker">
        {!e ? <Loading /> : (
          <table className="data">
            <tbody>
              <tr><td className="w-56 text-ink-2">C compiler</td><td>{e.compiler.available ? `${e.compiler.version} (${e.compiler.kind})` : 'not found'}</td></tr>
              <tr><td className="text-ink-2">MATLAB</td><td>{e.matlab.available ? `${e.matlab.version} at ${e.matlab.path}` : e.matlab.note}</td></tr>
              <tr><td className="text-ink-2">GNU Octave</td><td>{e.octave.available ? e.octave.version : 'not installed'}</td></tr>
              <tr><td className="text-ink-2">AI notes</td><td>{e.ai.available ? `${e.ai.model} (anthropic SDK ${e.ai.sdk_version})` : e.ai.reason}</td></tr>
              <tr><td className="text-ink-2">Execution</td><td>{e.worker_mode}</td></tr>
            </tbody>
          </table>
        )}
      </Section>
      <Section title="Execution safeguards">
        <Notice>
          Uploaded MATLAB and generated C are treated as untrusted. Compilation, test runs and MATLAB reference runs happen only in the worker process, each in a
          temporary directory that is deleted afterwards, under a Windows job object or POSIX resource limits (CPU time, memory, process count) and a wall-clock
          timeout, with a minimal environment. Generated C must pass a source gate that allows only math.h, stdint.h, stdbool.h, stddef.h, float.h and limits.h
          and rejects calls such as system, fopen, malloc and socket. MATLAB files that call system, eval, file or network functions are never run.
          The job object does not block network access on Windows; place the worker on an isolated host or container network if that matters for your deployment.
          The AI key, when configured, stays on the server.
        </Notice>
      </Section>
    </div>
  )
}
