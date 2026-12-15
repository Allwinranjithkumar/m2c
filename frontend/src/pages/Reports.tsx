import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { useParams } from 'react-router-dom'
import { api, reportUrl } from '../api'
import { useProject } from '../hooks'
import { cx, ErrorText, fmtTime, Loading, PageHeader } from '../ui'

const ABOUT: Record<string, string> = {
  analysis: 'Files, functions, types, call graph, MATLAB functions used, diagnostics and hazards.',
  conversion: 'Settings, generated files, compiler results per target, memory and conversion decisions.',
  validation: 'Reference engine, tolerances and every test case with inputs, outputs and errors.',
  optimization: 'Findings, applied rewrites, regression, timing, code size and stack.',
  limitations: 'General limits of the tool and the assumptions recorded for this project.',
  unsupported: 'Blocking constructs, variable-size data and functions outside the subset.',
  traceability: 'Function mapping and every C line with the MATLAB line it came from.',
  final: 'All of the above in one document.',
}

export default function ReportsPage() {
  const id = Number(useParams().id)
  const pq = useProject(id)
  const kinds = useQuery({ queryKey: ['reportKinds'], queryFn: api.reportKinds })
  const convs = useQuery({ queryKey: ['conversions', id], queryFn: () => api.conversions(id) })
  const [kind, setKind] = useState('final')
  const [conv, setConv] = useState<number | undefined>(undefined)
  const [nonce, setNonce] = useState(0)
  const p = pq.data
  return (
    <div className="space-y-4">
      <PageHeader
        title="Reports"
        subtitle={p ? `${p.name}. Reports are built when requested from the stored analysis, conversion, validation and optimization records.` : undefined}
        actions={
          convs.data && convs.data.length > 0 ? (
            <select className="h-8 rounded border border-line-strong px-2 text-[13px]" value={conv ?? ''} onChange={(e) => setConv(e.target.value ? Number(e.target.value) : undefined)}>
              <option value="">Latest conversion</option>
              {convs.data.map((c) => <option key={c.id} value={c.id}>Conversion #{c.id}, {fmtTime(c.created_at)}</option>)}
            </select>
          ) : null
        }
      />
      {!kinds.data ? (
        <Loading />
      ) : (
        <div className="grid gap-4 lg:grid-cols-[340px_1fr]">
          <table className="data self-start">
            <tbody>
              {kinds.data.map((k) => (
                <tr key={k.kind} className={cx('clickable', k.kind === kind && 'selected')} onClick={() => setKind(k.kind)}>
                  <td>
                    <div className="font-medium">{k.title}</div>
                    <div className="text-[12.5px] text-ink-2">{ABOUT[k.kind]}</div>
                    <div className="mt-1 flex gap-3 text-[12.5px]" onClick={(e) => e.stopPropagation()}>
                      {(['pdf', 'html', 'json'] as const).map((f) => (
                        <a key={f} className="text-accent hover:underline" href={reportUrl(id, k.kind, f, true, conv)}>{f.toUpperCase()}</a>
                      ))}
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          <div className="min-w-0 rounded border border-line">
            <div className="flex items-center justify-between border-b border-line bg-panel px-3 py-1.5 text-[13px]">
              <span className="font-medium">Preview</span>
              <button className="text-accent hover:underline" onClick={() => setNonce(nonce + 1)}>Rebuild</button>
            </div>
            <Preview url={reportUrl(id, kind, 'html', false, conv)} nonce={nonce} />
          </div>
        </div>
      )}
    </div>
  )
}

// The report HTML is fetched and shown through srcdoc in a frame without scripts (sandbox=""), so nothing
// in a report can run code or reach the application, whatever the uploaded sources contain.
function Preview({ url, nonce }: { url: string; nonce: number }) {
  const q = useQuery({
    queryKey: ['reportHtml', url, nonce],
    queryFn: async () => {
      const r = await fetch(url)
      if (!r.ok) throw new Error(`report could not be built (HTTP ${r.status})`)
      return r.text()
    },
  })
  if (q.isLoading) return <Loading what="Building report" />
  if (q.error) return <div className="p-3"><ErrorText error={q.error} /></div>
  return <iframe title="report preview" sandbox="" className="h-[78vh] w-full bg-white" srcDoc={q.data} />
}
