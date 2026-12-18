// Thin typed client for the m2c FastAPI backend. All data shown in the UI comes from these calls.

export type Num = number | 'NaN' | 'Inf' | '-Inf' | null

export interface Environment {
  m2c: string
  compiler: { available: boolean; version: string | null; kind: string | null }
  matlab: { available: boolean; version: string | null; path: string | null; note: string }
  octave: { available: boolean; version: string | null; note?: string }
  ai: { available: boolean; model: string; reason: string | null; sdk_version: string | null }
  targets: string[]
  worker_mode: string
  optimization_options: Record<string, string>
}

export interface StageRef {
  id: number
  status: string
  created_at: string
  stale?: boolean
  summary?: ValidationSummary | null
  options?: string[]
  conversion_id?: number
}

export interface ProjectBrief {
  id: number
  name: string
  description: string
  entry: string | null
  example: string | null
  created_at: string
  updated_at: string
  file_count: number
  source_hash: string
  analysis: StageRef | null
  conversion: StageRef | null
  validation: StageRef | null
  optimization: StageRef | null
  files?: SourceFileBrief[]
  entry_inputs?: Record<string, InputType> | null
  source_info?: SourceInfo | null
}

export interface InputType {
  class: string
  rows: number
  cols: number
}

export interface SourceInfo {
  provider: string
  url: string
  owner: string
  repo: string
  ref: string
  commit: string | null
  license_file: string | null
  license_spdx: string
  imported_at: string
  files: { path: string; name: string; bytes: number; sha256: string }[]
  skipped: { path: string; reason: string }[]
}

export interface ExperimentReportRef {
  id: number
  version: number
  created_at: string
  note: string
  record_sha256: string
}

export interface Experiment {
  id: number
  project_id: number
  project: string | null
  title: string
  created_at: string
  status: string
  params: Record<string, unknown>
  job_id: number | null
  brief: {
    conversion_status: boolean | null
    validation_status: string | null
    passed: number | null
    cases: number | null
    speedup_median: number | null
    optimization_verdict: string | null
  } | null
  reports: ExperimentReportRef[]
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  record?: any
}

export interface ExperimentStart {
  title: string
  conversion_id: number
  validation_id: number
  optimization_id?: number | null
  driver_script?: string | null
  bench_case_id: number
}

export interface SourceFileBrief {
  id: number
  name: string
  kind: 'matlab' | 'simulink'
  size: number
  sha256: string
  lines: number | null
  updated_at: string
  content?: string | null
}

export interface Diag {
  severity: 'error' | 'warning' | 'info'
  code: string
  message: string
  file: string
  function: string
  line: number
  col: number
  suggestion: string
}

export interface TypeInfo {
  name: string
  class: string
  rows: number
  cols: number
}

export interface FunctionReport {
  file: string
  is_entry: boolean
  analyzed: boolean
  ok: boolean
  inputs: TypeInfo[]
  outputs: TypeInfo[]
  variables: {
    name: string
    kind: string
    class: string | null
    rows: number | null
    cols: number | null
    constant: unknown
    bytes: number | null
    first_line: number
  }[]
  loops: { line: number; var: string; count: number | null; kind?: string }[]
  complexity: { explicit_loop_iterations: number | null; has_data_dependent_loops: boolean }
  builtins: string[]
  callees: string[]
  validators: Record<string, { name: string; args: unknown[] }[]>
}

export interface AnalysisReport {
  entry: string | null
  entry_candidates: string[]
  files: {
    name: string
    lines: number
    is_script: boolean
    codegen_pragma: boolean
    functions: {
      name: string
      params: string[]
      outputs: string[]
      lines: [number, number]
      primary: boolean
      doc: string
      arguments: { name: string; dims: unknown; class: string | null; validators: string[]; line: number }[]
      calls: string[]
    }[]
  }[]
  dependency_graph: { nodes: { id: string; file: string; primary: boolean }[]; edges: { from: string; to: string }[] }
  functions: Record<string, FunctionReport>
  builtins: { name: string; count: number; support: string; category: string; c_equivalent: string; note: string }[]
  diagnostics: Diag[]
  hazards: { kind: string; function: string; file: string; line: number; message: string; depends_on: string[] }[]
  dynamic_memory: Diag[]
  security: { forbidden_calls: { name?: string; file?: string; line?: number; message?: string }[]; matlab_execution_allowed: boolean }
  feasibility: { status: string; errors: number; warnings: number; hazards: number; summary: string }
  summary: string
}

