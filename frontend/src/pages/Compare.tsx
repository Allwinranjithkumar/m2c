import { useQuery } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import { useParams } from 'react-router-dom'
import { api } from '../api'
import { TracedView } from '../components/Editors'
import { useProject } from '../hooks'
import { Empty, fmtTime, Loading, Notice, PageHeader } from '../ui'

export default function Compare() {
  const id = Number(useParams().id)
  const pq = useProject(id)
  const list = useQuery({ queryKey: ['conversions', id], queryFn: () => api.conversions(id) })
  const [sel, setSel] = useState<number | null>(null)
  const ok = list.data?.filter((c) => c.files !== null && (c.status === 'generated' || c.status === 'compile_failed'))
  const convId = sel ?? ok?.[0]?.id ?? null
  const cq = useQuery({ queryKey: ['conversion', convId], queryFn: () => api.conversion(convId!), enabled: !!convId })
  const c = cq.data
  const mFiles = useMemo(() => Object.keys(c?.sources ?? {}).sort(), [c])
  const cFiles = useMemo(() => Object.keys(c?.files ?? {}).sort((a, b) => Number(b.endsWith('.c')) - Number(a.endsWith('.c')) || a.localeCompare(b)), [c])
  const [mFile, setMFile] = useState<string | null>(null)
  const [cFile, setCFile] = useState<string | null>(null)
  const [mSel, setMSel] = useState<number | null>(null)
  const [revealC, setRevealC] = useState<number | null>(null)
  const [revealM, setRevealM] = useState<number | null>(null)
  const mf = mFile && mFiles.includes(mFile) ? mFile : mFiles[0]
  const cf = cFile && cFiles.includes(cFile) ? cFile : cFiles[0]
  const trace = c?.trace ?? []

  const mHighlight = mSel ? [mSel] : []
  const cHighlight = useMemo(() => (mSel ? trace.filter((t) => t.m_file === mf && t.m_line === mSel && t.c_file === cf).map((t) => t.c_line) : []), [mSel, trace, mf, cf])

  const clickM = (line: number) => {
    setMSel(line)
    const hits = trace.filter((t) => t.m_file === mf && t.m_line === line)
    if (hits.length) {
      if (hits[0].c_file !== cf) setCFile(hits[0].c_file)
      setRevealC(hits[0].c_line)
    }
  }
  const clickC = (line: number) => {
    const t = trace.find((x) => x.c_file === cf && x.c_line === line)
    if (!t) return
    if (t.m_file !== mf) setMFile(t.m_file)
    setMSel(t.m_line)
    setRevealM(t.m_line)
  }

  const fn = mSel ? trace.find((t) => t.m_file === mf && t.m_line === mSel)?.function : null
  const mapped = c?.functions?.find((m) => m.matlab_function === fn)

  return (
    <div className="space-y-4">
      <PageHeader
        title="Code comparison"
        subtitle={pq.data?.name}
        actions={
          ok && ok.length > 0 ? (
            <select className="h-8 rounded border border-line-strong px-2 text-[13px]" value={convId ?? ''} onChange={(e) => setSel(Number(e.target.value))}>
              {ok.map((x) => <option key={x.id} value={x.id}>Conversion #{x.id}, {fmtTime(x.created_at)}</option>)}
            </select>
          ) : null
        }
      />
      {list.isLoading || cq.isLoading ? (
        <Loading />
      ) : !c ? (
        <Empty>No generated code yet. Run code generation first.</Empty>
      ) : (
        <>
          <Notice>
            Click a MATLAB line to highlight the C lines generated from it, or a C line to find its MATLAB source. The MATLAB shown is the snapshot used for this conversion.
          </Notice>
          <div className="flex flex-wrap items-center gap-x-6 gap-y-1 text-[13px] text-ink-2">
            <span>{trace.length} C lines carry a MATLAB source reference.</span>
            {mSel && (
              <span>
                Selected <span className="mono text-ink">{mf}:{mSel}</span> maps to {cHighlight.length} C line(s) in <span className="mono">{cf}</span>
                {mapped && <> &middot; function <span className="mono text-ink">{mapped.matlab_function}</span> is <span className="mono text-ink">{mapped.c_function}</span> ({mapped.c_file}:{mapped.c_lines[0]}-{mapped.c_lines[1]})</>}
              </span>
            )}
          </div>
          <div className="grid gap-3 xl:grid-cols-2">
            <div className="min-w-0 rounded border border-line">
              <div className="flex items-center justify-between border-b border-line bg-panel px-3 py-1 text-[13px]">
                <span className="font-medium">MATLAB</span>
                <select className="h-7 rounded border border-line-strong px-1 text-[12.5px]" value={mf} onChange={(e) => { setMFile(e.target.value); setMSel(null) }}>
                  {mFiles.map((n) => <option key={n}>{n}</option>)}
                </select>
              </div>
              <TracedView value={c.sources?.[mf] ?? ''} language="matlab" highlight={mHighlight} reveal={revealM} onLineClick={clickM} height={640} />
            </div>
            <div className="min-w-0 rounded border border-line">
              <div className="flex items-center justify-between border-b border-line bg-panel px-3 py-1 text-[13px]">
                <span className="font-medium">Generated C</span>
                <select className="h-7 rounded border border-line-strong px-1 text-[12.5px]" value={cf} onChange={(e) => setCFile(e.target.value)}>
                  {Object.keys(c.files ?? {}).sort().map((n) => <option key={n}>{n}</option>)}
                </select>
              </div>
              <TracedView value={c.files?.[cf] ?? ''} language="c" highlight={cHighlight} reveal={revealC} onLineClick={clickC} height={640} />
            </div>
          </div>
        </>
      )}
    </div>
  )
}
