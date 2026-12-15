# Existing-project research report

Date of investigation: 2026-12-15. Every repository marked "inspected" was cloned and its source,
tests and licence file were read; statements are based on the code, not only the README.

## Summary of decision

No investigated project can be reused as the conversion engine of this platform without either a
licence problem or a fundamental mismatch with embedded requirements (static memory, no runtime
library, portable C99). The platform therefore implements its own deterministic MATLAB-subset
front end, semantic analyser and C emitter in Python, and reuses open-source *tooling* around it:

| Reused component | Licence | Role in this platform |
|---|---|---|
| Clang 22 via the `ziglang` PyPI package | MIT (Zig) / Apache-2.0 with LLVM exception (Clang) | C compiler for compile checks, validation builds, benchmarks |
| MATLAB R2023a (locally licensed) | Commercial, user's own licence | Reference execution for differential validation |
| NumPy | BSD-3 | Test-data generation and numeric comparison |
| FastAPI, SQLAlchemy, Pydantic, Uvicorn | MIT / MIT / MIT / BSD-3 | Backend service and persistence |
| ReportLab | BSD-3 | PDF report generation |
| Anthropic Python SDK | MIT | Optional AI explanations (advisory only) |
| React, Vite, Tailwind CSS, Monaco Editor | MIT | Front end |

## Repository evaluations

### 1. QSPcc — https://github.com/cosbi-research/QSPcc (inspected)

| Field | Finding |
|---|---|
| Purpose | Translates MATLAB models (mainly ODE-based systems-biology models) to C or R for faster simulation. |
| Architecture | Java 8. ANTLR 3 grammar (`frontends/MatlabFrontend/matlab.g`) → AST → type-inference middle end (`middleend/`) → `CBackend` and `RBackend`. The C backend emits code against bundled `matrixLib.c` / `memoryLib.c` and links GSL, BLAS and SUNDIALS (CVODE) via Makefile templates. |
| Reusable modules | The ANTLR grammar is a useful reference for MATLAB lexing corner cases (transpose vs. string quote, whitespace inside matrix literals, command syntax). Type-inference ideas in the middle end. |
| Limitations | Generated C relies on heap allocation through its memory library and on GSL/SUNDIALS; not suitable for MCU targets without an OS heap. Focused on ODE models; no differential-validation framework against MATLAB; Java/ANTLR3 toolchain. Last commit 2026-06-25, so it is maintained at a low rate. |
| Licence | BSD 3-Clause. Reuse permitted with attribution. |
| Integration | Could be run as an external translator, but its output would fail this platform's "no dynamic memory, no third-party runtime" rules. |
| Recommendation | **Develop independently**, using the grammar only as a design reference. No QSPcc code is copied. |

### 2. matlab_llvm — https://github.com/CyberdyneCorp/matlab_llvm (inspected)

| Field | Finding |
|---|---|
| Purpose | Large C++20 MATLAB compiler: lexer, parser, semantic analysis, MIR, MLIR lowering, and emitters for LLVM IR, C, C++, Python, TypeScript, SystemVerilog and GPU kernels; also a REPL, DAP debugger and LSP. |
| Architecture | `lib/{Lex,Parse,Sema,MIR,MLIR}`; C emission in `lib/MLIR/Passes/EmitC.cpp` (about 6,000 lines). Non-trivial programs call into `runtime/matlab_runtime.{h,cpp}`, which uses heap-allocated `matlab_mat` objects. A FastAPI `server/` with rlimit plus bubblewrap/firejail/nsjail sandboxing (`server/jail.py`). |
| Test infrastructure | About 3,700 files in `test/Run` (programs with expected stdout) and golden-file tests for C emission (`test/EmitC/*.c.expected`). Many programs are marked `skip-emit-c` (for example `ant_catalog.skip-emit-c`: "Handle classdef — LLVM lane is the source of truth"), so C emission covers a narrower subset than the README badges suggest. |
| Generated C quality | Scalar programs give clean C (`test/EmitC/if_slot.c.expected`). Matrix programs depend on the C++ runtime and dynamic memory. |
| Dependencies | LLVM/MLIR 22, CMake, Ninja; documented platforms are macOS and Linux only. |
| Licence | **No licence file in the repository and no licence statement in the README.** By default that means all rights reserved: the code cannot legally be copied, modified or redistributed. |
| Integration | Not legally possible beyond reading it for ideas. Even with a licence, the LLVM/MLIR build requirement and the heap-based runtime conflict with the embedded goals. |
| Recommendation | **Develop independently.** Its sandbox design (rlimits, optional OS jail, a self-test that reports when the jail cannot engage) informed this platform's sandbox status reporting. No code was copied. |

