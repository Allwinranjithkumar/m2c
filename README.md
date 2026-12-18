# m2c: MATLAB to embedded C

m2c converts a fixed-size subset of MATLAB into portable C99/C11 with no heap allocation, and then
checks the C. It compiles the generated code, runs it on generated and user-supplied test cases in a
sandbox, and compares every output with the original MATLAB run on the same inputs. Results are
labelled by how far they got: compiled, executed, or numerically validated.

The conversion itself is a deterministic compiler written for this project; no language model is
involved in it. An optional AI feature (Anthropic API, server-side key) explains code and suggests
MATLAB changes. Its output is labelled advisory, and any change it suggests goes through the same
conversion and validation.

## Start here

| | |
|---|---|
| Install and run | [docs/INSTALL.md](docs/INSTALL.md) |
| Walkthrough of the web interface | [docs/DEMO.md](docs/DEMO.md) |
| What is implemented, partial, experimental or missing | [docs/CAPABILITIES.md](docs/CAPABILITIES.md) |
| Design, MATLAB subset, sandbox, validation and optimization rules | [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) |
| Survey of existing projects and licences | [docs/RESEARCH.md](docs/RESEARCH.md) |
| Interface design audit against the brief's prohibited patterns | [docs/DESIGN_AUDIT.md](docs/DESIGN_AUDIT.md) |
| Results of the eight examples, measured against MATLAB R2023a | [docs/examples/RESULTS.md](docs/examples/RESULTS.md) |
| Real-project experiment: DTMF decoder from GitHub converted, validated against MATLAB, benchmarked | [docs/experiments/dtmf_goertzel/SUMMARY.md](docs/experiments/dtmf_goertzel/SUMMARY.md) |
| Narrated walkthrough video (5 min 50 s) | [video/m2c_walkthrough.mp4](video/m2c_walkthrough.mp4) |
| Project brief for clients (PDF, 7 pages) | [docs/m2c_project_brief.pdf](docs/m2c_project_brief.pdf) |

```powershell
cd backend
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
cd ..\frontend
npm install
npm run build
cd ..\backend
.venv\Scripts\python -m uvicorn app.main:app --port 8000      # open http://127.0.0.1:8000
```

## Engineering experiments

The **Engineering reports** page runs an experiment on one conversion and renders a versioned report
(PDF, DOCX, JSON, CSV) from the stored results:

- **Original run:** the project's own driver script runs in MATLAB with warm-up and timed repetitions.
- **Timing:** MATLAB, the generated C and the optimized C are timed on the same input.
- **Error metrics:** MAE, RMSE, and maximum absolute and relative error, per case and per test category.
- **Memory and size:** process memory, object sizes and stack frames are measured.
- **Quality checks:** a strict-warning compile and the clang static analyzer, checked with a planted defect.

`backend/scripts/experiment_dtmf.py` reproduces the full experiment on
[inogii/dtmf](https://github.com/inogii/dtmf) through the API, from the GitHub import to the report.
`backend/scripts/export_experiment.py` writes every deliverable to a folder.

## Hosted demo

`frontend/vercel.json` deploys a read-only demo (import the `frontend` folder as the Vercel project root): the real interface over API responses recorded from a running
server (MATLAB R2023a, clang 22.1.8) and stored in `frontend/public/demo`. A banner on every page says
so, and anything that would convert, validate or optimize is refused, because a static host cannot run
the worker, the compiler or MATLAB. To refresh the recording, start the server and run

```powershell
backend\.venv\Scripts\python backend\scripts\demo_pipeline.py
backend\.venv\Scripts\python backend\scripts\demo_snapshot.py
```

then commit `frontend/public/demo` and `frontend/.env.demo`. `npm run build:demo` builds the same site
locally.

## Repository layout

```
backend/
  m2c/        conversion engine: parser, analysis, C generation, compiler and sandbox,
              validation, optimization, reports, AI client
  app/        FastAPI service, worker process, database models
  examples/   eight MATLAB example projects (loaded into the database on first start)
  tests/      pytest suite (unit, integration, security, API, mutation, MATLAB differential)
  scripts/    run_examples.py: runs every example through the full workflow
frontend/     React + TypeScript + Tailwind + Monaco web interface
docs/         documentation and stored example results (generated C, reports, summaries)
```

## Limits

These limits matter most. The full list is in [docs/CAPABILITIES.md](docs/CAPABILITIES.md), and every
report repeats it.

- **MATLAB subset only:** fixed sizes and non-complex numeric and logical classes, without `int64`.
  Cell arrays, structs, strings, growing arrays and data-dependent sizes are rejected with a reason.
- **Reference validation needs MATLAB.** Without MATLAB, the C code runs but nothing is reported as
  validated. The GNU Octave path exists but has not been tested.
- **Cross-compilation only for Cortex-M4, Cortex-M0 and RV32:** the code is compiled for these
  targets but never executed. Execution times are measured on the build host.
- **No authentication.** Run the service on a trusted network or behind an authenticating proxy. On
  Windows the sandbox limits CPU time, memory and process count, but does not block network access.