export interface Analysis {
  id: number
  project_id: number
  created_at: string
  entry: string | null
  status: string
  source_hash: string
  report: AnalysisReport
  simulink: {
    name: string
    error?: string
    blocks?: number
    signal_lines?: number
    block_types?: { type: string; count: number; direct_equivalent: boolean }[]
    types_without_direct_equivalent?: string[]
    sample_times?: string[]
    matlab_function_blocks?: { part: string; code: string }[]
    note?: string
  }[] | null
}

export interface CompileDiag {
  level?: string
  file?: string
  line?: number
  col?: number
  message: string
}

export interface CompileCheck {
  ok: boolean
  target: string
  files: { file: string; ok: boolean }[]
  warnings: CompileDiag[]
  errors: CompileDiag[]
  command: string[]
  compiler: string | null
  seconds: number
  gate_violations: { file: string; line: number; reason: string }[]
}

export interface FunctionMap {
  matlab_function: string
  matlab_file: string
  matlab_lines: [number, number]
  c_function: string
  c_file: string
  c_lines: [number, number]
  signature: string
  inputs: TypeInfo[]
  outputs: TypeInfo[]
  is_entry: boolean
  linkage: string
  memory: { stack_bytes: number; static_bytes: number; rom_bytes: number }
}

export interface Conversion {
  id: number
  project_id: number
  analysis_id: number | null
  created_at: string
  status: string
  config: Record<string, unknown>
  error: { message: string; file?: string; line?: number; function?: string; diagnostics?: Diag[] } | null
  job_id: number | null
  entry_signature: string | null
  source_hash: string
  files?: Record<string, string> | null
  trace?: { c_file: string; c_line: number; m_file: string; m_line: number; function: string }[] | null
  functions?: FunctionMap[] | null
  decisions?: { function: string; file: string; line: number; kind: string; text: string }[] | null
  memory?: {
    per_function: { stack_bytes: number; static_bytes: number; rom_bytes: number }[]
    worst_case_stack_bytes_estimate: number
    static_bytes: number
    rom_bytes: number
    dynamic_allocation: boolean
    stack_budget_bytes: number
    within_budget: boolean
    note: string
  } | null
  compile?: { host: CompileCheck; targets: Record<string, CompileCheck> } | null
  sources?: Record<string, string>
  harness_info?: { entry: string; params: [string, { class: string; rows: number; cols: number }][]; outputs: [string, { class: string; rows: number; cols: number }][] }
}

export interface Job {
  id: number
  kind: 'convert' | 'validate' | 'optimize'
  project_id: number
  target_id: number
  status: 'queued' | 'running' | 'succeeded' | 'failed'
  log: { t: number; msg: string }[]
  error: string | null
  worker: string | null
  created_at: string
  started_at: string | null
  finished_at: string | null
}

export interface InputSpec {
  name: string
  class: string
  rows: number
  cols: number
  lo?: number | null
  hi?: number | null
}

export interface Suite {
  id: number
  project_id: number
  name: string
  created_at: string
  entry: string
  seed: number
  inputs: InputSpec[]
  notes: string[]
  case_count: number
  cases?: TestCaseRow[]
}

export interface TestCaseRow {
  id: number
  case_no: number
  category: string
  description: string
  inputs: Record<string, Num[]>
  expect: 'compare' | 'reject'
  origin: 'generated' | 'user'
}

export interface ValidationSummary {
  status: string
  compiled: boolean
  executed: boolean
  reference_available: boolean
  reference_engine: string
  cases: number
  passed: number
  failed: number
  not_validated: number
  failures_by_class: Record<string, number>
  max_abs_err: Num
  max_rel_err: Num
  max_abs_err_case?: number | null
  max_rel_err_case?: number | null
  max_rel_err_passed?: Num
}

export interface CaseResult {
  id: number
  category: string
  description: string
  expect: string
  inputs: Record<string, Num[]>
  outputs: { name: string; class: string; c: Num[] | null; ref: Num[] | null; max_abs_err?: Num; max_rel_err?: Num; worst_index?: number | null }[]
  status: 'pass' | 'fail' | 'not_validated'
  classification: string | null
  explanation: string
  ref_status: string | null
  c_status: string | null
  max_abs_err?: Num
  max_rel_err?: Num
}

