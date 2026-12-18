import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { lazy, Suspense, useEffect, useRef, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { api, type InputType, type ProjectBrief } from '../api'
import { useProject } from '../hooks'
import { Button, cx, Empty, ErrorText, fmtBytes, fmtTime, inputCls, Loading, Notice, PageHeader, Section, StatusBadge } from '../ui'

const SourceEditor = lazy(() => import('../components/Editors').then((m) => ({ default: m.SourceEditor })))

export default function ProjectOverview() {
  const id = Number(useParams().id)
  const nav = useNavigate()
  const qc = useQueryClient()
  const pq = useProject(id)
  const [sel, setSel] = useState<number | null>(null)
  const [draft, setDraft] = useState<string | null>(null)
  const [editMeta, setEditMeta] = useState(false)
  const [meta, setMeta] = useState({ name: '', description: '' })
  const upload = useRef<HTMLInputElement>(null)

  const p = pq.data
  const files = p?.files ?? []
  const current = files.find((f) => f.id === sel) ?? files.find((f) => f.kind === 'matlab') ?? null
  const fq = useQuery({ queryKey: ['file', current?.id], queryFn: () => api.file(current!.id), enabled: !!current })
  useEffect(() => setDraft(null), [current?.id])

  const refresh = () => {
    qc.invalidateQueries({ queryKey: ['project', id] })
    qc.invalidateQueries({ queryKey: ['projects'] })
  }
  const save = useMutation({
    mutationFn: () => api.putText(id, current!.name, draft ?? ''),
    onSuccess: () => {
      setDraft(null)
      qc.invalidateQueries({ queryKey: ['file', current?.id] })
      refresh()
    },
  })
  const analyze = useMutation({
    mutationFn: () => api.analyze(id),
    onSuccess: () => {
      refresh()
      qc.invalidateQueries({ queryKey: ['analysis', id] })
      nav(`/app/p/${id}/analysis`)
    },
  })
  const up = useMutation({ mutationFn: (fs: File[]) => api.upload(id, fs), onSuccess: refresh })
  const delFile = useMutation({ mutationFn: (fid: number) => api.deleteFile(fid), onSuccess: () => { setSel(null); refresh() } })
  const patch = useMutation({ mutationFn: (b: { name?: string; description?: string; entry?: string }) => api.patchProject(id, b), onSuccess: () => { setEditMeta(false); refresh() } })

  if (pq.isLoading) return <Loading />
  if (pq.error) return <ErrorText error={pq.error} />
  if (!p) return null

  const stages: [string, React.ReactNode, string | undefined, string, string][] = [
    ['MATLAB analysis', p.analysis ? <StatusBadge status={p.analysis.status} /> : null, p.analysis?.created_at, `/app/p/${id}/analysis`, p.analysis?.stale ? 'sources changed since this analysis' : ''],
    ['Code generation', p.conversion ? <StatusBadge status={p.conversion.status} /> : null, p.conversion?.created_at, `/app/p/${id}/code`, p.conversion?.stale ? 'sources changed since this conversion' : ''],
    ['Validation', p.validation ? <span className="flex items-center gap-2"><StatusBadge status={p.validation.status} />{p.validation.summary && <span className="num text-[12px] text-ink-2">{p.validation.summary.passed}/{p.validation.summary.cases} passed</span>}</span> : null, p.validation?.created_at, `/app/p/${id}/validation`, ''],
    ['Optimization', p.optimization ? <StatusBadge status={p.optimization.status} /> : null, p.optimization?.created_at, `/app/p/${id}/optimization`, ''],
  ]

  return (
    <div className="space-y-6">
      <PageHeader
        title={p.name}
        subtitle={
          editMeta ? null : (
            <span>
              {p.description || <span className="text-ink-3">No description.</span>}{' '}
              <button className="ml-1 text-accent hover:underline" onClick={() => { setMeta({ name: p.name, description: p.description }); setEditMeta(true) }}>Edit</button>
            </span>
          )
        }
        actions={<Button variant="primary" disabled={analyze.isPending} onClick={() => analyze.mutate()}>{analyze.isPending ? 'Analysing…' : 'Analyse sources'}</Button>}
      />
      {editMeta && (
        <div className="flex flex-wrap items-end gap-2">
          <input className={cx(inputCls, 'w-72')} value={meta.name} onChange={(e) => setMeta({ ...meta, name: e.target.value })} />
          <input className={cx(inputCls, 'w-[32rem]')} value={meta.description} onChange={(e) => setMeta({ ...meta, description: e.target.value })} />
          <Button variant="primary" onClick={() => patch.mutate(meta)}>Save</Button>
          <Button onClick={() => setEditMeta(false)}>Cancel</Button>
        </div>
      )}
      <ErrorText error={analyze.error || patch.error} />

      <Section title="Pipeline">
        <table className="data">
          <thead><tr><th className="w-48">Stage</th><th>Latest result</th><th className="w-48">When</th><th></th></tr></thead>
          <tbody>
            {stages.map(([name, status, when, to, note]) => (
              <tr key={name}>
                <td className="font-medium">{name}</td>
                <td>{status ?? <span className="text-ink-3">not run</span>}{note && <span className="ml-2 text-[12px] text-warn">{note}</span>}</td>
                <td className="text-ink-2">{fmtTime(when)}</td>
                <td className="text-right"><Link className="text-[13px] text-accent hover:underline" to={to}>Open</Link></td>
              </tr>
            ))}
          </tbody>
        </table>
        <div className="mt-2 text-[13px] text-ink-2">
          Entry function: <span className="mono">{p.entry ?? 'not chosen yet'}</span>
        </div>
      </Section>

      {p.source_info && (
        <Section title="Origin">
          <table className="data">
            <tbody>
              <tr><td className="w-48 text-ink-2">Repository</td><td><a className="text-accent hover:underline" href={p.source_info.url} target="_blank" rel="noreferrer">{p.source_info.url}</a></td></tr>
              <tr><td className="text-ink-2">Commit</td><td className="mono text-[12.5px]">{p.source_info.commit ?? `${p.source_info.ref} (commit not recorded)`}</td></tr>
              <tr><td className="text-ink-2">Licence</td><td>{p.source_info.license_spdx}{p.source_info.license_file ? ` (${p.source_info.license_file})` : ''}</td></tr>
              <tr><td className="text-ink-2">Imported</td><td>{fmtTime(p.source_info.imported_at)}: {p.source_info.files.length} .m file(s){p.source_info.skipped.length ? `, ${p.source_info.skipped.length} skipped` : ''}</td></tr>
              {p.source_info.skipped.map((x) => <tr key={x.path}><td className="text-ink-2">Skipped</td><td><span className="mono">{x.path}</span>: {x.reason}</td></tr>)}
            </tbody>
          </table>
        </Section>
      )}

      <EntryInputs p={p} onSaved={refresh} />

      <Section
        title="Sources"
        actions={
          <>
            <Button small onClick={() => upload.current?.click()}>Upload files</Button>
            <input ref={upload} type="file" multiple accept=".m,.slx" className="hidden" onChange={(e) => e.target.files && up.mutate(Array.from(e.target.files))} />
          </>
        }
      >
        <ErrorText error={up.error || save.error || delFile.error} />
        {files.length === 0 ? (
          <Empty>No files. Upload .m files to start.</Empty>
        ) : (
          <div className="grid gap-4 lg:grid-cols-[260px_1fr]">
            <table className="data self-start">
              <tbody>
                {files.map((f) => (
                  <tr key={f.id} className={cx('clickable', current?.id === f.id && 'selected')} onClick={() => setSel(f.id)}>
                    <td>
                      <div className="mono text-[12.5px]">{f.name}</div>
                      <div className="text-[12px] text-ink-3">{f.kind === 'matlab' ? `${f.lines} lines, ${fmtBytes(f.size)}` : `Simulink model, ${fmtBytes(f.size)}`}</div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            <div className="min-w-0">
              {current && current.kind === 'simulink' ? (
                <Notice>Simulink models are not edited here. The analysis page lists the model&apos;s blocks (experimental inventory).</Notice>
              ) : current && fq.data ? (
                <div className="rounded border border-line">
                  <div className="flex items-center justify-between border-b border-line bg-panel px-3 py-1.5 text-[13px]">
                    <span className="mono">{current.name}{draft !== null && draft !== fq.data.content && <span className="ml-2 text-warn">unsaved</span>}</span>
                    <div className="flex gap-2">
                      <Button small variant="danger" onClick={() => confirm(`Delete ${current.name}?`) && delFile.mutate(current.id)}>Delete file</Button>
                      <Button small variant="primary" disabled={draft === null || draft === fq.data.content || save.isPending} onClick={() => save.mutate()}>Save</Button>
                    </div>
                  </div>
                  <Suspense fallback={<Loading what="Loading editor" />}>
                    <SourceEditor value={draft ?? fq.data.content ?? ''} language="matlab" onChange={setDraft} height={540} />
                  </Suspense>
                </div>
              ) : (
                <Loading />
              )}
            </div>
          </div>
        )}
      </Section>
    </div>
  )
}

const CLASSES = ['double', 'single', 'int8', 'int16', 'int32', 'uint8', 'uint16', 'uint32', 'logical']

/** Entry function and its input types when the source has no arguments block (third-party code that should
 *  not be edited). Saved on the project and used by analysis, conversion, test generation and validation. */
function EntryInputs({ p, onSaved }: { p: ProjectBrief; onSaved: () => void }) {
  const qc = useQueryClient()
  const aq = useQuery({ queryKey: ['analysis', p.id], queryFn: () => api.analysis(p.id), enabled: !!p.analysis })
  const rep = aq.data?.report
  const fns = (rep?.files ?? []).flatMap((f) => f.functions.filter((fn) => fn.primary && !f.is_script))
  const [entry, setEntry] = useState<string>('')
  const [types, setTypes] = useState<Record<string, InputType> | null>(null)
  const en = entry || p.entry || rep?.entry || ''
  const fn = fns.find((f) => f.name === en)
  const hasArgs = !!fn?.arguments?.length
  const cur: Record<string, InputType> = types ?? p.entry_inputs ?? {}
  const save = useMutation({
    mutationFn: (body: { entry: string; entry_inputs: Record<string, InputType> }) => api.patchProject(p.id, body),
    onSuccess: () => {
      setTypes(null)
      onSaved()
      qc.invalidateQueries({ queryKey: ['analysis', p.id] })
    },
  })
  if (!rep || !fns.length) return null
  const set = (name: string, k: keyof InputType, v: string) => {
    const base: InputType = cur[name] ?? { class: 'double', rows: 1, cols: 1 }
    setTypes({ ...cur, [name]: { ...base, [k]: k === 'class' ? v : Math.max(1, Number(v) || 1) } })
  }
  return (
    <Section
      title="Entry function and input types"
      description="C needs a fixed class and size for every input. They come from the entry function's arguments block; for code that has none and should not be edited, set them here instead. They are stored with the project and used by analysis, conversion, test generation and validation."
    >
      <div className="mb-3 flex flex-wrap items-end gap-3">
        <label className="text-[13px]">
          <span className="mb-1 block font-medium text-ink-2">Entry function</span>
          <select className={cx(inputCls, 'w-64')} value={en} onChange={(e) => { setEntry(e.target.value); setTypes({}) }}>
            {fns.map((f) => <option key={f.name}>{f.name}</option>)}
          </select>
        </label>
        {hasArgs && <span className="pb-1.5 text-[13px] text-ink-2">This function has an arguments block; inputs set here override it.</span>}
      </div>
      {fn && fn.params.length > 0 && (
        <table className="data max-w-3xl">
          <thead><tr><th>Input</th><th>Class</th><th>Rows</th><th>Columns</th></tr></thead>
          <tbody>
            {fn.params.map((name) => {
              const t = cur[name]
              return (
                <tr key={name}>
                  <td className="mono">{name}</td>
                  <td><select className={cx(inputCls, 'w-32')} value={t?.class ?? ''} onChange={(e) => set(name, 'class', e.target.value)}><option value="">from source</option>{CLASSES.map((c) => <option key={c}>{c}</option>)}</select></td>
                  <td><input className={cx(inputCls, 'num w-24')} type="number" min={1} value={t?.rows ?? ''} onChange={(e) => set(name, 'rows', e.target.value)} /></td>
                  <td><input className={cx(inputCls, 'num w-24')} type="number" min={1} value={t?.cols ?? ''} onChange={(e) => set(name, 'cols', e.target.value)} /></td>
                </tr>
              )
            })}
          </tbody>
        </table>
      )}
      <div className="mt-3 flex items-center gap-2">
        <Button
          variant="primary"
          disabled={save.isPending || (!types && en === p.entry)}
          onClick={() => {
            const keep = Object.fromEntries(Object.entries(cur).filter(([k, v]) => fn?.params.includes(k) && v.class))
            save.mutate({ entry: en, entry_inputs: keep })
          }}
        >
          Save and re-analyse
        </Button>
        {p.entry_inputs && <Button onClick={() => save.mutate({ entry: en, entry_inputs: {} })}>Use the arguments block only</Button>}
      </div>
      <ErrorText error={save.error} />
    </Section>
  )
}
