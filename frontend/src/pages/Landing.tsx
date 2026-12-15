import { Link } from 'react-router-dom'
import { useEnvironment } from '../hooks'
import { DemoBanner } from '../components/DemoBanner'

// Excerpt of the generator's actual output for examples/04_digital_filter/fir_filter.m (m2c 0.9.0,
// default settings). Regenerate it from the workspace to see the full file.
const MATLAB = `function y = fir_filter(x)
arguments
    x (1,128) double {mustBeFinite}
end
h = [0.0021315396 0.0063149441 0 ...];
N = numel(x);
L = numel(h);
y = zeros(1, N);
for n = 1:N
    acc = 0;
    for k = 1:L
        if n - k + 1 >= 1
            acc = acc + h(k) * x(n - k + 1);
        end
    end
    y(n) = acc;
end`

const C = `void fir_filter(const double x[128], double y[128])
{
    static const double h[15] = {0.0021315396, ...};
    int32_t n;  /* loop counter */
    double acc = 0.0;
    int32_t k;  /* loop counter */
    ...
    /* fir_filter.m:14  for n = 1:N */
    for (n = 1; n <= 128; n++) {
        /* fir_filter.m:15  acc = 0; */
        acc = 0.0;
        /* fir_filter.m:16  for k = 1:L */
        for (k = 1; k <= 15; k++) {
            /* fir_filter.m:17  if n - k + 1 >= 1 */
            if ((-k + n + 1) >= 1) {
                /* fir_filter.m:18  acc = acc + h(k) * x(n - k + 1); */
                acc = acc + (h[MC_IDX(k, 15, "h")] * x[MC_IDX(-k + n + 1, 128, "x")]);
            }
        }
        y[n - 1] = acc;
    }
}`

const STAGES: [string, string, string][] = [
  ['Analysis', 'Parses every .m file into a syntax tree, infers classes and fixed sizes from the entry function’s arguments block, builds the call graph and lists unsupported constructs with a suggested rewrite.', 'Analysis report, dependency graph, feasibility verdict'],
  ['Generation', 'A deterministic compiler emits C99 or C11 with fixed-size arrays and no heap allocation. Each statement carries the MATLAB line it came from.', '.c and .h files, function and line traceability map'],
  ['Compilation', 'The output is compiled with -Wall -Wextra -pedantic for the host, plus compile-only checks for Cortex-M4, Cortex-M0 or RV32.', 'Compiler diagnostics, object sizes'],
  ['Execution', 'A test harness runs the generated code in a sandboxed process with CPU, memory and time limits.', 'C outputs for every test case'],
  ['Validation', 'MATLAB runs the original source on the same inputs. Outputs are compared with absolute and relative tolerances; integers must match exactly.', 'Per-case errors, pass or fail with a classified reason'],
  ['Optimization', 'Optional rewrites are applied to a copy, both variants are regression-tested and measured. A change is called faster only when it exceeds measurement noise.', 'Findings, diff, timing, code size and stack per target'],
]

