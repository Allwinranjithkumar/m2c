# Architecture

## Goals that shaped the design

1. Generated C is deterministic, readable C99 or C11 with fixed-size arrays. It has no heap, no MATLAB
   runtime and no third-party libraries beyond `<math.h>`, `<stdint.h>`, `<stdbool.h>`, `<stddef.h>`,
   `<float.h>` and `<limits.h>`.
2. Nothing is reported as validated unless all of these hold:
   - the C was compiled;
   - it ran in the sandbox;
   - its outputs were compared case by case with outputs from running the original MATLAB.

   Every status is stored with the evidence that produced it.
3. AI is advisory. The language model explains, suggests and documents. It never writes the C that is
   compiled. A suggested MATLAB change goes back through the same analysis, generation and validation.

## Components

```
 backend/m2c   (engine; no web dependencies)
   matlab/      lexer, parser, AST
   analysis/    semantic (types, fixed sizes, constant folding, specialisation, subset rules)
                analyzer (report: I/O, dependencies, built-ins, hazards, security scan, feasibility)
                builtins (80 supported functions and constants, each with its C mapping and caveats)
                simulink (experimental .slx inventory only)
   codegen/     emitter (typed AST to .c/.h plus line trace map), runtime helpers, config
   toolchain/   compiler (source gate, clang through zig, gcc if installed), sandbox, binsize
   validation/  testgen, harness (C test driver), reference (MATLAB / Octave runner), compare, engine
   optimize/    findings, transforms (LICM, CSE, strength reduction, reciprocal division), measure, engine
   reports/     builder (canonical JSON), render (HTML through Jinja2, PDF through ReportLab)
   ai/          Anthropic API client with structured output (optional)

 backend/app   (FastAPI + SQLAlchemy)
   main.py      HTTP API, serves the built frontend
   worker.py    job runner: the only process that compiles, executes C or starts MATLAB
   services.py  upload validation, settings, analysis, suites, queue
   db.py        models

 frontend      React 19, TypeScript, Tailwind CSS 4, Monaco (bundled locally), TanStack Query
```

### Process separation

The API process never compiles or executes anything. `POST .../convert`, `.../validate` and `.../optimize`
store a `Job` row and return `202`. A worker (`python -m app.worker`) claims jobs with an atomic
`UPDATE ... WHERE status='queued'`. It writes a log and a heartbeat to the job row and stores the results.

There are two ways to run the worker:
- **Same host (default):** the API starts one worker subprocess (`M2C_SPAWN_WORKER=1`).
- **Separate host:** set `M2C_SPAWN_WORKER=0` and run the worker on another host that shares the
  database. This is the recommended deployment when uploaded code comes from people outside your team.

When a worker starts, it recovers jobs whose worker process is no longer alive.

## Supported MATLAB subset (the conversion contract)

The subset follows MATLAB Coder's fixed-size rules, so every size is known at generation time.

- **Files and functions**
  - Function files with one or more functions, and several files per project.
  - Calls with several outputs (`[a, b] = f(x)`).
  - A function is generated again for each distinct set of argument types and constant arguments
    ("specialised").
- **Entry-point inputs**
  - Types come from the `arguments` block (`x (1,64) double {mustBeFinite}`).
  - MATLAB enforces the same validators during reference runs.
  - The generated `<entry>_validate_inputs()` reproduces them.
- **Classes:** `double`, `single`, `int8`, `int16`, `int32`, `uint8`, `uint16`, `uint32` and
  `logical`. Values are non-complex scalars and 2-D fixed-size arrays, stored column-major.
  `int64` and `uint64` are rejected, because MATLAB computes their arithmetic differently and this is
  not reproduced.
- **Statements:**
  - assignment and indexed assignment: scalar, linear, `(r,c)`, and colon ranges of constant length;
  - `if`/`elseif`/`else`, `for`, `while`, `break`, `continue`, `return`;
  - `switch` on numbers.
- **Expressions:**
  - arithmetic and element-wise operators, matrix multiply, transpose;
  - comparisons, and logical operators with short-circuit;
  - ranges, matrix literals, `end` in indices, scalar expansion.

Anything outside the subset is reported with a reason and, where possible, an alternative. Conversion
refuses rather than approximating. This covers:
- cell arrays, structs, strings;
- `eval`, `system` and file I/O;
- growth such as `x(end+1) = v`, and sizes that depend on data;
- `global`, `try`/`catch`;
- implicit expansion between a row and a column;
- logical indexing, `find`.

### Semantic details reproduced in C

- 1-based indices become 0-based; linear indexing is column-major.
- Integer classes saturate and round to nearest, with ties away from zero, so `int16(5)/int16(2) == 3`.
  Mixed integer/double arithmetic is computed in double and converted through generated saturating
  helpers, which is MATLAB's documented rule.