export interface ValidationRun {
  id: number
  conversion_id: number
  suite_id: number | null
  project_id: number
  created_at: string
  status: string
  reference_engine: string
  tolerance: Record<string, number | string>
  summary: ValidationSummary | null
  job_id: number | null
  record?: {
    tolerance: Record<string, number | string>
    harness: { ok: boolean; errors?: CompileDiag[]; warnings?: CompileDiag[] }
    reference: { available: boolean; engine: string; version: string | null; error?: string | null; cached?: boolean; seconds?: number }
    cases: CaseResult[]
    summary: ValidationSummary
    log: { t: number; msg: string }[]
    seconds: number
    suite: { id: number; name: string; seed: number }
  } | null
}

export interface Finding {
  id: string
  category: string
  severity: string
  title: string
  detail: string
  recommendation: string
  function: string
  line: number
  transform: string | null
}

export interface Bench {
  ok: boolean
  best_ns?: number
  median_ns?: number
  reps_ns?: number[]
  iterations_per_rep?: number
  error?: string
}

export interface OptimizationRun {
  id: number
  conversion_id: number
  project_id: number
  created_at: string
  status: string
  options: string[]
  params: Record<string, unknown>
  job_id: number | null
  brief?: { regression_passed: boolean | null; verdict: string | null; findings: number }
  record?: {
    options: string[]
    status: string
    error?: string
    findings: Finding[]
    transform_log?: { pass: string; function: string; line: number; expression?: string; loop_line?: number }[]
    optimized_config?: Record<string, unknown>
    optimized_files?: Record<string, string>
    diff?: Record<string, string>
    regression?: {
      original: ValidationSummary
      optimized: ValidationSummary
      original_cases: { id: number; status: string; classification: string | null; max_abs_err: Num }[]
      optimized_cases: { id: number; status: string; classification: string | null; max_abs_err: Num }[]
      bit_identical_cases: number
      compared_cases: number
      new_failures: number[]
    }
    regression_passed?: boolean
    benchmark?: {
      original: Bench
      optimized: Bench
      comparison: { significant: boolean; change_percent?: number | null; noise_ns?: number | null; noise_percent?: number; rounds?: number; round_ratios?: number[]; verdict: string; reason?: string }
      host: string
      note: string
    }
    code_size?: Record<string, { original: { ok: boolean; total?: Record<string, number>; error?: unknown }; optimized: { ok: boolean; total?: Record<string, number>; error?: unknown } }>
    stack?: Record<string, { original: { ok: boolean; functions?: { function: string; frame_bytes: number; softfloat_double_calls: number }[] }; optimized: { ok: boolean; functions?: { function: string; frame_bytes: number; softfloat_double_calls: number }[] } }>
    memory?: { original: unknown; optimized: unknown }
    log: { t: number; msg: string }[]
    seconds?: number
  } | null
}

export interface Activity {
  id: number
  created_at: string
  project_id: number | null
  project: string | null
  kind: string
  message: string
}

export interface Dashboard {
  counts: Record<string, number>
  validation_status_counts: Record<string, number>
  projects: ProjectBrief[]
  activity: Activity[]
  active_jobs: Job[]
}

export interface Settings {
  codegen: Record<string, unknown>
  validation: { reference_engine: string; abs_tol: number; rel_tol: number; single_abs_tol: number; single_rel_tol: number; rel_mode: string; n_nominal: number; seed: number }
  optimization: { targets: string[]; bench_opt: string }
}

export interface AINote {
  id: number
  created_at: string
  task: string
  model: string
  answer: { summary: string; items: { title: string; detail: string; matlab_line: number | null; suggested_matlab: string | null; confidence: string }[]; caveats: string[] } | null
  error: string | null
  served_by?: string
  usage?: { input_tokens: number; output_tokens: number } | null
}

export class ApiError extends Error {
  status: number
  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}

// Hosted demo (vite build --mode demo): no server. GET requests read responses recorded from a real
// server by backend/scripts/demo_snapshot.py; anything that would change or run something is refused.
export const DEMO = import.meta.env.VITE_DEMO === '1'
export const DEMO_RECORDED: string = import.meta.env.VITE_DEMO_RECORDED ?? ''
export const DEMO_REFUSAL =
  'This hosted demo is read-only: it shows results recorded from a real m2c server and cannot run conversions, validation or optimization.'