export default function Landing() {
  const env = useEnvironment()
  const e = env.data
  return (
    <div className="min-h-full bg-white">
      <DemoBanner />
      <header className="border-b border-line">
        <div className="mx-auto flex max-w-6xl items-center justify-between px-6 py-3">
          <div className="flex items-center gap-2">
            <img src="/favicon.svg" alt="" className="h-6 w-6" />
            <span className="text-[15px] font-semibold">m2c</span>
            <span className="text-[13px] text-ink-3">MATLAB to embedded C</span>
          </div>
          <nav className="flex items-center gap-5 text-[13px]">
            <a href="#pipeline" className="text-ink-2 hover:text-ink">Pipeline</a>
            <a href="#subset" className="text-ink-2 hover:text-ink">Supported MATLAB</a>
            <a href="#install" className="text-ink-2 hover:text-ink">This installation</a>
            <Link to="/app" className="rounded border border-accent bg-accent px-3 py-1.5 font-medium text-white hover:bg-accent-hover">
              Open workspace
            </Link>
          </nav>
        </div>
      </header>

      <section className="mx-auto grid max-w-6xl gap-10 px-6 pt-12 pb-10 lg:grid-cols-[1fr_1.15fr]">
        <div>
          <h1 className="text-[30px] leading-tight font-semibold">
            Convert MATLAB algorithms to portable embedded C, then check the C against MATLAB.
          </h1>
          <p className="mt-4 max-w-xl text-[15px] text-ink-2">
            m2c analyses a fixed-size subset of MATLAB, generates C without dynamic memory, compiles it for the host
            and for microcontroller targets, and runs both the original MATLAB and the generated C on the same test
            inputs. Every result in the workspace says how far it got: compiled, executed, or numerically validated.
          </p>
          <div className="mt-6 flex gap-3">
            <Link to="/app/new" className="rounded border border-accent bg-accent px-4 py-2 text-[14px] font-medium text-white hover:bg-accent-hover">
              Start a conversion
            </Link>
            <Link to="/app" className="rounded border border-line-strong px-4 py-2 text-[14px] font-medium hover:bg-panel">
              Browse the example projects
            </Link>
          </div>
          <p className="mt-6 max-w-xl text-[13px] text-ink-3">
            AI assistance is optional and limited to explanations and suggestions. It never edits generated code, and
            any suggested MATLAB change goes through the same conversion, compilation and validation.
          </p>
        </div>
        <div className="grid min-w-0 grid-cols-2 overflow-hidden rounded border border-line text-[11.5px]">
          <div className="min-w-0 border-r border-line">
            <div className="border-b border-line bg-panel px-3 py-1.5 text-[12px] font-medium text-ink-2">fir_filter.m</div>
            <pre className="overflow-x-auto px-3 py-2 leading-[1.55]">{MATLAB}</pre>
          </div>
          <div className="min-w-0">
            <div className="border-b border-line bg-panel px-3 py-1.5 text-[12px] font-medium text-ink-2">fir_filter.c (generated, excerpt)</div>
            <pre className="overflow-x-auto px-3 py-2 leading-[1.55]">{C}</pre>
          </div>
        </div>
      </section>

      <section id="pipeline" className="border-t border-line bg-panel">
        <div className="mx-auto max-w-6xl px-6 py-10">
          <h2 className="text-[19px] font-semibold">How a conversion is checked</h2>
          <p className="mt-1 max-w-3xl text-[14px] text-ink-2">
            Steps that execute code run in a separate worker process, never in the web server, with resource limits
            and a source gate that rejects any header beyond math.h, stdint.h, stdbool.h, stddef.h, float.h and limits.h.
          </p>
          <table className="data mt-5 bg-white">
            <thead>
              <tr>
                <th className="w-36">Stage</th>
                <th>What happens</th>
                <th className="w-72">What you get</th>
              </tr>
            </thead>
            <tbody>
              {STAGES.map(([s, w, g]) => (
                <tr key={s}>
                  <td className="font-medium">{s}</td>
                  <td className="text-ink-2">{w}</td>
                  <td className="text-ink-2">{g}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <section id="subset" className="mx-auto grid max-w-6xl gap-10 px-6 py-10 md:grid-cols-2">
        <div>
          <h2 className="text-[17px] font-semibold">Converted</h2>
          <ul className="mt-3 list-disc space-y-1.5 pl-5 text-[14px] text-ink-2">
            <li>Non-complex double, single, int8, int16, int32, uint8, uint16, uint32 and logical scalars, vectors and matrices with sizes fixed at conversion time</li>
            <li>Functions, local functions and multi-file projects; calls specialised by argument types and constant arguments</li>
            <li>if, for, while, switch, break, continue, return; colon ranges; linear and 2-D indexing with end (no logical indexing)</li>
            <li>Element-wise arithmetic with MATLAB integer saturation and rounding, matrix multiply, transpose, A\b for square systems</li>
            <li>80 built-in functions and constants: elementary math, sum, prod, cumsum, min, max, mean, norm, dot, filter, conv, linspace and others</li>
            <li>arguments-block validators, emitted as an input check function</li>
          </ul>
        </div>
        <div>
          <h2 className="text-[17px] font-semibold">Rejected with a diagnostic</h2>
          <ul className="mt-3 list-disc space-y-1.5 pl-5 text-[14px] text-ink-2">
            <li>Arrays that grow or change size, find, sort and other functions whose output size depends on data</li>
            <li>Cell arrays, structs, strings, classes, complex numbers, function handles passed at run time</li>
            <li>Recursion, global and persistent variables, try/catch</li>
            <li>eval, system, file and network I/O; files that use them are also never run as a MATLAB reference</li>
            <li>Simulink models are listed block by block (experimental) but not converted</li>
          </ul>
        </div>
      </section>

      <section id="install" className="border-t border-line">
        <div className="mx-auto max-w-6xl px-6 py-10">
          <h2 className="text-[17px] font-semibold">This installation</h2>
          {!e ? (
            <p className="mt-2 text-[14px] text-ink-3">Querying the server…</p>
          ) : (
            <table className="data mt-3 max-w-3xl">
              <tbody>
                <tr><td className="w-56 text-ink-2">C compiler</td><td>{e.compiler.available ? e.compiler.version : 'not found: generation works, compilation and validation do not'}</td></tr>
                <tr><td className="text-ink-2">MATLAB reference</td><td>{e.matlab.available ? `${e.matlab.version} (${e.matlab.note})` : `not available: results stop at "executed, not validated". ${e.matlab.note}`}</td></tr>
                <tr><td className="text-ink-2">GNU Octave</td><td>{e.octave.available ? `${e.octave.version} (labelled as Octave, not MATLAB)` : 'not installed'}</td></tr>
                <tr><td className="text-ink-2">Compile targets</td><td>{e.targets.join(', ')} (cross targets are compile-only)</td></tr>
                <tr><td className="text-ink-2">AI notes</td><td>{e.ai.available ? `enabled, ${e.ai.model}` : `off: ${e.ai.reason}`}</td></tr>
                <tr><td className="text-ink-2">Execution worker</td><td>{e.worker_mode}</td></tr>
              </tbody>
            </table>
          )}
        </div>
      </section>
      <footer className="border-t border-line bg-panel">
        <div className="mx-auto max-w-6xl px-6 py-4 text-[12.5px] text-ink-3">m2c {e?.m2c ?? ''}. Results shown in the workspace are read from stored build, run and comparison records.</div>
      </footer>
    </div>
  )
}
