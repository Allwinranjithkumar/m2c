import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { api, type ProjectBrief } from '../api'
import { Button, Elapsed, Empty, ErrorText, fmtTime, Loading, PageHeader, Section, StatusBadge } from '../ui'

export function ValidationCell({ p }: { p: ProjectBrief }) {
  const v = p.validation
  if (!v) return <span className="text-ink-3">not run</span>
  const s = v.summary
  return (
    <div className="flex items-center gap-2">
      <StatusBadge status={v.status} />
      {s && <span className="num text-[12px] text-ink-2">{s.passed}/{s.cases}</span>}
    </div>
  )
}

export default function Dashboard() {
  const nav = useNavigate()
  const q = useQuery({ queryKey: ['dashboard'], queryFn: api.dashboard, refetchInterval: (qq) => (qq.state.data?.active_jobs.length ? 2000 : 15000) })
  const qc = useQueryClient()
  const [filter, setFilter] = useState('')
  const del = useMutation({
    mutationFn: (id: number) => api.deleteProject(id),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['projects'] })
      qc.invalidateQueries({ queryKey: ['dashboard'] })
    },
  })
  if (q.isLoading) return <Loading />
  if (q.error) return <ErrorText error={q.error} />
  const d = q.data!
  const vs = d.validation_status_counts
  const rows = d.projects.filter((p) => (p.name + ' ' + (p.entry ?? '')).toLowerCase().includes(filter.toLowerCase()))
  return (
    <div className="space-y-6">
      <PageHeader
        title="Dashboard"
        subtitle="Every project on this server and the state of each pipeline stage."
        actions={<Button variant="primary" onClick={() => nav('/app/new')}>New conversion</Button>}
      />

      <div className="flex flex-wrap gap-x-8 gap-y-2 text-[13px] text-ink-2">
        <span>Projects <b className="num ml-1 text-ink">{d.counts.projects}</b></span>
        <span>Conversions <b className="num ml-1 text-ink">{d.counts.conversions}</b></span>
        <span>Validation runs <b className="num ml-1 text-ink">{d.counts.validation_runs}</b></span>
        <span>Optimization runs <b className="num ml-1 text-ink">{d.counts.optimization_runs}</b></span>
        <span>Stored test cases <b className="num ml-1 text-ink">{d.counts.test_cases}</b></span>
        {Object.keys(vs).length > 0 && (
          <span>
            Validation outcomes:{' '}
            {Object.entries(vs).map(([k, n]) => (
              <span key={k} className="ml-2 inline-flex items-center gap-1">
                <StatusBadge status={k} /> <span className="num">{n}</span>
              </span>
            ))}
          </span>
        )}
      </div>

      {d.active_jobs.length > 0 && (
        <Section title="Jobs in progress">
          <table className="data">
            <thead><tr><th>Job</th><th>Kind</th><th>Project</th><th>Status</th><th>Elapsed</th><th>Last message</th></tr></thead>
            <tbody>
              {d.active_jobs.map((j) => (
                <tr key={j.id}>
                  <td className="num">#{j.id}</td>
                  <td>{j.kind}</td>
                  <td>{d.projects.find((p) => p.id === j.project_id)?.name ?? j.project_id}</td>
                  <td><StatusBadge status={j.status} /></td>
                  <td>{j.started_at ? <Elapsed since={j.started_at} /> : '-'}</td>
                  <td className="text-ink-2">{j.log.at(-1)?.msg ?? ''}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Section>
      )}

      <Section
        title="Projects"
        actions={<input className="h-8 w-72 rounded border border-line-strong px-2 text-[13px]" placeholder="Filter by name or entry function" value={filter} onChange={(e) => setFilter(e.target.value)} />}
      >
        <ErrorText error={del.error} />
        {d.projects.length === 0 ? (
          <Empty>No projects yet. Create one from New conversion.</Empty>
        ) : rows.length === 0 ? (
          <Empty>No projects match.</Empty>
        ) : (
          <div className="overflow-auto">
            <table className="data">
              <thead>
                <tr><th>Project</th><th>Entry</th><th>Analysis</th><th>Conversion</th><th>Validation</th><th>Optimization</th><th>Updated</th><th></th></tr>
              </thead>
              <tbody>
                {rows.map((p) => (
                  <tr key={p.id} className="clickable" onClick={() => nav(`/app/p/${p.id}`)}>
                    <td className="font-medium">{p.name}</td>
                    <td className="mono text-[12.5px]">{p.entry ?? '-'}</td>
                    <td>{p.analysis ? <StatusBadge status={p.analysis.status} /> : <span className="text-ink-3">not run</span>}</td>
                    <td>{p.conversion ? <StatusBadge status={p.conversion.status} /> : <span className="text-ink-3">not run</span>}</td>
                    <td><ValidationCell p={p} /></td>
                    <td>{p.optimization ? <StatusBadge status={p.optimization.status} /> : <span className="text-ink-3">not run</span>}</td>
                    <td className="text-ink-2">{fmtTime(p.updated_at)}</td>
                    <td onClick={(e) => e.stopPropagation()}>
                      <Button
                        small
                        variant="danger"
                        onClick={() => {
                          if (confirm(`Delete project "${p.name}" with all its conversions, test suites and runs? This cannot be undone.`)) del.mutate(p.id)
                        }}
                      >
                        Delete
                      </Button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Section>

      <Section title="Recent activity">
        {d.activity.length === 0 ? (
          <Empty>Nothing has happened yet.</Empty>
        ) : (
          <table className="data">
            <tbody>
              {d.activity.map((a) => (
                <tr key={a.id}>
                  <td className="w-40 text-ink-3">{fmtTime(a.created_at)}</td>
                  <td className="w-28 text-ink-2">{a.kind}</td>
                  <td>
                    {a.project_id ? <Link to={`/app/p/${a.project_id}`} className="text-accent hover:underline">{a.project}</Link> : null}
                    {a.project_id ? ': ' : ''}
                    {a.message}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Section>
    </div>
  )
}