// Same mapping as demo_path() in backend/scripts/demo_snapshot.py.
export function demoUrl(url: string): string {
  const [path, query = ''] = url.split('?')
  const q = new URLSearchParams(query)
  q.delete('download')
  let ext = 'json'
  const xr = path.match(/\/experiment-reports\/\d+\/(pdf|docx|json|html|csv-tests|csv-benchmarks)$/)
  if (xr) {
    ext = xr[1].startsWith('csv') ? 'csv' : xr[1]
  } else if (path.includes('/reports/') && q.get('format')) {
    ext = q.get('format')!
    q.delete('format')
  } else if (path.endsWith('/download')) {
    ext = 'zip'
  }
  const key = [...q.entries()].sort(([a], [b]) => a.localeCompare(b)).map(([k, v]) => `${k}=${v}`).join('&').replace(/[^A-Za-z0-9=_-]/g, '_')
  return `/demo${path}${key ? `__${key}` : ''}.${ext}`
}

/** Address of a file served by the API (downloads, reports), mapped to the recorded copy in the demo. */
export function apiHref(url: string): string {
  return DEMO ? demoUrl(url) : url
}

async function request<T>(method: string, url: string, body?: unknown): Promise<T> {
  if (DEMO) {
    if (method !== 'GET') throw new ApiError(403, DEMO_REFUSAL)
    const r = await fetch(demoUrl(url))
    if (!r.ok || !(r.headers.get('content-type') ?? '').includes('json')) throw new ApiError(404, 'This page was not recorded in the hosted demo.')
    return r.json() as Promise<T>
  }
  const init: RequestInit = { method, headers: {} }
  if (body instanceof FormData) {
    init.body = body
  } else if (body !== undefined) {
    init.body = JSON.stringify(body)
    ;(init.headers as Record<string, string>)['Content-Type'] = 'application/json'
  }
  const r = await fetch(url, init)
  if (!r.ok) {
    let msg = `${r.status} ${r.statusText}`
    try {
      const j = await r.json()
      if (typeof j.detail === 'string') msg = j.detail
      else if (Array.isArray(j.detail)) msg = j.detail.map((d: { msg: string; loc: string[] }) => `${d.loc?.slice(1).join('.')}: ${d.msg}`).join('; ')
    } catch {
      /* body was not JSON */
    }
    throw new ApiError(r.status, msg)
  }
  if (r.status === 204) return undefined as T
  return r.json() as Promise<T>
}

