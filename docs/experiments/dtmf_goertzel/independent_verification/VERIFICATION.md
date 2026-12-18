# Independent verification

These checks repeat the experiment's key results without using any platform code. The only data taken from the
platform are the test inputs, in `inputs.txt`, and the platform's stored results being checked. Everything else
was run by hand on the same machine (Windows 11, AMD Ryzen 5 5625U, MATLAB R2023a Update 8).

## Method

1. A fresh `git clone` of https://github.com/inogii/dtmf, checked out at
   `c331cfd5f6b4632899d3d753e7ae7f9c8e4d1289`.
2. `indep_matlab.m` runs from that clone:
   - **`main.m` as published**, plus one variant per test signal. Each variant only changes the data-file line,
     as the repository README instructs.
   - **The original `goertzel.m` on all 386 test inputs**, with each output written using `%.17g`.
   - **`timeit`**, MATLAB's standard timer, 15 times on case 47.
3. `indep_main.c` is a separate test driver, not the platform's harness. It was compiled with the exported
   `generated_c/goertzel.c` and `optimized_c/goertzel.c`, using `-O2 -ffp-contract=off` (the platform's setting)
   and, for comparison, `-ffp-contract=on`.
4. `indep_bench.m` times MATLAB (`timeit`) and the two C programs (5 × 20,000 calls each, median kept) in 21
   rounds inside one MATLAB session, rotating the order every round.
5. `compare.py` compares all of the above with the platform's stored validation record.

## Results

| Check | Result |
|---|---|
| `main.m` as published (TEST_02) | prints `928673541`, the same as the platform's original run |
| README variants | TEST_01 `1234567890#*`, TEST_02 `928673541`, TEST_X1 `915495700`, TEST_X2 `933361714`, TEST_X3 `915439652`, TEST_X4 `973489512` |
| Independent MATLAB vs the platform's MATLAB reference | 0 of 4,632 values differ |
| Independent MATLAB vs the platform's C outputs | 0 of 4,632 values differ |
| Generated C with this driver, `-ffp-contract=off`, vs independent MATLAB | 0 values differ |
| Optimized C with this driver, `-ffp-contract=off`, vs independent MATLAB | 0 values differ |
| Generated C, `-ffp-contract=on` (FMA), vs independent MATLAB | 3,842 values differ in 377 of 386 cases. This confirms why the platform compiles with `-ffp-contract=off` |
| MATLAB time / generated C time, 21 rounds | median 0.91 (range 0.66–1.21); generated C faster in 5 of 21 rounds |
| MATLAB time / optimized C time, 21 rounds | median 1.86 (range 1.46–2.52); optimized C faster in 21 of 21 rounds |
| Optimized C time / generated C time, 21 rounds | median 0.49 (range 0.32–0.59); optimized C faster in 21 of 21 rounds |

These agree with the platform's run 3, which also interleaves MATLAB and C:
- MATLAB time / generated C time: 0.86
- MATLAB time / optimized C time: 1.81
- Optimized C time / generated C time: 0.47

The measurement also caught an error in run 2. Run 2 reported a 1.48× speed-up because it timed MATLAB and C at
different moments. That method was replaced; see `../run2_sequential_timing/NOTE.md`.

All timings are from one x86-64 PC. They say nothing about speed on a microcontroller.

## Reproducing

```
matlab -batch indep_matlab      (with repo/ checked out next to the script)
zig cc -std=c99 -O2 -ffp-contract=off -o run.exe indep_main.c goertzel.c    (in a copy of generated_c/ or optimized_c/)
run.exe inputs.txt > c_generated_out.txt
matlab -batch indep_bench
python compare.py <platform validation json> c_generated_out.txt c_optimized_out.txt
```
