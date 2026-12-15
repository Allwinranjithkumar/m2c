import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useParams } from 'react-router-dom'
import { api, type Suite } from '../api'
import { useProject } from '../hooks'
import { Button, cx, Empty, ErrorText, Field, fmtTime, fmtVals, inputCls, Loading, Notice, PageHeader, Section } from '../ui'

export default function TestsPage() {
  const id = Number(useParams().id)
  const qc = useQueryClient()
  const pq = useProject(id)
  const suites = useQuery({ queryKey: ['suites', id], queryFn: () => api.suites(id) })
  const [sel, setSel] = useState<number | null>(null)
  const [seed, setSeed] = useState('12345')
  const [nominal, setNominal] = useState('6')
  const sid = sel ?? suites.data?.[0]?.id ?? null
  const sq = useQuery({ queryKey: ['suite', sid], queryFn: () => api.suite(sid!), enabled: !!sid })
  const gen = useMutation({
    mutationFn: () => api.createSuite(id, { seed: Number(seed), n_nominal: Number(nominal) }),
    onSuccess: (s) => {
      setSel(s.id)
      qc.invalidateQueries({ queryKey: ['suites', id] })
    },
  })
  return (
    <div className="space-y-5">
      <PageHeader title="Test cases" subtitle={pq.data?.name} />
      <Section
        title="Generate a suite"
        description="Cases are derived from the entry function's input types, validators and the hazards found by analysis. The same seed always produces the same cases, so a suite can be re-run as a regression set."
      >
        <div className="flex flex-wrap items-end gap-3">
          <Field label="Seed"><input className={cx(inputCls, 'num w-32')} value={seed} onChange={(e) => setSeed(e.target.value)} /></Field>
          <Field label="Random nominal cases"><input className={cx(inputCls, 'num w-32')} value={nominal} onChange={(e) => setNominal(e.target.value)} /></Field>
          <Button variant="primary" disabled={gen.isPending} onClick={() => gen.mutate()}>Generate suite</Button>
        </div>
        <ErrorText error={gen.error} />
      </Section>
      <Section
        title="Suites"
        actions={
          suites.data && suites.data.length > 0 ? (
            <select className="h-8 rounded border border-line-strong px-2 text-[13px]" value={sid ?? ''} onChange={(e) => setSel(Number(e.target.value))}>
              {suites.data.map((s) => <option key={s.id} value={s.id}>#{s.id} {s.name}, {s.case_count} cases, {fmtTime(s.created_at)}</option>)}
            </select>
          ) : null
        }
      >
        {suites.isLoading || sq.isLoading ? <Loading /> : !sq.data ? <Empty>No suites yet.</Empty> : <SuiteView s={sq.data} />}
      </Section>
    </div>
  )
}

function SuiteView({ s }: { s: Suite }) {
  const qc = useQueryClient()
  const [vals, setVals] = useState<Record<string, string>>({})
  const [desc, setDesc] = useState('')
  const [expect, setExpect] = useState('compare')
  const refresh = () => {
    qc.invalidateQueries({ queryKey: ['suite', s.id] })
    qc.invalidateQueries({ queryKey: ['suites', s.project_id] })
  }
  const add = useMutation({
    mutationFn: () => {
      const inputs: Record<string, unknown> = {}
      for (const sp of s.inputs) {
        const raw = (vals[sp.name] ?? '').trim()
        inputs[sp.name] = raw === '' ? [] : raw.split(/[\s,;]+/).filter(Boolean).map((x) => (/^-?inf$|^nan$/i.test(x) ? x : Number(x)))
      }
      return api.addCase(s.id, { inputs, description: desc, expect })
    },
    onSuccess: () => {
      setDesc('')
      refresh()
    },
  })
  const del = useMutation({ mutationFn: (cid: number) => api.deleteCase(cid), onSuccess: refresh })
  const cats = Object.entries((s.cases ?? []).reduce<Record<string, number>>((m, c) => ((m[c.category] = (m[c.category] ?? 0) + 1), m), {}))
  return (
    <div className="space-y-4">
      <div className="text-[13px] text-ink-2">
        Entry <span className="mono text-ink">{s.entry}</span>, seed <span className="num text-ink">{s.seed}</span>. Inputs:{' '}
        {s.inputs.map((i) => (
          <span key={i.name} className="mono mr-3 text-ink">{i.name}: {i.class} {i.rows}x{i.cols}{i.lo != null || i.hi != null ? ` in [${i.lo ?? '-inf'}, ${i.hi ?? 'inf'}]` : ''}</span>
        ))}
      </div>
      <div className="text-[13px] text-ink-2">
        {cats.map(([k, n]) => <span key={k} className="mr-4">{k} <span className="num text-ink">{n}</span></span>)}
      </div>
      {s.notes.length > 0 && <Notice>{s.notes.join(' ')}</Notice>}
      <div className="max-h-[520px] overflow-auto rounded border border-line">
        <table className="data">
          <thead><tr><th>#</th><th>Category</th><th>Description</th><th>Inputs</th><th>Expected</th><th>Origin</th><th></th></tr></thead>
          <tbody>
            {s.cases?.map((c) => (
              <tr key={c.id}>
                <td className="num">{c.case_no}</td>
                <td className="text-ink-2">{c.category}</td>
                <td>{c.description}</td>
                <td className="mono max-w-[26rem] truncate text-[12px]">{Object.entries(c.inputs).map(([k, v]) => `${k}=${fmtVals(v, 4)}`).join('; ')}</td>
                <td>{c.expect === 'reject' ? 'rejected by validators' : 'compare outputs'}</td>
                <td className="text-ink-2">{c.origin}</td>
                <td>{c.origin === 'user' && <Button small variant="ghost" onClick={() => del.mutate(c.id)}>Remove</Button>}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <Section title="Add a case" description="Enter values in column-major order, separated by spaces or commas. NaN, Inf and -Inf are accepted.">
        <div className="grid gap-3 md:grid-cols-2">
          {s.inputs.map((sp) => (
            <Field key={sp.name} label={`${sp.name} (${sp.class} ${sp.rows}x${sp.cols}, ${sp.rows * sp.cols} value${sp.rows * sp.cols > 1 ? 's' : ''})`}>
              <textarea className="mono h-16 w-full rounded border border-line-strong p-1.5 text-[12.5px]" value={vals[sp.name] ?? ''} onChange={(e) => setVals({ ...vals, [sp.name]: e.target.value })} />
            </Field>
          ))}
          <Field label="Description"><input className={inputCls} value={desc} onChange={(e) => setDesc(e.target.value)} /></Field>
          <Field label="Expected behaviour">
            <select className={inputCls} value={expect} onChange={(e) => setExpect(e.target.value)}>
              <option value="compare">Compare outputs</option>
              <option value="reject">Input should be rejected by the validators</option>
            </select>
          </Field>
        </div>
        <div className="mt-3"><Button variant="primary" disabled={add.isPending} onClick={() => add.mutate()}>Add case</Button></div>
        <ErrorText error={add.error || del.error} />
      </Section>
    </div>
  )
}
