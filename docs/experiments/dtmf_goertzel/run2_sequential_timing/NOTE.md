# Run 2: superseded timing method

Kept as evidence. Its validation and optimization results stand, but its MATLAB-versus-C speed-up (1.48x) is
not valid. MATLAB was timed in one window and C in a later one, and this machine's speed drifted between them
by more than the gap. An independent interleaved measurement (`../independent_verification`) and run 3, which
interleaves MATLAB and C in one session, both found the generated C about as fast as MATLAB (0.86x to 0.91x).
See `../SUMMARY.md` for the current results.
