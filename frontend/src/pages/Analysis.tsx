import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { api, type AnalysisReport } from '../api'
import { AINotes } from '../components/AINotes'
import { useProject } from '../hooks'
import { Button, Empty, ErrorText, fmtTime, KV, Loading, Notice, PageHeader, Section, StatusBadge, Tabs } from '../ui'

type Tab = 'summary' | 'diagnostics' | 'variables' | 'builtins' | 'simulink' | 'ai'

export default function AnalysisPage() {
  const id = Number(useParams().id)
  const qc = useQueryClient()
  const pq = useProject(id)
  const aq = useQuery({ queryKey: ['analysis', id], queryFn: () => api.analysis(id), retry: false })
  const [tab, setTab] = useState<Tab>('summary')
  const run = useMutation({
    mutationFn: (entry?: string) => api.analyze(id, entry),
    onSuccess: (a) => {
      qc.setQueryData(['analysis', id], a)
      qc.invalidateQueries({ queryKey: ['project', id] })
      qc.invalidateQueries({ queryKey: ['projects'] })
    },
  })
  const a = aq.data
  const r = a?.report
  const nErr = r?.diagnostics.filter((d) => d.severity === 'error').length ?? 0
  return (
    <div className="space-y-5">
      <PageHeader
        title="MATLAB analysis"
        subtitle={pq.data?.name}
        actions={
          <>
            {r && r.entry_candidates.length > 1 && (
              <select className="h-8 rounded border border-line-strong px-2 text-[13px]" value={r.entry ?? ''} onChange={(e) => run.mutate(e.target.value)}>
                {r.entry_candidates.map((c) => (
                  <option key={c} value={c}>entry: {c}</option>
                ))}
              </select>
            )}
            <Button variant="primary" disabled={run.isPending} onClick={() => run.mutate(undefined)}>
              {run.isPending ? 'Analysing…' : a ? 'Re-run analysis' : 'Run analysis'}
            </Button>
          </>
        }
      />
      <ErrorText error={run.error} />
      {aq.isLoading ? (
        <Loading />
      ) : !a || !r ? (
        <Empty>No analysis yet for this project. Run it to parse the sources and check convertibility.</Empty>
      ) : (
        <>
          <div className="flex flex-wrap items-center gap-x-6 gap-y-2 text-[13px]">
            <StatusBadge status={a.status} />
            <span>Entry <span className="mono">{r.entry ?? '-'}</span></span>
            <span>Errors <b className="num">{r.feasibility.errors}</b></span>
            <span>Warnings <b className="num">{r.feasibility.warnings}</b></span>
            <span>Numerical hazards <b className="num">{r.feasibility.hazards}</b></span>
            <span className="text-ink-3">Analysis #{a.id}, {fmtTime(a.created_at)}</span>
            {pq.data?.analysis?.stale && <span className="text-warn">Sources changed after this analysis.</span>}
          </div>
          <Notice tone={a.status === 'not_convertible' ? 'fail' : a.status === 'convertible' ? 'pass' : 'warn'}>
            {r.feasibility.summary}
            {a.status !== 'not_convertible' && (
              <>
                {' '}
                <Link className="font-medium text-accent hover:underline" to={`/app/p/${id}/code`}>Continue to code generation</Link>
              </>
            )}
          </Notice>
          {!r.security.matlab_execution_allowed && (
            <Notice tone="warn">These sources contain calls that are never executed (system, file or dynamic evaluation). MATLAB reference runs are disabled for this project.</Notice>
          )}
          <Tabs<Tab>
            value={tab}
            onChange={setTab}
            tabs={[
              ['summary', 'Summary'],
              ['diagnostics', `Diagnostics (${r.diagnostics.length})`],
              ['variables', 'Variables and types'],
              ['builtins', `MATLAB functions (${r.builtins.length})`],
              ...(a.simulink?.length ? ([['simulink', 'Simulink (experimental)']] as [Tab, string][]) : []),
              ['ai', 'AI notes'],
            ]}
          />
          {tab === 'summary' && <Summary r={r} />}
          {tab === 'diagnostics' && <Diagnostics r={r} nErr={nErr} />}
          {tab === 'variables' && <Variables r={r} />}
          {tab === 'builtins' && <Builtins r={r} />}
          {tab === 'simulink' && <Simulink sims={a.simulink ?? []} />}
          {tab === 'ai' && <AINotes projectId={id} tasks={nErr ? ['explain', 'unsupported'] : ['explain']} />}
        </>
      )}
    </div>
  )
}