- A `for` range is evaluated once, with an integer trip count.
- `mod`/`rem` follow MATLAB's sign rules; `round` rounds ties away from zero; `fix` rounds toward zero.
- `min`/`max` ignore NaN as MATLAB does.
- Index checks (`MC_IDX`) are compiled in for validation builds (`-DM2C_BOUNDS_CHECK`) and left out of
  deployment builds.

## Validation flow

1. **Test generation** reads the entry point's argument specifications and validators. It produces
   seeded, reproducible cases in named categories: nominal, boundary values, zero, negative, large,
   tiny, patterns, and invalid inputs that must be rejected. Cases aimed at hazards found by the
   analysis are added, for example possible division by zero or domain errors. Users can add their
   own cases.
2. **The C harness** reads the cases from a text file and calls the generated input check, then the
   entry point. It prints outputs with `%.17g`. It is compiled with index checks on and runs in the
   sandbox.
3. **The reference runner** writes a MATLAB script that loads the same cases, calls the original
   function in `try`/`catch`, and prints outputs with `%.17g`. One MATLAB process runs all cases.
   Results are cached by a hash of the sources, the entry point, the cases and the engine.
4. **The comparator** applies per-output rules:
   - integer and logical classes must match exactly;
   - floating point must be within `atol + rtol·|ref|`, measured per element or against the largest
     magnitude;
   - NaN must match NaN, and Inf must match Inf of the same sign.

   Every failure is classified.
5. **Statuses** are kept apart:

   | Status | Meaning |
   |---|---|
   | `not_compiled` | The harness did not compile. |
   | `executed_not_validated` | No reference was available. |
   | `validated` | Every case passed against a reference. |
   | `partially_validated` | Some cases passed, and others failed or had no reference. |
   | `not_validated` | No case passed. |

GNU Octave can be selected as the reference when it is installed. Agreement with Octave is labelled
as such and is not reported as MATLAB validation. Octave was not installed on the development
machine, so this path has not been exercised against a real Octave.

### Known reference differences

- **`mldivide` on singular or rank-deficient systems:** MATLAB chooses the solver by matrix structure
  (example 06 hits its symmetric path); the generated C uses LU with partial pivoting. Results on
  singular inputs differ, and those cases are reported as failures with that classification.
- **Results near the noise floor:** transcendental functions in the C library and in MATLAB can differ
  in the last bit. Such cases are classified `TOLERANCE_EXCEEDED_NOISE_FLOOR`, for example a DFT bin
  whose true value is zero.

## Optimization flow

1. **Findings** are computed on every run: loop-invariant code, repeated subexpressions, divisions by
   constants, small integer powers, double arithmetic on single-precision targets, large stack arrays,
   and initialisation that is overwritten.
2. **Rewrites:** the selected rewrites are applied to a copy of the typed AST and C is generated again.
   The rewrites are `licm`, `cse`, `strength_reduce`, `recip_div`, `precision_single` and
   `static_arrays`.
3. **Regression:** both variants are validated on the same cases with the same cached reference. The
   run also counts the cases whose outputs are bit-identical between the variants.
4. **Timing:**
   - Skipped when the rewrites did not change the code.
   - Otherwise both variants run in five interleaved rounds (A, B, A, B, ...).
   - A change is reported only if every round agrees on the direction, the median change is larger
     than the round-to-round spread of either variant, and it exceeds 3 %.
   - Times are measured on the build server, not on the target.
5. **Size and stack:**
   - Section sizes come from `-Os` objects for each selected target.
   - Stack frames are read from `-O2` assembly. These are estimates from function prologues and do not
     include call depth.

## Sandbox

The untrusted inputs are:
- the uploaded `.m` files, which MATLAB executes to produce reference outputs;
- the generated C, which is compiled from user-controlled source.

| Measure | Implementation |
|---|---|
| Separate process | Every compile, run and MATLAB start is a child of the worker, never of the API process. Each runs in a fresh temporary directory that is deleted afterwards. |
| CPU, memory, process count | Windows: a job object with per-process user time, per-process committed memory, an active process limit (1 for test programs), UI restrictions, and kill-on-close. POSIX: `setrlimit` for CPU, address space, file size and processes, plus a new session. |
| Wall-clock timeout | Enforced by the parent; the whole job or process group is killed. |
| Environment | Minimal environment block (no credentials or database settings); the working directory is the temporary directory. |
| Source gate for C | Before compiling, the source must pass these checks: only allow-listed headers; no computed `#include`, `#pragma`, token pasting (`##`) or trigraphs; no use of deny-listed identifiers such as `system`, `fopen`, sockets, `exec*`, `malloc`, `asm` or `LoadLibrary`. The check also catches non-call uses (function pointers) and runs after line splices are joined. |
| MATLAB scan | Every file is scanned, whether or not it is called. If any file uses `system`, `eval`, `feval`, `web*`, file I/O, `load`/`save` or Java/Python/.NET bridges, MATLAB is never started for that project. |
| Uploads | File names must be a MATLAB identifier plus `.m` or `.slx`. Limits: 256 KB per `.m` file, 20 MB per `.slx`, 32 files and 2 MB per project. NUL bytes are rejected, and the text must be UTF-8 or Windows-1252. |
| Simulink archives | Checks on entry size, total expanded size and compression ratio; any DTD or entity declaration is refused. The archive is only inventoried, never converted. |

