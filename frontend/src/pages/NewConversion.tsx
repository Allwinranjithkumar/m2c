import { useQueryClient } from '@tanstack/react-query'
import { useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { api } from '../api'
import { Button, cx, ErrorText, Field, inputCls, Notice, PageHeader, Section } from '../ui'

const TEMPLATE = `function y = moving_average(x)
%MOVING_AVERAGE 4-point moving average with zero initial state.
arguments
    x (1,64) double {mustBeFinite}
end
y = zeros(1, 64);
for n = 1:64
    acc = 0;
    for k = 0:3
        if n - k >= 1
            acc = acc + x(n - k);
        end
    end
    y(n) = acc / 4;
end
end
`

export default function NewConversion() {
  const nav = useNavigate()
  const qc = useQueryClient()
  const [name, setName] = useState('')
  const [desc, setDesc] = useState('')
  const [mode, setMode] = useState<'upload' | 'paste' | 'github'>('upload')
  const [ghUrl, setGhUrl] = useState('')
  const [ghRef, setGhRef] = useState('')
  const [files, setFiles] = useState<File[]>([])
  const [pasteName, setPasteName] = useState('moving_average.m')
  const [paste, setPaste] = useState(TEMPLATE)
  const [busy, setBusy] = useState<string | null>(null)
  const [error, setError] = useState<unknown>(null)
  const [drag, setDrag] = useState(false)
  const input = useRef<HTMLInputElement>(null)

  const addFiles = (list: FileList | null) => {
    if (!list) return
    const add = Array.from(list).filter((f) => /\.(m|slx)$/i.test(f.name))
    setFiles((cur) => [...cur.filter((c) => !add.some((a) => a.name === c.name)), ...add])
  }

  const submit = async () => {
    setError(null)
    try {
      if (mode === 'github') {
        setBusy('Downloading the repository and analysing')
        const p = await api.importGithub(ghUrl.trim(), ghRef.trim(), name.trim() || undefined)
        qc.invalidateQueries({ queryKey: ['projects'] })
        qc.invalidateQueries({ queryKey: ['dashboard'] })
        nav(`/app/p/${p.id}`)
        return
      }
      setBusy('Creating project')
      const p = await api.createProject(name.trim() || (mode === 'paste' ? pasteName.replace(/\.m$/, '') : files[0]?.name.replace(/\.(m|slx)$/i, '') ?? 'Untitled'), desc)
      setBusy('Uploading sources')
      if (mode === 'upload') await api.upload(p.id, files)
      else await api.putText(p.id, pasteName, paste)
      setBusy('Analysing')
      await api.analyze(p.id)
      qc.invalidateQueries({ queryKey: ['projects'] })
      qc.invalidateQueries({ queryKey: ['dashboard'] })
      nav(`/app/p/${p.id}/analysis`)
    } catch (e) {
      setError(e)
      setBusy(null)
    }
  }

  const ready = mode === 'github' ? /^https:\/\/github\.com\/[\w-]+\/[\w.-]+\/?$/.test(ghUrl.trim()) : mode === 'upload' ? files.length > 0 : /^[A-Za-z]\w*\.m$/.test(pasteName) && paste.trim().length > 0

  return (
    <div className="max-w-4xl">
      <PageHeader title="New conversion" subtitle="Create a project from MATLAB sources. Analysis runs immediately; conversion settings come next." />
      <div className="space-y-6">
        <Section title="Project">
          <div className="grid gap-4 md:grid-cols-2">
            <Field label="Name" hint="Defaults to the first file name.">
              <input className={inputCls} value={name} onChange={(e) => setName(e.target.value)} maxLength={120} />
            </Field>
            <Field label="Description">
              <input className={inputCls} value={desc} onChange={(e) => setDesc(e.target.value)} maxLength={4000} />
            </Field>
          </div>
        </Section>

        <Section
          title="MATLAB sources"
          description="The entry function needs an arguments block that fixes the size and class of every input; that is where the C types come from."
          actions={
            <div className="flex rounded border border-line-strong text-[12.5px]">
              {(['upload', 'paste', 'github'] as const).map((m) => (
                <button key={m} onClick={() => setMode(m)} className={cx('px-3 py-1', mode === m ? 'bg-accent-soft font-medium text-accent' : 'text-ink-2')}>
                  {m === 'upload' ? 'Upload files' : m === 'paste' ? 'Paste code' : 'GitHub repository'}
                </button>
              ))}
            </div>
          }
        >
          {mode === 'github' ? (
            <div className="space-y-3">
              <div className="grid gap-4 md:grid-cols-[1fr_220px]">
                <Field label="Repository URL" hint="A public repository: https://github.com/owner/name">
                  <input className={cx(inputCls, 'mono')} value={ghUrl} placeholder="https://github.com/owner/repository" onChange={(e) => setGhUrl(e.target.value)} />
                </Field>
                <Field label="Commit, tag or branch" hint="Defaults to the default branch.">
                  <input className={cx(inputCls, 'mono')} value={ghRef} placeholder="HEAD" onChange={(e) => setGhRef(e.target.value)} />
                </Field>
              </div>
              <p className="text-[12.5px] text-ink-2">
                The .m files of that commit are imported with the same checks as uploads; nothing in the repository is run. The commit SHA and the licence
                file are recorded with the project. Code without an arguments block needs its entry input types set on the project overview.
              </p>
            </div>
          ) : mode === 'upload' ? (
            <>
              <div
                onDragOver={(e) => {
                  e.preventDefault()
                  setDrag(true)
                }}
                onDragLeave={() => setDrag(false)}
                onDrop={(e) => {
                  e.preventDefault()
                  setDrag(false)
                  addFiles(e.dataTransfer.files)
                }}
                className={cx('flex flex-col items-center justify-center rounded border border-dashed px-4 py-8 text-[13px]', drag ? 'border-accent bg-accent-soft' : 'border-line-strong bg-panel')}
              >
                <p className="text-ink-2">Drop .m files here, or</p>
                <Button className="mt-2" onClick={() => input.current?.click()}>Choose files</Button>
                <input ref={input} type="file" multiple accept=".m,.slx" className="hidden" onChange={(e) => addFiles(e.target.files)} />
                <p className="mt-3 text-[12px] text-ink-3">Up to 32 files, 256 KB per .m file. .slx models are inventoried only (experimental).</p>
              </div>
              {files.length > 0 && (
                <table className="data mt-3">
                  <thead><tr><th>File</th><th>Size</th><th></th></tr></thead>
                  <tbody>
                    {files.map((f) => (
                      <tr key={f.name}>
                        <td className="mono">{f.name}</td>
                        <td className="num">{f.size.toLocaleString()} B</td>
                        <td className="text-right"><Button small variant="ghost" onClick={() => setFiles(files.filter((x) => x !== f))}>Remove</Button></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </>
          ) : (
            <div className="space-y-2">
              <Field label="File name">
                <input className={cx(inputCls, 'mono max-w-xs')} value={pasteName} onChange={(e) => setPasteName(e.target.value)} />
              </Field>
              <textarea
                className="mono h-80 w-full rounded border border-line-strong p-2 text-[12.5px] leading-5 focus:border-accent focus:outline-none"
                value={paste}
                spellCheck={false}
                onChange={(e) => setPaste(e.target.value)}
              />
            </div>
          )}
        </Section>

        <ErrorText error={error} />
        {busy && <Notice>{busy}…</Notice>}
        <div className="flex gap-2">
          <Button variant="primary" disabled={!ready || !!busy} onClick={submit}>{mode === 'github' ? 'Import repository and analyse' : 'Create project and analyse'}</Button>
          <Button onClick={() => nav('/app')}>Cancel</Button>
        </div>
      </div>
    </div>
  )
}