function Summary({ r }: { r: AnalysisReport }) {
  const fns = Object.entries(r.functions)
  return (
    <div className="space-y-6">
      {r.summary && (
        <Section title="What the code does" description="Generated from the syntax tree by fixed rules (no AI).">
          <p className="max-w-4xl text-[13.5px] whitespace-pre-line">{r.summary}</p>
        </Section>
      )}
      <Section title="Functions">
        <table className="data">
          <thead><tr><th>Function</th><th>File</th><th>Inputs</th><th>Outputs</th><th>Loops</th><th>Work estimate</th><th>Calls</th></tr></thead>
          <tbody>
            {fns.map(([name, f]) => (
              <tr key={name}>
                <td className="mono">{name}{f.is_entry && <span className="ml-2 font-sans text-[12px] text-accent">entry</span>}</td>
                <td className="mono text-[12.5px] text-ink-2">{f.file}</td>
                <td className="mono text-[12.5px]">{f.inputs.map((i) => `${i.name}: ${i.class ?? '?'} ${i.rows ?? '?'}x${i.cols ?? '?'}`).join(', ') || '-'}</td>
                <td className="mono text-[12.5px]">{f.outputs.map((i) => `${i.name}: ${i.class ?? '?'} ${i.rows ?? '?'}x${i.cols ?? '?'}`).join(', ') || '-'}</td>
                <td className="num">{f.loops.length}</td>
                <td className="text-[12.5px] text-ink-2">
                  {f.complexity?.has_data_dependent_loops ? 'data-dependent loop count' : f.complexity?.explicit_loop_iterations != null ? `${f.complexity.explicit_loop_iterations.toLocaleString()} loop iterations` : '-'}
                </td>
                <td className="mono text-[12.5px]">{f.callees.join(', ') || '-'}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </Section>
      <Section title="Call graph">
        <CallGraph r={r} />
      </Section>
      <Section title="Files">
        <table className="data">
          <thead><tr><th>File</th><th>Lines</th><th>Functions</th><th>%#codegen</th></tr></thead>
          <tbody>
            {r.files.map((f) => (
              <tr key={f.name}>
                <td className="mono">{f.name}</td>
                <td className="num">{f.lines}</td>
                <td className="mono text-[12.5px]">{f.functions.map((x) => x.name).join(', ')}</td>
                <td>{f.codegen_pragma ? 'yes' : 'no'}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </Section>
      {r.hazards.length > 0 && (
        <Section title="Numerical hazards" description="Places where the result can be Inf, NaN, saturated or out of range for some inputs. Test generation adds cases aimed at them.">
          <table className="data">
            <thead><tr><th>Kind</th><th>Location</th><th>Description</th></tr></thead>
            <tbody>
              {r.hazards.map((h, i) => (
                <tr key={i}>
                  <td>{h.kind}</td>
                  <td className="mono text-[12.5px]">{h.file}:{h.line}</td>
                  <td>{h.message}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Section>
      )}
    </div>
  )
}

function CallGraph({ r }: { r: AnalysisReport }) {
  const nodes = r.dependency_graph.nodes
  const edges = r.dependency_graph.edges
  if (nodes.length === 0) return <Empty>No functions found.</Empty>
  // layer nodes by call depth from the entry (unreachable functions go last)
  const depth = new Map<string, number>()
  const start = r.entry ?? nodes[0].id
  depth.set(start, 0)
  const queue = [start]
  while (queue.length) {
    const n = queue.shift()!
    for (const e of edges.filter((x) => x.from === n)) {
      if (!depth.has(e.to)) {
        depth.set(e.to, depth.get(n)! + 1)
        queue.push(e.to)
      }
    }
  }
  const maxD = Math.max(0, ...depth.values())
  nodes.forEach((n) => !depth.has(n.id) && depth.set(n.id, maxD + 1))
  const layers: string[][] = []
  nodes.forEach((n) => (layers[depth.get(n.id)!] ??= []).push(n.id))
  const W = 190, H = 34, GX = 70, GY = 16
  const pos = new Map<string, [number, number]>()
  layers.forEach((l, i) => l.forEach((id, j) => pos.set(id, [10 + i * (W + GX), 10 + j * (H + GY)])))
  const width = 20 + layers.length * (W + GX) - GX
  const height = 20 + Math.max(...layers.map((l) => l.length)) * (H + GY) - GY
  return (
    <div className="overflow-auto rounded border border-line bg-white p-2">
      <svg width={width} height={height} className="text-[12px]">
        <defs>
          <marker id="arr" viewBox="0 0 8 8" refX="8" refY="4" markerWidth="7" markerHeight="7" orient="auto">
            <path d="M0,0 L8,4 L0,8 z" fill="#6a7684" />
          </marker>
        </defs>
        {edges.map((e, i) => {
          const a = pos.get(e.from), b = pos.get(e.to)
          if (!a || !b) return null
          return <path key={i} d={`M${a[0] + W},${a[1] + H / 2} C${a[0] + W + GX / 2},${a[1] + H / 2} ${b[0] - GX / 2},${b[1] + H / 2} ${b[0]},${b[1] + H / 2}`} stroke="#6a7684" fill="none" markerEnd="url(#arr)" />
        })}
        {nodes.map((n) => {
          const [x, y] = pos.get(n.id)!
          const entry = n.id === r.entry
          const reached = depth.get(n.id)! <= maxD || n.id === start
          return (
            <g key={n.id}>
              <rect x={x} y={y} width={W} height={H} rx={3} fill={entry ? '#e7eef8' : '#fff'} stroke={entry ? '#1c4f8f' : '#c3cad3'} strokeDasharray={reached ? undefined : '4 3'} />
              <text x={x + 8} y={y + 14} fontFamily="IBM Plex Mono" fill="#16202b">{n.id}</text>
              <text x={x + 8} y={y + 27} fill="#6a7684" fontSize={11}>{n.file}{reached ? '' : ' (not called)'}</text>
            </g>
          )
        })}
      </svg>
    </div>
  )
}

function Diagnostics({ r, nErr }: { r: AnalysisReport; nErr: number }) {
  if (r.diagnostics.length === 0) return <Empty>No diagnostics.</Empty>
  const order = { error: 0, warning: 1, info: 2 }
  const list = [...r.diagnostics].sort((a, b) => order[a.severity] - order[b.severity] || a.line - b.line)
  return (
    <div className="space-y-3">
      {nErr > 0 && <Notice tone="fail">{nErr} error(s) block conversion. Each one lists the change that would make the code convertible.</Notice>}
      <table className="data">
        <thead><tr><th>Severity</th><th>Code</th><th>Location</th><th>Message</th><th>Suggested change</th></tr></thead>
        <tbody>
          {list.map((d, i) => (
            <tr key={i}>
              <td><StatusBadge label={d.severity} tone={d.severity === 'error' ? 'fail' : d.severity === 'warning' ? 'warn' : 'neutral'} /></td>
              <td className="mono text-[12px]">{d.code}</td>
              <td className="mono text-[12.5px] whitespace-nowrap">{d.file}:{d.line}{d.function ? ` (${d.function})` : ''}</td>
              <td>{d.message}</td>
              <td className="text-ink-2">{d.suggestion || '-'}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function Variables({ r }: { r: AnalysisReport }) {
  return (
    <div className="space-y-6">
      {Object.entries(r.functions).map(([name, f]) => (
        <Section key={name} title={<span className="mono">{name}</span>} description={f.analyzed ? undefined : 'Not analysed (not reachable from the entry or analysis stopped early).'}>
          {f.variables.length === 0 ? (
            <Empty>No variables.</Empty>
          ) : (
            <table className="data">
              <thead><tr><th>Name</th><th>Role</th><th>Class</th><th>Size</th><th>Bytes</th><th>Constant value</th><th>First assigned</th></tr></thead>
              <tbody>
                {f.variables.map((v) => (
                  <tr key={v.name}>
                    <td className="mono">{v.name}</td>
                    <td className="text-ink-2">{v.kind}</td>
                    <td className="mono text-[12.5px]">{v.class ?? '-'}</td>
                    <td className="num">{v.rows != null ? `${v.rows}x${v.cols}` : '-'}</td>
                    <td className="num">{v.bytes ?? '-'}</td>
                    <td className="num text-[12.5px]">{v.constant === null || v.constant === undefined ? '' : String(v.constant)}</td>
                    <td className="num">{v.first_line || '-'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          {Object.keys(f.validators ?? {}).length > 0 && (
            <div className="mt-2">
              <KV rows={Object.entries(f.validators).map(([k, vs]) => [<span className="mono">{k}</span>, vs.map((v) => `${v.name}(${v.args.join(', ')})`).join(', ') || '-'])} />
            </div>
          )}
        </Section>
      ))}
    </div>
  )
}

function Builtins({ r }: { r: AnalysisReport }) {
  if (r.builtins.length === 0) return <Empty>No MATLAB library functions are called.</Empty>
  return (
    <table className="data">
      <thead><tr><th>Function</th><th>Uses</th><th>Support</th><th>Category</th><th>C equivalent</th><th>Note</th></tr></thead>
      <tbody>
        {r.builtins.map((b) => (
          <tr key={b.name}>
            <td className="mono">{b.name}</td>
            <td className="num">{b.count}</td>
            <td><StatusBadge label={b.support} tone={b.support === 'supported' ? 'pass' : b.support === 'forbidden' ? 'fail' : 'warn'} /></td>
            <td className="text-ink-2">{b.category}</td>
            <td className="mono text-[12.5px]">{b.c_equivalent || '-'}</td>
            <td className="text-ink-2">{b.note}</td>
          </tr>
        ))}
      </tbody>
    </table>
  )
}

function Simulink({ sims }: { sims: NonNullable<import('../api').Analysis['simulink']> }) {
  return (
    <div className="space-y-5">
      <Notice tone="warn">Experimental. The model is read as an archive and its blocks are listed. Simulink models are not converted.</Notice>
      {sims.map((s) => (
        <Section key={s.name} title={<span className="mono">{s.name}</span>}>
          {s.error ? (
            <ErrorText error={s.error} />
          ) : (
            <>
              <KV rows={[['Blocks', s.blocks], ['Signal lines', s.signal_lines], ['Sample times', s.sample_times?.join(', ') || '-'], ['Types without a direct equivalent', s.types_without_direct_equivalent?.join(', ') || 'none']]} />
              <table className="data mt-3">
                <thead><tr><th>Block type</th><th>Count</th><th>Direct MATLAB/C equivalent</th></tr></thead>
                <tbody>
                  {s.block_types?.map((b) => (
                    <tr key={b.type}><td className="mono">{b.type}</td><td className="num">{b.count}</td><td>{b.direct_equivalent ? 'yes' : 'no'}</td></tr>
                  ))}
                </tbody>
              </table>
              {s.matlab_function_blocks?.map((m, i) => (
                <pre key={i} className="mt-3 max-h-60 overflow-auto rounded border border-line bg-panel p-2 text-[12px]">{m.code}</pre>
              ))}
            </>
          )}
        </Section>
      ))}
    </div>
  )
}