### 3. MATLAB_Integration_with_C — https://github.com/mathworks/MATLAB_Integration_with_C (inspected)

| Field | Finding |
|---|---|
| Purpose | MathWorks example collection: calling MATLAB Coder-generated C from C/C# applications, MEX integration, and a Windows GUI that uses a generated DLL (`filter_bode` example). |
| Architecture | Visual Studio / Dev-C++ projects, prebuilt DLLs and executables, and the `.m` sources with `C_codegen.m` scripts that call MATLAB Coder. Not a translator. |
| Reusable modules | The workflow it shows (entry-point function with typed inputs, generated `.c/.h`, a separate C harness) matches the structure adopted here: typed entry points via `arguments` blocks and a generated, separate test harness. |
| Limitations | Requires MATLAB Coder for the code generation itself. Contains binaries. Last commit 2024-07-10. |
| Licence | BSD-style, but clause 3 limits use to "in conjunction with MathWorks products and service offerings". |
| Integration | Used only as a workflow reference. |
| Recommendation | **Reference only.** No code is copied. |

### 4. MISS_HIT — https://github.com/florianschanda/miss_hit (licence and package checked)

| Field | Finding |
|---|---|
| Purpose | MATLAB/Octave static-analysis framework in Python: lexer, parser, style checker, metrics, linter. |
| Reusable modules | A mature Python MATLAB parser (`miss_hit_core`). |
| Licence | `miss_hit_core` is GPL-3.0-or-later; `mh_lint` is AGPL. Linking it into this platform would put the whole backend under GPL/AGPL obligations. |
| Recommendation | **Not integrated.** It could be offered as an optional, separately installed linter invoked as an external process. |

### 5. tree-sitter-matlab — https://github.com/acristoffers/tree-sitter-matlab (licence checked)

| Field | Finding |
|---|---|
| Purpose | Tree-sitter grammar for MATLAB, published on PyPI. |
| Licence | MIT. |
| Fit | It produces a concrete syntax tree suited to editors; semantic lowering would still have to be written, and error recovery deliberately accepts invalid input, which is the opposite of what a code generator needs. |
| Recommendation | **Candidate for a future cross-check parser** (parse every file with both front ends and flag disagreements). Not used yet. |

### 6. SMOP — https://github.com/victorlei/smop and matlab2cpp — https://github.com/sergeyn/matlab2cpp (checked)

SMOP translates MATLAB to Python (PLY parser, runtime emulation; MIT per PyPI metadata).
matlab2cpp targets C++ with Armadillo and is marked unmaintained. Neither emits embedded C and both
depend on runtime libraries. **Not integrated.**

### 7. Other relevant technology

| Technology | Decision |
|---|---|
| MATLAB Coder / Embedded Coder | The industry reference for this task, but separately licensed. Its rules (fixed-size types declared per entry point, no size changes, `%#codegen`) are mirrored by this platform's subset rules so that a function accepted here is usually also Coder-compatible. |
| GNU Octave (GPL-3) | Supported as an optional *external* reference executable, run as a separate process (no linking). Not installed on the development machine; results would be labelled "Octave reference", never "MATLAB validated". |
| Cppcheck (GPL-3) | Could be run as an external process on generated C; not bundled. |
| Hypothesis (MPL-2.0) | Considered for property-based testing. The platform needs reproducible, stored test vectors that MATLAB can also execute, so it uses seeded NumPy generation instead. |
| Simulink `.slx` | `.slx` is an OPC zip containing XML. Converting Simulink semantics (solvers, sample times, block libraries) is out of scope; the platform only reads the block inventory of uploaded `.slx` files (experimental) and reports them as not convertible. |

## Sources

- https://github.com/cosbi-research/QSPcc
- https://github.com/CyberdyneCorp/matlab_llvm
- https://github.com/mathworks/MATLAB_Integration_with_C
- https://florianschanda.github.io/miss_hit/index.html and https://pypi.org/project/miss-hit-core
- https://pypi.org/project/tree-sitter-matlab and https://awesome.ecosyste.ms/projects/github.com%2Facristoffers%2Ftree-sitter-matlab
- https://github.com/victorlei/smop, https://libraries.io/pypi/smop
- https://github.com/sergeyn/matlab2cpp
