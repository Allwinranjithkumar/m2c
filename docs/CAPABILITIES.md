# Capabilities and status

Status labels used below:

| Status | Meaning |
|---|---|
| **Implemented** | Works end to end and is covered by automated tests. |
| **Partial** | Works, with limits that are stated next to it. |
| **Experimental** | Present, but neither complete nor validated. |
| **Not implemented** | Not present. |

## Analysis

| Capability | Status | Notes |
|---|---|---|
| MATLAB lexer and parser (functions, local functions, multi-file, `arguments` blocks, control flow, matrix literals, command syntax detection) | Implemented | Hex/binary literals, classdef, nested functions and scripts are reported, not parsed into the subset |
| Type and fixed-size inference from `arguments` blocks | Implemented | |
| Entry input types stored on the project (for code without an `arguments` block that should not be edited) | Implemented | Used by analysis, conversion, test generation, validation and optimization |
| Preallocation idiom `v(n) = 0` / `v(r, c) = 0` on a new variable | Implemented | When the size is a compile-time constant, at the top level of a function; otherwise reported as dynamic growth |
| Driver and data scripts next to the converted functions | Implemented | Reported as information; never converted. Forbidden calls outside the program reached from the entry are warnings, and those files never reach a MATLAB run |
| Call graph, dependency graph, specialisation by argument types and constants | Implemented | |
| Built-in catalogue | Implemented | 80 supported, plus forbidden and unsupported entries, each with a reason |
| Hazard detection: division, domain (`sqrt`, `log`, `asin`...), integer saturation, singular solves, data-dependent loops | Implemented | Heuristic; it flags where a hazard is possible, not proven |
| Security scan of all files for OS, file, network and eval access | Implemented | MATLAB is never started for a project that fails it |
| Feasibility verdict with blocking diagnostics and suggested alternatives | Implemented | |
| Simulink `.slx` | Experimental | Lists blocks, sample times and MATLAB Function code; does not convert |
| `.mdl` text models, classdef, cell arrays, structs, strings, variable-size data | Not implemented | Reported as unsupported |

## Code generation

| Capability | Status | Notes |
|---|---|---|
| C99/C11 output with fixed-size arrays, no heap, no MATLAB runtime | Implemented | |
| Classes `double`, `single`, `int8`, `int16`, `int32`, `uint8`, `uint16`, `uint32`, `logical` | Implemented | `int64`/`uint64` rejected |
| MATLAB integer semantics (saturation, round to nearest) | Implemented | Verified against MATLAB on example 07 |
| Matrix multiply, transpose, `mldivide` (LU with partial pivoting), reductions, element-wise maths | Implemented | `mldivide` differs from MATLAB on singular systems (see example 06) |
| Options: C standard, real type, loop counter type, stack or static arrays, index checks, trace comments, input validation function, name prefix, stack budget | Implemented | |
| Line-level traceability, MATLAB to C | Implemented | Comments in C and a stored map; shown on the Code comparison page |
| Host compile with `-Wall -Wextra -pedantic -ffp-contract=off` | Implemented | All seven convertible examples compile with zero warnings, as double and as float |
| Cross compile for Cortex-M4, Cortex-M0, RV32 | Partial | Compile-only with the bundled clang; nothing is executed on, or simulated for, these targets |
| GCC as compiler | Partial | Used when installed; not installed on the development machine, so untested |
| Index arithmetic in integers | Partial | Indices and comparisons built from loop counters and integer constants (`x(n - k + 1)`, `if n - k >= 1`) use integer arithmetic. Other index expressions, such as indices read from data, go through the real type and are converted |

## Validation

| Capability | Status | Notes |
|---|---|---|
| Seeded test generation from types, validators and hazards; user-added cases | Implemented | |
| C harness with index checks, run in the sandbox | Implemented | |
| MATLAB reference runs, with results cached by source, entry point, cases and engine | Implemented | Tested with MATLAB R2023a |
| Exact comparison for integers; atol/rtol for floating point; NaN/Inf rules; failure classification | Implemented | |
| Statuses kept apart: compiled, executed, validated, partially validated, not validated | Implemented | |
| Mutation check: tampered C is detected | Implemented | Automated test |
| GNU Octave as reference | Partial | Code path present; Octave not installed, so untested |
| Validation on the target hardware | Not implemented | |

## Optimization

| Capability | Status | Notes |
|---|---|---|
| Findings (loop invariants, repeated subexpressions, divisions by constants, powers, double on float targets, large stack arrays, overwritten initialisation) | Implemented | |
| Rewrites: `licm`, `cse`, `strength_reduce`, `recip_div`, `precision_single`, `static_arrays` | Implemented | `strength_reduce`, `recip_div` and `precision_single` can change results; regression shows by how much |
| Regression of both variants on the same cases, plus a bit-identity count | Implemented | |
| Timing with interleaved rounds and a significance rule | Implemented | Host only |
| Code size per target (`-Os`), stack frame per function (`-O2` assembly) | Partial | Frame sizes come from function prologues; call depth is not included |
| Cycle-accurate timing on targets | Not implemented | |

## Reports

| Capability | Status | Notes |
|---|---|---|
| Analysis, conversion, validation, optimization, limitations, unsupported functions, traceability and final reports | Implemented | |
| JSON, HTML and PDF formats | Implemented | Built when requested, from stored records |

## Platform

| Capability | Status | Notes |
|---|---|---|
| Web interface: dashboard (with the project list), new conversion, project overview, analysis, code generation, code comparison, validation, test cases, optimization, reports, settings | Implemented | |
| Jobs run in a separate worker process; database queue | Implemented | |
| Sandbox: Windows job object or POSIX rlimits, timeouts, temporary directories, minimal environment | Implemented | No network isolation on Windows (see ARCHITECTURE.md) |
| Upload validation and limits | Implemented | |
| Import from a public GitHub repository at a commit, tag or branch | Implemented | Archive from GitHub only, 20 MB cap, same file checks as uploads; commit SHA and licence recorded |
| Engineering experiments: original driver run in MATLAB, MATLAB and C timings on the same input, error metrics (MAE, RMSE, max absolute and relative), memory and size, strict compile and clang static analysis | Implemented | Timings on the build host only. The original driver runs only if no project file has forbidden calls |
| Engineering reports in PDF, DOCX, JSON and CSV, with kept versions | Implemented | Rendered from the stored experiment record |
| SQLite | Implemented | |
| PostgreSQL | Partial | Supported through `DATABASE_URL`; untested |
| Container sandbox (Docker) | Not implemented | Docker was not available |
| AI notes (explanations, unsupported-function alternatives, optimization ideas, report text) | Partial | Implemented against the Anthropic SDK with structured output. Without credentials it reports itself unavailable. Not exercised against the live API, because no credentials were configured. |
| User accounts, authentication, authorisation | Not implemented | Run on a trusted network only, or put it behind an authenticating reverse proxy |
| Rate limiting | Not implemented | |
