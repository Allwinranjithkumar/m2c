import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../api'
import { useEnvironment } from '../hooks'
import { Button, Empty, ErrorText, fmtTime, Notice, StatusBadge } from '../ui'

const LABEL: Record<string, string> = {
  explain: 'Explain the algorithm',
  unsupported: 'Suggest rewrites for blocking constructs',
  optimization: 'Review optimization findings',
  report: 'Draft a review summary',
}

export function AINotes({ projectId, tasks }: { projectId: number; tasks: string[] }) {
  const qc = useQueryClient()
  const env = useEnvironment()
  const notes = useQuery({ queryKey: ['ai', projectId], queryFn: () => api.aiNotes(projectId) })
  const ask = useMutation({ mutationFn: (t: string) => api.aiAsk(projectId, t), onSuccess: () => qc.invalidateQueries({ queryKey: ['ai', projectId] }) })
  const ai = env.data?.ai
  const list = (notes.data ?? []).filter((n) => tasks.includes(n.task))
  return (
    <div className="space-y-4">
      <Notice>
        AI notes are advisory text from {ai?.model ?? 'the configured model'}. They are not used by the converter, and any suggested MATLAB change
        has to be applied by you and then re-analysed, converted and validated.
      </Notice>
      {ai && !ai.available && <Notice tone="warn">AI notes are off on this server: {ai.reason}</Notice>}
      <div className="flex flex-wrap gap-2">
        {tasks.map((t) => (
          <Button key={t} disabled={!ai?.available || ask.isPending} onClick={() => ask.mutate(t)}>
            {ask.isPending && ask.variables === t ? 'Waiting for the model…' : LABEL[t]}
          </Button>
        ))}
      </div>
      <ErrorText error={ask.error} />
      {list.length === 0 ? (
        <Empty>No AI notes for this project yet.</Empty>
      ) : (
        list.map((n) => (
          <article key={n.id} className="rounded border border-line">
            <header className="flex items-center justify-between border-b border-line bg-panel px-3 py-1.5 text-[12.5px] text-ink-2">
              <span>{LABEL[n.task]} &middot; {n.served_by ?? n.model} &middot; {fmtTime(n.created_at)}</span>
              {n.usage && <span className="num">{n.usage.input_tokens} in / {n.usage.output_tokens} out tokens</span>}
            </header>
            <div className="space-y-3 px-3 py-2 text-[13px]">
              {n.error && <ErrorText error={n.error} />}
              {n.answer && (
                <>
                  <p className="whitespace-pre-line">{n.answer.summary}</p>
                  {n.answer.items.map((it, i) => (
                    <div key={i} className="border-t border-line pt-2">
                      <div className="flex items-center gap-2 font-medium">
                        {it.title}
                        {it.matlab_line ? <span className="mono text-[12px] font-normal text-ink-3">line {it.matlab_line}</span> : null}
                        <StatusBadge label={`${it.confidence} confidence`} tone={it.confidence === 'high' ? 'neutral' : 'warn'} />
                      </div>
                      <p className="mt-1 whitespace-pre-line text-ink-2">{it.detail}</p>
                      {it.suggested_matlab && <pre className="mt-1.5 overflow-auto rounded border border-line bg-panel p-2 text-[12px]">{it.suggested_matlab}</pre>}
                    </div>
                  ))}
                  {n.answer.caveats.length > 0 && (
                    <div className="border-t border-line pt-2 text-ink-2">
                      <div className="font-medium text-ink">Caveats</div>
                      <ul className="mt-1 list-disc pl-5">{n.answer.caveats.map((c, i) => <li key={i}>{c}</li>)}</ul>
                    </div>
                  )}
                </>
              )}
            </div>
          </article>
        ))
      )}
    </div>
  )
}