export const api = {
  environment: () => request<Environment>('GET', '/api/environment'),
  dashboard: () => request<Dashboard>('GET', '/api/dashboard'),
  projects: () => request<ProjectBrief[]>('GET', '/api/projects'),
  project: (id: number) => request<ProjectBrief>('GET', `/api/projects/${id}`),
  createProject: (name: string, description: string) => request<ProjectBrief>('POST', '/api/projects', { name, description }),
  importGithub: (url: string, ref: string, name?: string) =>
    request<ProjectBrief>('POST', '/api/projects/import/github', { url, ref: ref || 'HEAD', name: name || undefined }),
  experiments: (projectId?: number) => request<Experiment[]>('GET', `/api/experiments${projectId ? `?project_id=${projectId}` : ''}`),
  experiment: (id: number) => request<Experiment>('GET', `/api/experiments/${id}`),
  startExperiment: (pid: number, body: ExperimentStart) =>
    request<{ experiment: Experiment; job: Job }>('POST', `/api/projects/${pid}/experiments`, body),
  createExperimentReport: (eid: number, note: string) =>
    request<{ id: number; version: number; created_at: string; sections: { anchor: string; title: string }[] }>('POST', `/api/experiments/${eid}/reports`, { note }),
  experimentReport: (rid: number) =>
    request<{ id: number; experiment_id: number; version: number; created_at: string; note: string; record_sha256: string; sections: { anchor: string; title: string }[]; bytes: Record<string, number> }>('GET', `/api/experiment-reports/${rid}`),
  patchProject: (id: number, body: Partial<{ name: string; description: string; entry: string; entry_inputs: Record<string, InputType> }>) =>
    request<ProjectBrief>('PATCH', `/api/projects/${id}`, body),
  deleteProject: (id: number) => request<void>('DELETE', `/api/projects/${id}`),
  upload: (id: number, files: File[]) => {
    const fd = new FormData()
    files.forEach((f) => fd.append('files', f, f.name))
    return request<SourceFileBrief[]>('POST', `/api/projects/${id}/files`, fd)
  },
  putText: (id: number, name: string, content: string) => request<SourceFileBrief>('POST', `/api/projects/${id}/files/text`, { name, content }),
  file: (fid: number) => request<SourceFileBrief>('GET', `/api/files/${fid}`),
  deleteFile: (fid: number) => request<void>('DELETE', `/api/files/${fid}`),
  analyze: (id: number, entry?: string) => request<Analysis>('POST', `/api/projects/${id}/analyze`, entry ? { entry } : {}),
  analysis: (id: number) => request<Analysis>('GET', `/api/projects/${id}/analysis`),
  convert: (id: number, config: Record<string, unknown>) =>
    request<{ conversion: Conversion; job: Job }>('POST', `/api/projects/${id}/convert`, { config }),
  conversions: (id: number) => request<Conversion[]>('GET', `/api/projects/${id}/conversions`),
  conversion: (cid: number) => request<Conversion>('GET', `/api/conversions/${cid}`),
  suites: (id: number) => request<Suite[]>('GET', `/api/projects/${id}/suites`),
  suite: (sid: number) => request<Suite>('GET', `/api/suites/${sid}`),
  createSuite: (id: number, body: { seed?: number; n_nominal?: number; name?: string }) => request<Suite>('POST', `/api/projects/${id}/suites`, body),
  addCase: (sid: number, body: { inputs: Record<string, unknown>; description: string; expect: string }) =>
    request<{ id: number; case_no: number }>('POST', `/api/suites/${sid}/cases`, body),
  deleteCase: (caseId: number) => request<void>('DELETE', `/api/cases/${caseId}`),
  validate: (cid: number, body: { suite_id?: number; reference_engine?: string; tolerance?: Record<string, unknown> }) =>
    request<{ validation: ValidationRun; job: Job }>('POST', `/api/conversions/${cid}/validate`, body),
  validations: (id: number) => request<ValidationRun[]>('GET', `/api/projects/${id}/validations`),
  validation: (vid: number) => request<ValidationRun>('GET', `/api/validations/${vid}`),
  optimize: (cid: number, body: { options: string[]; suite_id?: number; reference_engine?: string; targets?: string[] }) =>
    request<{ optimization: OptimizationRun; job: Job }>('POST', `/api/conversions/${cid}/optimize`, body),
  optimizations: (id: number) => request<OptimizationRun[]>('GET', `/api/projects/${id}/optimizations`),
  optimization: (oid: number) => request<OptimizationRun>('GET', `/api/optimizations/${oid}`),
  job: (jid: number) => request<Job>('GET', `/api/jobs/${jid}`),
  jobs: (projectId?: number) => request<Job[]>('GET', `/api/jobs${projectId ? `?project_id=${projectId}` : ''}`),
  settings: () => request<Settings>('GET', '/api/settings'),
  putSettings: (s: Partial<Settings>) => request<Settings>('PUT', '/api/settings', s),
  reportKinds: () => request<{ kind: string; title: string }[]>('GET', '/api/reports/kinds'),
  aiNotes: (id: number) => request<AINote[]>('GET', `/api/projects/${id}/ai`),
  aiAsk: (id: number, task: string) => request<AINote>('POST', `/api/projects/${id}/ai`, { task }),
  builtins: () => request<{ name: string; support: string; category: string; c_equivalent: string; note: string }[]>('GET', '/api/builtins'),
}

export function reportUrl(projectId: number, kind: string, format: 'json' | 'html' | 'pdf', download = false, conversionId?: number) {
  const q = new URLSearchParams({ format })
  if (download) q.set('download', 'true')
  if (conversionId) q.set('conversion_id', String(conversionId))
  return apiHref(`/api/projects/${projectId}/reports/${kind}?${q}`)
}

export type ReportFormat = 'pdf' | 'docx' | 'json' | 'html' | 'csv-tests' | 'csv-benchmarks'

export function experimentReportUrl(rid: number, fmt: ReportFormat, download = false) {
  return apiHref(`/api/experiment-reports/${rid}/${fmt}${download ? '?download=true' : ''}`)
}
