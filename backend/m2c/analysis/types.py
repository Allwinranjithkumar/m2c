from __future__ import annotations

from dataclasses import dataclass

INT_RANGES = {
    "int8": (-128, 127), "int16": (-32768, 32767), "int32": (-2147483648, 2147483647),
    "uint8": (0, 255), "uint16": (0, 65535), "uint32": (0, 4294967295),
}
INT_CLASSES = set(INT_RANGES)
FLOAT_CLASSES = {"double", "single"}
NUMERIC_CLASSES = INT_CLASSES | FLOAT_CLASSES | {"logical"}
UNSUPPORTED_CLASSES = {"int64", "uint64", "char", "string", "cell", "struct", "function_handle"}


@dataclass(frozen=True)
class MType:
    cls: str
    rows: int = 1
    cols: int = 1

    @property
    def numel(self) -> int:
        return self.rows * self.cols

    @property
    def is_scalar(self) -> bool:
        return self.rows == 1 and self.cols == 1

    @property
    def is_vector(self) -> bool:
        return self.rows == 1 or self.cols == 1

    @property
    def is_row(self) -> bool:
        return self.rows == 1

    @property
    def is_int(self) -> bool:
        return self.cls in INT_CLASSES

    @property
    def is_float(self) -> bool:
        return self.cls in FLOAT_CLASSES

    @property
    def is_logical(self) -> bool:
        return self.cls == "logical"

    def with_shape(self, rows: int, cols: int) -> "MType":
        return MType(self.cls, rows, cols)

    def with_cls(self, cls: str) -> "MType":
        return MType(cls, self.rows, self.cols)

    def shape_str(self) -> str:
        return f"{self.rows}x{self.cols}"

    def __str__(self) -> str:
        return f"{self.cls} {self.shape_str()}"

    def to_json(self) -> dict:
        return {"class": self.cls, "rows": self.rows, "cols": self.cols}


def scalar(cls="double") -> MType:
    return MType(cls, 1, 1)


class TypeErrorM(Exception):
    """Raised for MATLAB typing problems; carries a diagnostic code and suggestion."""

    def __init__(self, code: str, message: str, suggestion: str = ""):
        super().__init__(message)
        self.code, self.message, self.suggestion = code, message, suggestion


def arith_class(a: str, b: str) -> str:
    """Result class of a binary arithmetic operation following MATLAB's combination rules."""
    if a in ("char",) or b in ("char",):
        raise TypeErrorM("E_TEXT", "character arrays are not supported in arithmetic")
    if a in INT_CLASSES and b in INT_CLASSES:
        if a != b:
            raise TypeErrorM("E_CLASS_MIX", f"integers of different classes ({a}, {b}) cannot be combined",
                             f"Convert one operand explicitly, e.g. {a}(x)")
        return a
    if a in INT_CLASSES:
        return a
    if b in INT_CLASSES:
        return b
    if "single" in (a, b):
        return "single"
    return "double"


def concat_class(classes: list[str]) -> str:
    ints = [c for c in classes if c in INT_CLASSES]
    if ints:
        # MATLAB uses the leftmost integer class
        return ints[0]
    if "single" in classes:
        return "single"
    if all(c == "logical" for c in classes):
        return "logical"
    return "double"
