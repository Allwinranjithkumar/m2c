import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { lazy, Suspense, useEffect, useRef, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { api } from '../api'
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
