import Editor, { DiffEditor, type OnMount } from '@monaco-editor/react'
import { useEffect, useRef } from 'react'
import { monaco } from '../monaco'

type IEditor = monaco.editor.IStandaloneCodeEditor

const baseOptions: monaco.editor.IStandaloneEditorConstructionOptions = {
  fontFamily: '"IBM Plex Mono", Consolas, monospace',
  fontSize: 12.5,
  lineHeight: 19,
  minimap: { enabled: false },
  scrollBeyondLastLine: false,
  renderLineHighlight: 'line',
  automaticLayout: true,
  tabSize: 4,
  glyphMargin: false,
  folding: true,
  wordWrap: 'off',
  padding: { top: 6 },
}

export function SourceEditor({ value, language, onChange, height = 520 }: { value: string; language: 'matlab' | 'c'; onChange?: (v: string) => void; height?: number | string }) {
  return (
    <Editor
      height={height}
      language={language === 'c' ? 'cpp' : 'matlab'}
      theme="m2c-light"
      value={value}
      onChange={(v) => onChange?.(v ?? '')}
      options={{ ...baseOptions, readOnly: !onChange }}
    />
  )
}

/** Read-only code view that highlights a set of lines and reports clicks by line number. */
export function TracedView({
  value,
  language,
  highlight,
  reveal,
  onLineClick,
  height = 560,
}: {
  value: string
  language: 'matlab' | 'c'
  highlight: number[]
  reveal?: number | null
  onLineClick?: (line: number) => void
  height?: number | string
}) {
  const ed = useRef<IEditor | null>(null)
  const deco = useRef<monaco.editor.IEditorDecorationsCollection | null>(null)
  const clickRef = useRef(onLineClick)
  clickRef.current = onLineClick

  const onMount: OnMount = (editor) => {
    ed.current = editor as unknown as IEditor
    deco.current = editor.createDecorationsCollection([])
    editor.onMouseDown((e) => {
      const ln = e.target.position?.lineNumber
      if (ln) clickRef.current?.(ln)
    })
    apply()
  }

  const apply = () => {
    if (!deco.current) return
    deco.current.set(
      highlight.map((l) => ({
        range: new monaco.Range(l, 1, l, 1),
        options: { isWholeLine: true, className: 'trace-line', linesDecorationsClassName: 'trace-glyph' },
      })),
    )
  }

  useEffect(apply, [highlight])
  useEffect(() => {
    if (reveal && ed.current) ed.current.revealLineInCenterIfOutsideViewport(reveal)
  }, [reveal, value])

  return (
    <Editor
      height={height}
      language={language === 'c' ? 'cpp' : 'matlab'}
      theme="m2c-light"
      value={value}
      onMount={onMount}
      options={{ ...baseOptions, readOnly: true, domReadOnly: true }}
    />
  )
}

export function CodeDiff({ original, modified, height = 560 }: { original: string; modified: string; height?: number | string }) {
  return (
    <DiffEditor
      height={height}
      language="cpp"
      theme="m2c-light"
      original={original}
      modified={modified}
      options={{ ...baseOptions, readOnly: true, renderSideBySide: true, originalEditable: false }}
    />
  )
}
