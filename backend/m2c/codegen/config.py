from __future__ import annotations

from dataclasses import asdict, dataclass, field


@dataclass
class CodegenConfig:
    c_standard: str = "c99"                 # c99 | c11
    real_type: str = "double"               # C type used for MATLAB double: double | float
    index_type: str = "int32_t"             # loop counter / index type: int32_t | int | int16_t
    local_arrays: str = "stack"             # stack | static  (static makes functions non-reentrant)
    bounds_checks: bool = True              # emit MC_IDX checks, active only with -DM2C_BOUNDS_CHECK
    trace_comments: bool = True             # MATLAB source line above each generated statement
    emit_validate: bool = True              # generate <entry>_validate_inputs() from validators
    function_prefix: str = ""               # prefix for exported C function names
    stack_budget_bytes: int = 8192          # memory constraint used for warnings
    target_compiler: str = "clang"          # clang (bundled) | gcc (if installed)
    target_arch: str = "host"               # host | cortex-m4 | cortex-m0 | riscv32
    optimizations: list = field(default_factory=list)  # licm, cse, strength_reduce, recip_div

    @classmethod
    def from_dict(cls, d: dict | None) -> "CodegenConfig":
        d = dict(d or {})
        known = {f for f in cls.__dataclass_fields__}
        cfg = cls(**{k: v for k, v in d.items() if k in known})
        cfg.validate()
        return cfg

    def validate(self):
        assert self.c_standard in ("c99", "c11"), "c_standard must be c99 or c11"
        assert self.real_type in ("double", "float"), "real_type must be double or float"
        assert self.index_type in ("int32_t", "int", "int16_t"), "index_type must be int32_t, int or int16_t"
        assert self.local_arrays in ("stack", "static"), "local_arrays must be stack or static"
        assert self.target_arch in ("host", "cortex-m4", "cortex-m0", "riscv32"), "unknown target_arch"
        assert self.target_compiler in ("clang", "gcc"), "target_compiler must be clang or gcc"
        assert 256 <= int(self.stack_budget_bytes) <= 16 * 1024 * 1024, "stack budget out of range"
        for o in self.optimizations:
            assert o in ("licm", "cse", "strength_reduce", "recip_div"), f"unknown optimization {o}"
        if self.function_prefix:
            assert self.function_prefix.replace("_", "a").isalnum() and not self.function_prefix[0].isdigit(), \
                "function_prefix must be a C identifier prefix"

    def to_dict(self) -> dict:
        return asdict(self)