Limitations:
- **Network on Windows:** the job object does not block network access. For C, the source gate covers
  this, because the platform generates the C and rejects networking identifiers. For MATLAB, the scan
  covers it.
- **Brokered launches on Windows:** a process can escape the job object if it is launched through a
  broker such as an app execution alias. For example, a venv `python.exe` re-launches the Store Python
  this way. For this reason the compiler is invoked as the bundled `zig.exe` directly, not through
  `python -m ziglang`.
- **Stronger isolation:** run the worker on a separate host, or in a container with networking
  disabled.

These limitations are listed on the Settings page and in every report.

## Persistence

The SQLAlchemy models are in `backend/app/db.py`:

| Group | Models |
|---|---|
| Projects | `Project`, `SourceFile`, `Analysis` |
| Code and tests | `Conversion`, `TestSuite`, `TestCase` |
| Runs | `ValidationRun`, `OptimizationRun`, `ReferenceCache` |
| Operation | `Job`, `Activity`, `Setting`, `AIAdvice` |

- **SQLite** is the default (`backend/data/m2c.db`, WAL mode).
- **PostgreSQL** is used when `DATABASE_URL` is set (`postgresql+psycopg://...`).

PostgreSQL and Docker were not available on the development machine, so SQLite was used for
development and for the test suite. The PostgreSQL path is untested.

## API

All routes are under `/api`. Convert, validate and optimize return `202` with a job; the client polls
`GET /jobs/{id}`.

| Route | Purpose |
|---|---|
| `GET /health`, `GET /environment` | Liveness; compiler, MATLAB, Octave, AI and sandbox status |
| `GET /dashboard` | Counts and recent activity |
| `GET /builtins` | Supported built-in functions with their C mapping |
| `GET/PUT /settings` | Defaults for code generation, validation and optimization |
| `GET/POST /projects`, `GET/PATCH/DELETE /projects/{id}` | Projects |
| `POST /projects/{id}/files` (multipart), `POST /projects/{id}/files/text`, `GET/DELETE /files/{id}` | Source files |
| `POST /projects/{id}/analyze`, `GET /projects/{id}/analysis` | Analysis |
| `POST /projects/{id}/convert`, `GET /projects/{id}/conversions`, `GET /conversions/{id}`, `GET /conversions/{id}/download` | Code generation |
| `POST/GET /projects/{id}/suites`, `GET/DELETE /suites/{id}`, `POST /suites/{id}/cases`, `DELETE /cases/{id}` | Test suites |
| `POST /conversions/{id}/validate`, `GET /projects/{id}/validations`, `GET /validations/{id}` | Validation |
| `POST /conversions/{id}/optimize`, `GET /projects/{id}/optimizations`, `GET /optimizations/{id}` | Optimization |
| `GET /jobs`, `GET /jobs/{id}` | Jobs and logs |
| `GET /reports/kinds`, `GET /projects/{id}/reports/{kind}?format=json|html|pdf` | The eight reports |
| `GET /ai/status`, `POST/GET /projects/{id}/ai` | Optional AI notes |

## AI integration

`m2c/ai` calls the Anthropic Messages API from the server.

| Aspect | Behaviour |
|---|---|
| Model | `claude-opus-5-5`; override with `M2C_AI_MODEL` |
| Request | Effort `medium`; structured JSON output with summary, items, MATLAB line, suggested MATLAB, confidence and caveats |
| Refusals | Server-side fallbacks enabled; refusal and `max_tokens` stop reasons are handled |
| Credentials | `ANTHROPIC_API_KEY` or `ANTHROPIC_AUTH_TOKEN`; the `ant auth login` profile only when `M2C_AI_USE_PROFILE=1`. Never sent to the browser. |
| Without credentials | The feature reports itself unavailable; everything else works |

Answers are stored as `AIAdvice` and labelled advisory everywhere they appear. The AI path was not
exercised against the live API during development, because no credentials were configured on the
development machine.
