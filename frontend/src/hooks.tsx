import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef } from 'react'
import { api, type Job } from './api'
import { Elapsed, StatusBadge } from './ui'

/** Poll a job until it finishes; invalidate the given query keys when it does. */
export function useJob(jobId: number | null | undefined, invalidate: unknown[][] = []) {
  const qc = useQueryClient()
  const q = useQuery({
    queryKey: ['job', jobId],
    queryFn: () => api.job(jobId as number),
    enabled: !!jobId,
    refetchInterval: (query) => {
      const s = (query.state.data as Job | undefined)?.status
      return s === 'succeeded' || s === 'failed' ? false : 1000
    },
  })
  const done = q.data && (q.data.status === 'succeeded' || q.data.status === 'failed')
  const fired = useRef<number | null>(null)
  useEffect(() => {
    if (done && jobId && fired.current !== jobId) {
      fired.current = jobId
      invalidate.forEach((k) => qc.invalidateQueries({ queryKey: k }))
      qc.invalidateQueries({ queryKey: ['project'] })
      qc.invalidateQueries({ queryKey: ['dashboard'] })
    }
  }, [done, jobId, invalidate, qc])
  return q
}

export function JobPanel({ job, title }: { job: Job | undefined; title: string }) {
  if (!job) return null
  const active = job.status === 'queued' || job.status === 'running'
  return (
    <div className="rounded border border-line bg-panel">
      <div className="flex items-center justify-between gap-3 border-b border-line px-3 py-1.5 text-[13px]">
        <div className="flex items-center gap-2">
          <span className="font-medium">{title}</span>
          <span className="text-ink-3">job #{job.id}</span>
          <StatusBadge status={job.status} />
        </div>
        <div className="text-ink-2">
          {active && job.started_at && <>running for <Elapsed since={job.started_at} /></>}
          {job.status === 'queued' && 'waiting for a worker'}
          {job.worker && !active && <span className="text-ink-3">worker {job.worker}</span>}
        </div>
      </div>
      <pre className="max-h-48 overflow-auto px-3 py-2 text-[12px] leading-5 text-ink-2">
        {job.log.length === 0 ? 'No output yet.' : job.log.map((l) => `${l.t.toFixed(1).padStart(6)} s  ${l.msg}`).join('\n')}
        {job.error ? `\n\nerror: ${job.error}` : ''}
      </pre>
    </div>
  )
}

export function useProject(id: number) {
  return useQuery({ queryKey: ['project', id], queryFn: () => api.project(id) })
}

export function useEnvironment() {
  return useQuery({ queryKey: ['environment'], queryFn: api.environment, staleTime: 60_000 })
}
