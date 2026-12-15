// Monaco is bundled locally (no CDN). Only the base editor worker is needed: MATLAB and C get
// Monarch tokenizers, which run on the main thread.
import { loader } from '@monaco-editor/react'
import * as monaco from 'monaco-editor/editor/editor.api'
import 'monaco-editor/languages/definitions/cpp/register'
import EditorWorker from 'monaco-editor/editor/editor.worker?worker'

;(self as unknown as { MonacoEnvironment: unknown }).MonacoEnvironment = {
  getWorker: () => new EditorWorker(),
}

monaco.languages.register({ id: 'matlab', extensions: ['.m'] })
monaco.languages.setLanguageConfiguration('matlab', {
  comments: { lineComment: '%', blockComment: ['%{', '%}'] },
  brackets: [
    ['(', ')'],
    ['[', ']'],
    ['{', '}'],
  ],
  autoClosingPairs: [
    { open: '(', close: ')' },
    { open: '[', close: ']' },
    { open: '{', close: '}' },
    { open: '"', close: '"' },
  ],
})
monaco.languages.setMonarchTokensProvider('matlab', {
  keywords: [
    'function', 'end', 'if', 'elseif', 'else', 'for', 'while', 'switch', 'case', 'otherwise', 'break',
    'continue', 'return', 'arguments', 'global', 'persistent', 'try', 'catch', 'parfor', 'spmd', 'classdef',
  ],
  tokenizer: {
    root: [
      [/%\{/, 'comment', '@block'],
      [/%.*$/, 'comment'],
      [/[a-zA-Z_]\w*/, { cases: { '@keywords': 'keyword', '@default': 'identifier' } }],
      [/\d+\.?\d*([eE][-+]?\d+)?/, 'number'],
      [/\.\d+([eE][-+]?\d+)?/, 'number'],
      [/"([^"]|"")*"/, 'string'],
      [/(?<=[=(,;\s[{]|^)'([^']|'')*'/, 'string'],
      [/[[\](){}]/, '@brackets'],
      [/[-+*/\\^<>=~&|:.']+/, 'operator'],
    ],
    block: [
      [/%\}/, 'comment', '@pop'],
      [/.*/, 'comment'],
    ],
  },
})

monaco.editor.defineTheme('m2c-light', {
  base: 'vs',
  inherit: true,
  rules: [
    { token: 'comment', foreground: '5f7a5f' },
    { token: 'keyword', foreground: '1c4f8f', fontStyle: 'bold' },
    { token: 'number', foreground: '8a4b08' },
    { token: 'string', foreground: '7a2e8a' },
  ],
  colors: {
    'editor.background': '#ffffff',
    'editorLineNumber.foreground': '#9aa4b0',
    'editor.lineHighlightBackground': '#f3f6f9',
    'editorGutter.background': '#f7f8fa',
  },
})

loader.config({ monaco })

export { monaco }
