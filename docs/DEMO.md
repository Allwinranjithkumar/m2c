# Walkthrough

This walkthrough uses the bundled FIR filter example (`backend/examples/04_digital_filter`). Start the
server as described in [INSTALL.md](INSTALL.md) and open http://127.0.0.1:8000. Durations are those
observed on the development machine with MATLAB R2023a.

## 1. Pick or create a project

- The **Dashboard** project table lists the eight examples (filter and delete are there too). Open *15-tap FIR filter (digital filter)*.
- **New conversion** creates a project from uploaded `.m` files or pasted code:
  - Upload rules: MATLAB identifier names; 256 KB per file; 32 files and 2 MB per project.
  - Creating the project runs the analysis and opens its result.

## 2. MATLAB analysis

Press **Analyse sources** on the project overview, or open **MATLAB analysis**. The analysis only
parses the source; it runs nothing.

| Tab | What it shows |
|---|---|
| Summary | Verdict, inputs and outputs with their classes and sizes, work estimate, call graph, files, numerical hazards. For the FIR example: *convertible with warnings*, input `x: double 1x128`, one hazard (index `n-k+1` may fall outside the array). |
| Diagnostics | Every finding, with file, line and a suggested alternative. |
| Variables and types | Class and fixed size of each variable. |
| MATLAB functions | Each MATLAB function used and its C mapping. |
| Simulink | Present only when an `.slx` file was uploaded. Inventory only. |
| AI notes | Optional; shows "unavailable" when no API key is configured on the server. |

## 3. Code generation

**Code generation** shows the settings for this conversion: C standard, the C type for MATLAB `double`,
loop counter type, stack or static arrays, target, compiler, index checks, trace comments and the input
check function.

**Generate and compile** queues a job. The page shows the worker's log while the job runs (about 1 s):

```
convert job started on worker ...
generating C
compiling for host (c99, -Wall -Wextra -pedantic)
conversion generated: 3 files, 0 warning(s)
```

| Tab | Content |
|---|---|
| Files | Generated `fir_filter.c`, `fir_filter.h` and `m2c_runtime.h` in a read-only editor; download as zip. |
| Compiler output | Exact command line, warnings and errors. |
| Function mapping | Each MATLAB function and its C function, file and lines. |
| Memory | Static and stack storage per function. |
| Conversion decisions | Why each construct became the C it did, for example index arithmetic or saturating helpers. |

## 4. Code comparison

MATLAB and C side by side. Clicking a MATLAB line highlights the C lines generated from it, and the C
side scrolls to them. Clicking a C line highlights its MATLAB source line.

## 5. Test cases

**Test cases** generates a seeded suite from the input types and validators. For the FIR filter it has
20 cases: nominal, boundary, zero, large magnitude, tiny magnitude, impulse and step patterns, and
invalid inputs that MATLAB must reject because of `mustBeFinite`.

You can add a case by entering values in column-major order. A case with the wrong number of values is
refused. Generated cases cannot be deleted; user cases can.

## 6. Validation

**Validation** offers these references: MATLAB, GNU Octave, or none. With MATLAB selected,
**Run validation**:

1. compiles the generated C with a test harness and index checks;
2. runs all cases in the sandbox;
3. starts MATLAB once to run the original function on the same cases (about 40 s, mostly MATLAB
   start-up);
4. compares the outputs case by case.

Result for the FIR filter: **numerically validated, 20 of 20 cases**.

- Clicking a row shows the full inputs, both outputs, the errors and the explanation.
- The filter shows all cases, failures only, passes only, or cases that were not compared.
- Choosing "None" as the reference gives *executed, not validated*. Nothing is counted as passed.

## 7. Optimization

**Optimization** lists the available rewrites with a description each, the regression reference, and
the targets to measure. A run:

- reports findings for the generated code;
- applies the selected rewrites to a copy and validates both versions on the same cases;
- counts the cases whose outputs are bit-identical between versions;
- times both versions in interleaved rounds, if the code changed;
- measures object size and stack frames per target.

Measured outcomes for this example are in [examples/RESULTS.md](examples/RESULTS.md):

- `licm, cse` does not change the FIR code, so it is not timed.
- `precision_single` changes results. Cases with magnitudes above the float range fail regression, and
  the page says so.

## 8. Reports

**Reports** lists the eight reports. Each can be previewed in a sandboxed frame and downloaded as PDF,
HTML or JSON. The final report combines all of them; each per-example `final_report.pdf` in
`docs/examples/` was produced this way.

## 9. Settings

**Settings** sets the defaults for new runs. It also shows what the worker found (compiler, MATLAB,
Octave, AI) and states the execution safeguards and their limits.

## Example that cannot be converted

*Peak collector (unsupported constructs)* is example 08. Its analysis verdict is **not convertible**:

- the inputs have no `arguments` block;
- it uses `eval`;
- given input types, the analysis also reports the growing array (`peaks(end+1)`), `find` and the
  cell array, each with an alternative.

Because of `eval`, MATLAB is never started for this project. **Generate and compile** is refused with
the reason.
