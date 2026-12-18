"""Catalogue of MATLAB functions known to the platform.

Every function the analyzer sees is classified here. `support`:
  supported      - converted to C with MATLAB semantics reproduced (see note for caveats)
  removed        - side-effect-only call (display, timing) removed from C with a warning
  unsupported    - recognised but not converted; conversion stops and an alternative is suggested
  forbidden      - may access the OS, network or files, or evaluate code; MATLAB reference
                   execution is refused for files that use it
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Builtin:
    name: str
    support: str
    category: str
    c_equivalent: str = ""
    note: str = ""


_B: dict[str, Builtin] = {}


def _add(names, support, category, c_eq="", note=""):
    for n in names.split():
        _B[n] = Builtin(n, support, category, c_eq.replace("$", n) if c_eq else "", note)


# ---- supported
_add("abs", "supported", "elementwise math", "fabs / integer abs with saturation")
_add("sqrt exp log log2 log10 sin cos tan asin acos atan sinh cosh tanh", "supported",
     "elementwise math", "$ / $f from <math.h>",
     "Real arguments only. MATLAB returns complex results outside the real domain (e.g. sqrt(-1)); "
     "the generated C returns NaN there. Such cases are reported as domain hazards.")
_add("floor ceil round fix", "supported", "rounding", "floor/ceil/round/trunc",
     "round() rounds half away from zero in both MATLAB and C99.")
_add("sign", "supported", "elementwise math", "inline comparison")
_add("mod rem", "supported", "elementwise math", "fmod with MATLAB sign rules",
     "mod(x,0) = x and rem(x,0) = NaN as in MATLAB. MATLAB's mod also compensates round-off for "
     "near-integer quotients; tiny differences are possible and are measured by validation.")
_add("atan2 hypot power", "supported", "elementwise math", "atan2/hypot/pow")
_add("min max", "supported", "reduction", "loop with NaN-skipping comparison",
     "Forms: min(x), [m,i]=min(x), min(a,b), min(x,[],dim). NaN values are ignored as in MATLAB.")
_add("sum prod mean any all cumsum cumprod diff dot norm", "supported", "reduction", "generated loop",
     "Integer sum/prod accumulate in double and saturate once at the end. norm supports vectors "
     "(2, 1, Inf) and matrices with 'fro'.")
_add("zeros ones eye linspace", "supported", "array construction", "static array initialisation",
     "Sizes must be compile-time constants.")
_add("numel length size isempty isscalar isvector isrow iscolumn", "supported", "size query",
     "compile-time constant")
_add("double single int8 int16 int32 uint8 uint16 uint32 logical", "supported", "type conversion",
     "cast with saturation and rounding for integer classes")
_add("isnan isinf isfinite", "supported", "predicate", "isnan/isinf/isfinite")
_add("fliplr flipud transpose reshape repmat", "supported", "array manipulation", "index remapping",
     "Sizes must be compile-time constants.")
_add("filter", "supported", "signal processing", "direct-form II transposed loop with static state",
     "filter(b, a, x) with zero initial conditions, as MATLAB. Coefficients are normalised by a(1).")
_add("conv", "supported", "signal processing", "full convolution loop",
     "Only the default 'full' shape; u and v must have the same orientation.")
_add("pi eps Inf inf NaN nan true false intmax intmin realmax realmin", "supported", "constant",
     "literal constant")

# ---- removed (side effects only, no influence on outputs)
_add("disp display fprintf printf tic toc drawnow pause beep warning", "removed", "display / timing", "",
     "Has no effect on function outputs. Removed from generated C; listed in the conversion report.")
_add("plot figure subplot hold xlabel ylabel zlabel title legend grid axis stem bar histogram "
     "scatter surf mesh colorbar clc close", "removed", "graphics", "",
     "Graphics are not deployable on embedded targets. Removed from generated C.")

# ---- unsupported with alternatives
_add("error assert", "unsupported", "error handling", "",
     "Runtime errors need a target-specific policy. Replace with an explicit status output, or move "
     "the check into an arguments-block validator (converted to <name>_validate_inputs).")
_add("fft ifft fft2", "unsupported", "signal processing", "",
     "No fixed-size FFT generator yet. Use an explicit DFT loop for small N, or call a target FFT "
     "library (e.g. CMSIS-DSP arm_rfft_fast_f32) from hand-written C.")
_add("inv pinv det eig svd qr lu chol expm", "unsupported", "linear algebra", "",
     "Not generated. For linear systems use A\\b (supported for square fixed-size matrices); "
     "explicit inverses are numerically worse and rarely needed.")
_add("find sort unique ismember cellfun arrayfun", "unsupported", "variable-size result", "",
     "Result size depends on data, which requires dynamic memory. Rewrite with a fixed-size loop "
     "and an explicit count output.")
_add("cell struct fieldnames isfield containers.Map table", "unsupported", "data structures", "",
     "Cells, structs and tables are not supported by the current generator. Pass numeric arrays.")
_add("sprintf num2str str2num str2double strcat strcmp upper lower regexp strrep string char",
     "unsupported", "text", "", "Text processing is not supported for embedded generation.")
_add("rand randn randi rng", "unsupported", "random numbers", "",
     "Random number generation is not reproducible between MATLAB and C. Pass random data as an input.")
_add("interp1 polyfit polyval trapz cumtrapz ode45 ode23 fzero fminsearch integral", "unsupported",
     "numerical library", "",
     "Not generated. polyval can be written as a Horner loop; trapz as an explicit sum.")
_add("nargin nargout varargin varargout exist isa class", "unsupported", "introspection", "",
     "Run-time introspection is not available in generated C.")
_add("bitand bitor bitxor bitshift", "unsupported", "bit operations", "",
     "Planned. Use integer arithmetic for now.")
_add("clear", "unsupported", "workspace", "",
     "Clears workspace variables. It stays inside MATLAB (no system, file or network access), so it does not stop "
     "reference runs, but it has no C equivalent and cannot appear in converted functions.")

# ---- forbidden (security: never executed for reference runs)
_add("system dos unix eval evalin evalc assignin feval builtin perl java javaObject javaMethod "
     "javaArray web webread webwrite websave urlread urlwrite ftp sftp tcpclient tcpip udp udpport "
     "serialport delete rmdir mkdir movefile copyfile fopen fclose fwrite fread fgetl fgets fscanf "
     "save load cd addpath rmpath setenv getenv exit quit mex loadlibrary calllib run str2func "
     "actxserver winopen pyrun pyrunfile parpool batch timer dir ls pwd which input keyboard "
     "dbstop restoredefaultpath savepath userpath genpath fileread fileattrib diary "
     "readmatrix writematrix readtable writetable readcell writecell readlines writelines readstruct "
     "writestruct csvread csvwrite dlmread dlmwrite textscan textread importdata xlsread xlswrite "
     "imread imwrite audioread audiowrite VideoReader VideoWriter h5read h5write h5create ncread ncwrite "
     "memmapfile zip unzip gzip gunzip tar untar matfile tempdir tempname rehash evalinContext inmem "
     "openfig hgload uiimport",
     "forbidden", "system access", "",
     "Accesses the operating system, files, network, or evaluates code. Files using it are never "
     "executed by the reference runner.")


def lookup(name: str) -> Builtin | None:
    return _B.get(name)


def catalogue() -> list[dict]:
    return [b.__dict__ for b in sorted(_B.values(), key=lambda b: (b.support, b.category, b.name))]


SUPPORTED = {n for n, b in _B.items() if b.support == "supported"}
FORBIDDEN = {n for n, b in _B.items() if b.support == "forbidden"}
REMOVED = {n for n, b in _B.items() if b.support == "removed"}
