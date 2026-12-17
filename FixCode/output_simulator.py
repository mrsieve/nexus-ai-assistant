"""
FixCode/output_simulator.py
─────────────────────────────
R4: predicts what the code's print() calls will show.

The user's code is never run with exec()/eval(). This module walks the
syntax tree and carries out only a small, safe part of Python itself:
variables, if/elif/else, for/while, functions, classes, lists, dicts,
strings and a fixed list of builtins and methods. No files, no input, no imports
(except a few math functions).

Three things can happen besides a normal result:
  - A value the app can't know (input(), files, random ...)
    becomes UNKNOWN and prints as "?". If a condition or a loop depends
    on one, NOTE_UNKNOWN is shown instead of guessing a branch.
  - Code that would really crash ends with the error Python would show.
  - Endless or very long code stops at a fixed limit (NOTE_LIMIT).
"""

import ast
import builtins
import math
import operator
import re
from typing import Any, Callable, Dict, List, Optional, Set

NOTE_UNKNOWN = "? (អាស្រ័យលើតម្លៃដែល App មិនអាចដឹង ឧ. input())"
NOTE_LIMIT = "... (loop វែងពេក ឬមិនចេះចប់ : App បញ្ឈប់ត្រឹមនេះ)"

# Limits, so pasted code can't freeze the app or eat all the memory.
_MAX_STEPS = 50_000
_MAX_LINES = 200
_MAX_DEPTH = 40            # nested function calls
_MAX_SIZE = 100_000        # items or characters in one value
_MAX_INT_BITS = 12_000     # under Python's 4300-digit str() limit
_MAX_POW_EXPONENT = 1000


class _Unknown:
    """A value that can't be worked out; shown as "?"."""
    def __repr__(self) -> str:
        return "?"


UNKNOWN = _Unknown()


class _Signal(Exception):
    """Base for this module's own control flow (never the user's errors)."""


class _Stop(_Signal):
    """End the simulation, showing a note as the last output line."""
    def __init__(self, note: str) -> None:
        super().__init__(note)
        self.note = note


class _Break(_Signal):
    pass


class _Continue(_Signal):
    pass


class _Return(_Signal):
    def __init__(self, value: Any) -> None:
        super().__init__()
        self.value = value


class _UserError(_Signal):
    """An error the user's code would really raise."""
    def __init__(self, error: Exception) -> None:
        super().__init__()
        self.error = error


class _Lazy(list):
    """Result of map()/filter()/zip()...: loops like a list, but printing
    it does not show the items."""
    def __repr__(self) -> str:
        return "?"
    __str__ = __repr__


class _Function:
    """A def or lambda written by the user."""
    def __init__(self, name: str, node: Any, env: "_Env",
                 defaults: List[Any], kw_defaults: List[Any]) -> None:
        self.name, self.node, self.env = name, node, env
        self.defaults, self.kw_defaults = defaults, kw_defaults
        self.owner: Any = None              # the class it was written in

    def __repr__(self) -> str:
        return "?"


class _Method:
    """obj.method: a function together with the object it was taken from."""
    def __init__(self, fn: _Function, owner: Any) -> None:
        self.fn, self.owner = fn, owner

    def __repr__(self) -> str:
        return "?"


class _Decorated:
    """A @staticmethod, @classmethod or @property inside a class."""
    def __init__(self, kind: str, fn: _Function, setter: Any = None) -> None:
        self.kind, self.fn, self.setter = kind, fn, setter


class _Super:
    """super(): looks names up in the classes after `after`."""
    def __init__(self, after: Any, owner: Any) -> None:
        self.after, self.owner = after, owner


class _Instance:
    """Base of every simulated class.

    A class in the user's code becomes a real, empty Python class with the
    same name and parents, so isinstance(), printing and error messages
    behave as usual. Its contents are kept apart in `nexus_vars` and are
    only ever carried out by the simulator."""
    nexus_vars: Dict[str, Any] = {}

    def __repr__(self) -> str:
        return f"<__main__.{type(self).__name__} object at 0x0>"


def _is_class(value: Any) -> bool:
    """True for a class written in the user's code."""
    return isinstance(value, type) and "nexus_vars" in vars(value) and value is not _Instance


def _is_object(value: Any) -> bool:
    """True for an object made from a class in the user's code."""
    return _is_class(type(value))


def _mangle_private_names(tree: ast.AST) -> None:
    """Rename __name to _Class__name inside classes, like Python does."""
    classes = [n for n in ast.walk(tree) if isinstance(n, ast.ClassDef)]
    for cls in reversed(classes):               # inner classes first
        prefix = "_" + cls.name.lstrip("_")
        for part in cls.body:
            for node in ast.walk(part):
                for field in ("attr", "id", "name"):
                    name = getattr(node, field, None)
                    if (isinstance(name, str) and name.startswith("__")
                            and not name.endswith("__")):
                        setattr(node, field, prefix + name)


class _Env:
    """One scope of variables, with a link to the scope around it."""
    def __init__(self, parent: Optional["_Env"] = None) -> None:
        self.vars: Dict[str, Any] = {}
        self.parent = parent
        self.globals: Set[str] = set()      # names declared `global`
        self.locals: Set[str] = set()       # names a function assigns
        self.method: Any = None             # (class, object) inside a method
        self.is_class = False

    def root(self) -> "_Env":
        env = self
        while env.parent is not None:
            env = env.parent
        return env

    def target(self, name: str) -> "_Env":
        return self.root() if name in self.globals else self


_TYPES = {"int": int, "float": float, "str": str, "bool": bool, "list": list,
          "tuple": tuple, "set": set, "dict": dict}
_ERRORS = {name: getattr(builtins, name) for name in (
    "Exception", "ValueError", "TypeError", "ZeroDivisionError", "IndexError",
    "KeyError", "NameError", "AttributeError", "RuntimeError", "LookupError",
    "ArithmeticError", "OverflowError", "AssertionError", "UnboundLocalError",
    "FileNotFoundError", "OSError", "NotImplementedError", "StopIteration")}
def _type(value: Any) -> Any:
    """type(value) for ordinary values; UNKNOWN for this module's own ones."""
    if (value is None or type(value) in (*_TYPES.values(), range)
            or _is_object(value) or isinstance(value, Exception)):
        return type(value)
    return UNKNOWN


_FUNCTIONS: Dict[str, Callable[..., Any]] = {
    "type": _type,
    "len": len, "sum": sum, "min": min, "max": max, "abs": abs, "round": round,
    "sorted": sorted, "any": any, "all": all, "chr": chr, "ord": ord,
    "bin": bin, "hex": hex, "oct": oct, "divmod": divmod, "range": range,
    "isinstance": isinstance, "issubclass": issubclass, "repr": repr,
    "iter": iter, "next": next,
    "enumerate": lambda *a, **k: _Lazy(enumerate(*a, **k)),
    "zip": lambda *a: _Lazy(zip(*a)),
    "map": lambda f, *a: _Lazy(map(f, *a)),
    "filter": lambda f, a: _Lazy(filter(f, a)),
    "reversed": lambda a: _Lazy(reversed(a)),
}
_MATH = {"sqrt": math.sqrt, "floor": math.floor, "ceil": math.ceil,
         "fabs": math.fabs, "pi": math.pi, "e": math.e}

_METHODS: Dict[type, Set[str]] = {
    str: set("upper lower title capitalize swapcase strip lstrip rstrip split "
             "splitlines join replace find rfind index count startswith endswith "
             "isdigit isalpha isalnum isnumeric isspace isupper islower center "
             "ljust rjust zfill format".split()),
    list: set("append insert extend remove pop clear index count sort reverse copy".split()),
    tuple: {"index", "count"},
    dict: set("keys values items get pop update setdefault clear copy".split()),
    set: set("add remove discard clear copy union intersection difference "
             "symmetric_difference issubset issuperset isdisjoint update".split()),
}
# Fine even when an item in the list, or the added value, is UNKNOWN.
_SAFE_WITH_UNKNOWN = {"append", "insert", "add", "clear", "copy", "reverse",
                      "keys", "values", "items", "setdefault"}
_CHANGES_VALUE = {"append", "insert", "extend", "remove", "pop", "clear", "sort",
                  "reverse", "update", "setdefault", "add", "discard"}


# Methods Python itself calls: print(obj), len(obj), obj == other, a + b ...
_SPECIAL = set("__str__ __repr__ __len__ __bool__ __hash__ __contains__ "
               "__getitem__ __setitem__ __delitem__ __iter__ __next__ "
               "__eq__ __ne__ __lt__ __le__ __gt__ __ge__ __add__ __radd__ "
               "__iadd__ __sub__ __mul__ __rmul__ __truediv__ __floordiv__ "
               "__mod__ __pow__ __neg__ __call__".split())
# These change how a class itself works; such classes are not followed.
_TOO_SPECIAL = {"__new__", "__getattr__", "__getattribute__", "__setattr__",
                "__slots__", "__init_subclass__", "__class_getitem__", "__get__", "__set__"}


def _safe_pow(a: Any, b: Any) -> Any:
    """operator.pow with a cap on the exponent."""
    if isinstance(b, (int, float)) and abs(b) > _MAX_POW_EXPONENT:
        return UNKNOWN
    return operator.pow(a, b)


def _safe_mul(a: Any, b: Any) -> Any:
    """operator.mul that refuses to build huge strings/lists."""
    for seq, n in ((a, b), (b, a)):
        if isinstance(seq, (str, list, tuple)) and isinstance(n, int):
            if len(seq) * max(n, 0) > _MAX_SIZE:
                return UNKNOWN
    return operator.mul(a, b)


def _safe_mod(a: Any, b: Any) -> Any:
    """operator.mod; also "..." % value, unless the text gets very wide."""
    if isinstance(a, str) and re.search(r"\d{4}|\*", a):
        return UNKNOWN
    return operator.mod(a, b)


_BINARY = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: _safe_mul,
           ast.Div: operator.truediv, ast.FloorDiv: operator.floordiv,
           ast.Mod: _safe_mod, ast.Pow: _safe_pow, ast.BitAnd: operator.and_,
           ast.BitOr: operator.or_, ast.BitXor: operator.xor}
_IN_PLACE = {ast.Add: operator.iadd}        # list += list changes the same list
_COMPARE = {ast.Eq: operator.eq, ast.NotEq: operator.ne, ast.Lt: operator.lt,
            ast.LtE: operator.le, ast.Gt: operator.gt, ast.GtE: operator.ge,
            ast.Is: operator.is_, ast.IsNot: operator.is_not,
            ast.In: lambda a, b: a in b, ast.NotIn: lambda a, b: a not in b}
_UNARY = {ast.UAdd: operator.pos, ast.USub: operator.neg, ast.Not: operator.not_}
_FUNCTION_NODES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)


def _walk_scope(nodes: List[Any]):
    """Every node inside, without entering nested functions or classes."""
    todo = list(nodes)
    while todo:
        node = todo.pop()
        yield node
        if not isinstance(node, _FUNCTION_NODES):
            todo.extend(ast.iter_child_nodes(node))


def _join_names(names: List[str]) -> str:
    quoted = [f"'{n}'" for n in names]
    if len(quoted) < 3:
        return " and ".join(quoted)
    return ", ".join(quoted[:-1]) + ", and " + quoted[-1]


class _Simulator:
    """Carries out one program and collects its printed text."""

    def __init__(self, tree: ast.Module) -> None:
        self.tree = tree
        self.text: List[str] = []
        self.lines = 0
        self.steps = 0
        self.depth = 0
        self.line = 1
        _mangle_private_names(tree)
        # Set when a class or function that prints can't be followed: calls
        # to unknown things may then print, so say so instead of hiding it.
        self.hidden_print = False
        # Names whose call may print because a class behind them does.
        self.printing_names: Set[str] = set()
        for cls in ast.walk(tree):
            if isinstance(cls, ast.ClassDef) and self.has_print(cls):
                self.printing_names.add(cls.name)
                self.printing_names.update(
                    n.name for n in cls.body if isinstance(n, ast.FunctionDef))
        self.star_import = any(
            isinstance(n, ast.ImportFrom) and any(a.name == "*" for a in n.names)
            for n in ast.walk(tree))

    @staticmethod
    def has_print(node: Any) -> bool:
        return any(isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
                   and n.func.id == "print" for n in ast.walk(node))

    def run(self) -> List[str]:
        """The predicted output, one item per line."""
        end = None
        try:
            self.block(self.tree.body, _Env())
        except _Stop as stop:
            end = stop.note
        except _UserError as exc:
            message = str(exc.error)
            name = type(exc.error).__name__
            end = f"❌ Line {self.line}: {name}" + (f": {message}" if message else "")
        except Exception:               # a gap in this simulator, not the user's error
            end = NOTE_UNKNOWN
        text = "".join(self.text)
        if text.endswith("\n"):
            text = text[:-1]
        result = text.split("\n") if self.text else []
        if end is not None:
            result.append(end)
        return result

    # ── safety ──────────────────────────────────────────────────────
    def tick(self, amount: int = 1) -> None:
        self.steps += amount
        if self.steps > _MAX_STEPS:
            raise _Stop(NOTE_LIMIT)

    def has_unknown(self, value: Any) -> bool:
        """True if value is or contains UNKNOWN. Also stops the simulation
        if the value has grown too large to keep working with."""
        found = False
        size = 0
        todo = [value]
        while todo:
            item = todo.pop()
            size += 1
            if item is UNKNOWN:
                found = True
            elif isinstance(item, str):
                size += len(item)
            elif isinstance(item, int) and item.bit_length() > _MAX_INT_BITS:
                raise _Stop(NOTE_LIMIT)
            elif isinstance(item, dict):
                todo.extend(item.keys())
                todo.extend(item.values())
            elif isinstance(item, (list, tuple, set)):
                todo.extend(item)
            if size > _MAX_SIZE:
                raise _Stop(NOTE_LIMIT)
        self.tick(size // 50)
        return found

    def native(self, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        """Call a real Python function; its errors are the user's errors."""
        try:
            return fn(*args, **kwargs)
        except (_Signal, RecursionError, MemoryError):
            raise
        except Exception as exc:
            raise _UserError(exc) from None

    def known(self, value: Any) -> Any:
        """Check a new value's size and hand it back."""
        self.has_unknown(value)
        return value

    # ── statements ──────────────────────────────────────────────────
    def block(self, body: List[Any], env: _Env) -> None:
        for node in body:
            self.tick()
            self.line = node.lineno
            method = getattr(self, "do_" + type(node).__name__, None)
            if method is None:
                self.skip([node], env)
            else:
                method(node, env)

    def skip(self, nodes: List[Any], env: _Env) -> None:
        """Pass over code whose path is unknown: show a note if it could
        print, and forget every variable it could change."""
        leaves = prints = False
        for node in _walk_scope(nodes):
            if isinstance(node, (ast.Break, ast.Continue, ast.Return, ast.Raise)):
                leaves = True
            elif isinstance(node, ast.Call):
                name = node.func.id if isinstance(node.func, ast.Name) else ""
                called = getattr(node.func, "attr", name)
                if called in self.printing_names or name == "print" or isinstance(self.find(name, env), _Function):
                    prints = True
                elif self.hidden_print and name not in _FUNCTIONS and name not in _TYPES:
                    prints = True
                if isinstance(node.func, ast.Attribute):
                    self.forget(node.func.value, env)
            elif isinstance(node, (ast.Name, ast.Subscript, ast.Attribute)):
                if not isinstance(node.ctx, ast.Load):
                    self.forget(node, env)
            elif isinstance(node, (ast.FunctionDef, ast.ClassDef)):
                env.target(node.name).vars[node.name] = UNKNOWN
        if leaves:
            raise _Stop(NOTE_UNKNOWN)
        if prints:
            self.write(NOTE_UNKNOWN + "\n")
            # A user function may have changed any global variable.
            root = env.root()
            for name, value in root.vars.items():
                if not isinstance(value, _Function) and not _is_class(value):
                    root.vars[name] = UNKNOWN

    def find(self, name: str, env: Optional[_Env]) -> Any:
        """The variable's value, or None if it isn't set anywhere."""
        while env is not None:
            if name in env.vars:
                return env.vars[name]
            env = env.parent
        return None

    def forget(self, node: Any, env: _Env) -> None:
        while isinstance(node, (ast.Subscript, ast.Attribute)):
            node = node.value
        if isinstance(node, ast.Name):
            value = self.find(node.id, env)
            if _is_object(value):           # other variables may hold it too
                for name in vars(value):
                    vars(value)[name] = UNKNOWN
            env.target(node.id).vars[node.id] = UNKNOWN

    def do_Pass(self, node: Any, env: _Env) -> None:
        """Nothing to do."""

    def do_Break(self, node: Any, env: _Env) -> None:
        raise _Break()

    def do_Continue(self, node: Any, env: _Env) -> None:
        raise _Continue()

    def do_Return(self, node: Any, env: _Env) -> None:
        raise _Return(self.eval(node.value, env) if node.value else None)

    def do_Global(self, node: Any, env: _Env) -> None:
        env.globals.update(node.names)

    def do_Expr(self, node: Any, env: _Env) -> None:
        value = self.eval(node.value, env)
        if (value is UNKNOWN and self.hidden_print and isinstance(node.value, ast.Call)
                and not (isinstance(node.value.func, ast.Name)
                         and node.value.func.id in ("print", "input"))):
            self.write(NOTE_UNKNOWN + "\n")

    def do_Assign(self, node: Any, env: _Env) -> None:
        value = self.eval(node.value, env)
        for target in node.targets:
            self.assign(target, value, env)

    def do_AnnAssign(self, node: Any, env: _Env) -> None:
        if node.value is not None:
            self.assign(node.target, self.eval(node.value, env), env)

    def do_AugAssign(self, node: Any, env: _Env) -> None:
        load = self.eval(node.target, env)
        value = self.eval(node.value, env)
        table = _IN_PLACE if type(node.op) in _IN_PLACE else _BINARY
        self.assign(node.target, self.binary(table.get(type(node.op)), load, value), env)

    def assign(self, target: Any, value: Any, env: _Env) -> None:
        if isinstance(target, ast.Name):
            env.target(target.id).vars[target.id] = value
        elif isinstance(target, (ast.Tuple, ast.List)):
            if value is UNKNOWN or any(isinstance(t, ast.Starred) for t in target.elts):
                items = self.unpack_star(target.elts, value)
            else:
                items = list(self.items(value))
                want, got = len(target.elts), len(items)
                if got > want:
                    raise _UserError(ValueError(f"too many values to unpack (expected {want})"))
                if got < want:
                    raise _UserError(ValueError(
                        f"not enough values to unpack (expected {want}, got {got})"))
            for part, item in zip(target.elts, items):
                self.assign(part.value if isinstance(part, ast.Starred) else part, item, env)
        elif isinstance(target, ast.Subscript):
            box, key = self.eval(target.value, env), self.eval(target.slice, env)
            if box is UNKNOWN:
                return
            if self.has_unknown(key):
                self.forget(target, env)
                return
            self.native(operator.setitem, box, key, value)
            self.known(box)
        elif isinstance(target, ast.Attribute):
            self.set_attribute(self.eval(target.value, env), target.attr, value)

    def set_attribute(self, owner: Any, name: str, value: Any) -> None:
        if name.startswith("__") and name.endswith("__"):
            raise _Stop(NOTE_UNKNOWN)
        if _is_class(owner):
            owner.nexus_vars[name] = value
        elif _is_object(owner):
            found = self.lookup(type(owner), name)
            if isinstance(found, _Decorated) and found.kind == "property":
                if found.setter is None:
                    raise _UserError(AttributeError(
                        f"property '{name}' of '{type(owner).__name__}' object has no setter"))
                self.call_function(found.setter, [owner, value], {})
            else:
                vars(owner)[name] = value
        elif type(owner) in (*_TYPES.values(), type(None)):
            self.native(setattr, owner, name, value)        # the real error

    def unpack_star(self, elts: List[Any], value: Any) -> List[Any]:
        if value is UNKNOWN:
            return [UNKNOWN] * len(elts)
        items = list(self.items(value))
        at = next(i for i, t in enumerate(elts) if isinstance(t, ast.Starred))
        after = len(elts) - at - 1
        if len(items) < at + after:
            raise _UserError(ValueError(
                f"not enough values to unpack (expected at least {at + after}, got {len(items)})"))
        end = len(items) - after
        return items[:at] + [items[at:end]] + items[end:]

    def do_Delete(self, node: Any, env: _Env) -> None:
        for target in node.targets:
            if isinstance(target, ast.Subscript):
                box, key = self.eval(target.value, env), self.eval(target.slice, env)
                if box is UNKNOWN or self.has_unknown(key):
                    self.forget(target, env)
                else:
                    self.native(operator.delitem, box, key)
            elif isinstance(target, ast.Name):
                self.eval(ast.Name(id=target.id, ctx=ast.Load()), env)
                env.target(target.id).vars.pop(target.id, None)

    def do_If(self, node: Any, env: _Env) -> None:
        test = self.truth(self.eval(node.test, env))
        if test is UNKNOWN:
            self.skip(node.body + node.orelse, env)
        else:
            self.block(node.body if test else node.orelse, env)

    def do_While(self, node: Any, env: _Env) -> None:
        while True:
            self.tick()
            self.line = node.lineno
            test = self.truth(self.eval(node.test, env))
            if test is UNKNOWN:
                self.skip_loop(node, env)
                return
            if not test:
                break
            try:
                self.block(node.body, env)
            except _Break:
                return
            except _Continue:
                pass
        self.block(node.orelse, env)

    def do_For(self, node: Any, env: _Env) -> None:
        source = self.eval(node.iter, env)
        if source is UNKNOWN:
            self.forget_targets(node.target, env)
            self.skip_loop(node, env)
            return
        for item in self.items(source):
            self.assign(node.target, item, env)
            try:
                self.block(node.body, env)
            except _Break:
                return
            except _Continue:
                pass
            self.line = node.lineno
        self.block(node.orelse, env)

    def forget_targets(self, target: Any, env: _Env) -> None:
        for node in ast.walk(target):
            if isinstance(node, ast.Name):
                self.forget(node, env)

    def skip_loop(self, node: Any, env: _Env) -> None:
        """Skip a loop that runs an unknown number of times. Its own
        break/continue only leave the loop, so they don't end everything."""
        body = [n for n in _walk_scope(node.body + node.orelse)
                if not isinstance(n, (ast.Break, ast.Continue))]
        leaves = any(isinstance(n, (ast.Return, ast.Raise)) for n in body)
        flat = [n for n in body if isinstance(n, (ast.Call, ast.Name, ast.Subscript,
                                                  ast.Attribute, ast.FunctionDef, ast.ClassDef))]
        self.skip(flat, env)
        if leaves:
            raise _Stop(NOTE_UNKNOWN)

    def do_FunctionDef(self, node: Any, env: _Env) -> None:
        value: Any = UNKNOWN
        if not any(isinstance(n, (ast.Yield, ast.YieldFrom, ast.Nonlocal))
                   for n in _walk_scope(node.body)):
            value = self.function(node.name, node, env)
        if node.decorator_list and value is not UNKNOWN:
            value = self.decorate(node, value, env)
        if value is UNKNOWN and self.has_print(node):
            self.hidden_print = True
        env.target(node.name).vars[node.name] = value

    def decorate(self, node: Any, fn: _Function, env: _Env) -> Any:
        """@staticmethod, @classmethod, @property and @name.setter."""
        mark = node.decorator_list[0]
        if env.is_class and len(node.decorator_list) == 1:
            if isinstance(mark, ast.Name) and mark.id in ("staticmethod", "classmethod",
                                                          "property"):
                return _Decorated(mark.id, fn)
            if (isinstance(mark, ast.Attribute) and mark.attr == "setter"
                    and isinstance(mark.value, ast.Name)):
                old = env.vars.get(mark.value.id)
                if isinstance(old, _Decorated) and old.kind == "property":
                    return _Decorated("property", old.fn, fn)
        return UNKNOWN

    def do_ClassDef(self, node: Any, env: _Env) -> None:
        value = self.make_class(node, env)
        if value is UNKNOWN and self.has_print(node):
            self.hidden_print = True
        env.target(node.name).vars[node.name] = value

    def make_class(self, node: Any, env: _Env) -> Any:
        """Build the class, or UNKNOWN if it uses something not supported."""
        if node.keywords or node.decorator_list:
            return UNKNOWN
        bases = []
        for base in node.bases:
            if isinstance(base, ast.Name) and base.id == "object":
                continue
            value = self.eval(base, env)
            if not (_is_class(value)
                    or isinstance(value, type) and issubclass(value, Exception)):
                return UNKNOWN
            bases.append(value)
        scope = _Env(env)
        scope.is_class = True
        self.block(node.body, scope)
        if _TOO_SPECIAL & scope.vars.keys():
            return UNKNOWN
        members: Dict[str, Any] = {"nexus_vars": scope.vars, "__module__": "__main__"}
        for name, value in scope.vars.items():
            if name in _SPECIAL:
                if isinstance(value, _Function):
                    members[name] = self.special_method(name, value)
                elif value is None:
                    members[name] = None
        cls = self.native(type, node.name, tuple(bases) or (_Instance,), members)
        for value in scope.vars.values():
            for fn in ((value.fn, value.setter) if isinstance(value, _Decorated) else (value,)):
                if isinstance(fn, _Function) and fn.owner is None:
                    fn.owner = cls
        return cls

    def special_method(self, name: str, fn: _Function) -> Callable[..., Any]:
        """A real method that lets Python call the user's __str__ etc."""
        def method(*args: Any) -> Any:
            result = self.call_function(fn, list(args), {})
            if result is UNKNOWN:
                if name in ("__str__", "__repr__"):
                    return "?"
                raise _Stop(NOTE_UNKNOWN)
            return result
        return method

    def do_Import(self, node: Any, env: _Env) -> None:
        for alias in node.names:
            name = alias.asname or alias.name.split(".")[0]
            env.target(name).vars[name] = math if alias.name == "math" else UNKNOWN

    def do_ImportFrom(self, node: Any, env: _Env) -> None:
        for alias in node.names:
            name = alias.asname or alias.name
            value = _MATH.get(alias.name, UNKNOWN) if node.module == "math" else UNKNOWN
            env.target(name).vars[name] = value

    def do_Assert(self, node: Any, env: _Env) -> None:
        test = self.truth(self.eval(node.test, env))
        if test is UNKNOWN:
            raise _Stop(NOTE_UNKNOWN)
        if not test:
            args = [self.eval(node.msg, env)] if node.msg else []
            raise _UserError(AssertionError(*args))

    def do_Raise(self, node: Any, env: _Env) -> None:
        error = self.eval(node.exc, env) if node.exc else UNKNOWN
        if _is_class(error):
            error = self.create(error, [], {})
        elif isinstance(error, type) and issubclass(error, Exception):
            error = error()
        if not isinstance(error, Exception):
            raise _Stop(NOTE_UNKNOWN)
        raise _UserError(error)

    def do_Try(self, node: Any, env: _Env) -> None:
        try:
            try:
                self.block(node.body, env)
                if self.risky(node.body, env):
                    # e.g. int(input()): it may or may not raise.
                    self.skip([n for h in node.handlers for n in h.body], env)
            except _UserError as exc:
                self.handle(node, exc, env)
            else:
                self.block(node.orelse, env)
        except _Stop:
            raise
        except _Signal:
            self.block(node.finalbody, env)
            raise
        self.block(node.finalbody, env)

    def risky(self, body: List[Any], env: _Env) -> bool:
        """True if the block converts or opens something unknown."""
        for node in _walk_scope(body):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                if node.func.id == "open":
                    return True
                if node.func.id in ("int", "float") and any(
                        isinstance(n, ast.Name) and self.find(n.id, env) is UNKNOWN
                        or isinstance(n, ast.Name) and n.id == "input"
                        for a in node.args for n in ast.walk(a)):
                    return True
        return False

    def handle(self, node: Any, exc: _UserError, env: _Env) -> None:
        for handler in node.handlers:
            kinds = self.eval(handler.type, env) if handler.type else Exception
            if self.has_unknown(kinds):
                raise _Stop(NOTE_UNKNOWN)
            if self.native(isinstance, exc.error, kinds):
                if handler.name:
                    env.target(handler.name).vars[handler.name] = exc.error
                self.block(handler.body, env)
                return
        raise exc

    def do_With(self, node: Any, env: _Env) -> None:
        for item in node.items:
            if _is_object(self.eval(item.context_expr, env)):
                raise _Stop(NOTE_UNKNOWN)       # user-written __enter__
            if item.optional_vars is not None:
                self.forget_targets(item.optional_vars, env)
        self.block(node.body, env)

    def do_Match(self, node: Any, env: _Env) -> None:
        subject = self.eval(node.subject, env)
        for case in node.cases:
            hit = UNKNOWN if self.has_unknown(subject) else self.matches(case.pattern, subject, env)
            if hit is True and case.guard is not None:
                hit = self.truth(self.eval(case.guard, env))
            if hit is UNKNOWN:
                self.skip([n for c in node.cases for n in c.body], env)
                return
            if hit:
                self.block(case.body, env)
                return

    def matches(self, pattern: Any, subject: Any, env: _Env) -> Any:
        kind = type(pattern).__name__
        if kind == "MatchValue":
            return self.compare(ast.Eq(), subject, self.eval(pattern.value, env))
        if kind == "MatchSingleton":
            return subject is pattern.value
        if kind == "MatchOr":
            results = [self.matches(p, subject, env) for p in pattern.patterns]
            return True if True in results else UNKNOWN if UNKNOWN in results else False
        if kind == "MatchAs" and pattern.pattern is None:
            if pattern.name:
                env.target(pattern.name).vars[pattern.name] = subject
            return True
        return UNKNOWN

    # ── print ───────────────────────────────────────────────────────
    def write(self, text: str) -> None:
        self.text.append(text)
        self.lines += text.count("\n")
        self.tick(1 + len(text) // 50)
        if self.lines > _MAX_LINES:
            raise _Stop(NOTE_LIMIT)

    def show(self, value: Any) -> str:
        """str(value), after checking it isn't enormous."""
        self.has_unknown(value)
        # The address of an object is different on every run.
        return re.sub(r" at 0x[0-9a-fA-F]+>", " at 0x...>", self.native(str, value))

    def print(self, args: List[Any], options: Dict[str, Any]) -> None:
        sep, end = options.get("sep", " "), options.get("end", "\n")
        if "file" in options:
            return                                  # not shown on screen
        sep = " " if sep is None else self.show(sep)
        end = "\n" if end is None else self.show(end)
        self.write(sep.join(self.show(a) for a in args) + end)

    # ── expressions ─────────────────────────────────────────────────
    def eval(self, node: Any, env: _Env) -> Any:
        self.tick()
        method = getattr(self, "get_" + type(node).__name__, None)
        return UNKNOWN if method is None else method(node, env)

    def truth(self, value: Any) -> Any:
        if value is UNKNOWN:
            return UNKNOWN
        return self.native(bool, value)

    def items(self, value: Any):
        """Loop over a value one item at a time, with the user's errors."""
        done = object()
        iterator = self.native(iter, value)
        while True:
            item = self.native(next, iterator, done)
            if item is done:
                return
            self.tick()
            yield item

    def get_Constant(self, node: Any, env: _Env) -> Any:
        return self.known(node.value)

    def get_Name(self, node: Any, env: _Env) -> Any:
        name = node.id
        if name in env.globals:
            env = env.root()
        elif name in env.locals and name not in env.vars:
            raise _UserError(UnboundLocalError(
                f"cannot access local variable '{name}' "
                f"where it is not associated with a value"))
        scope: Optional[_Env] = env
        while scope is not None:
            if name in scope.vars:
                return scope.vars[name]
            scope = scope.parent
        if name == "__name__":
            return "__main__"               # so `if __name__ == "__main__":` runs
        for table in (_TYPES, _ERRORS, _FUNCTIONS):
            if name in table:
                return table[name]
        if hasattr(builtins, name) or name.startswith("__") or self.star_import:
            return UNKNOWN
        raise _UserError(NameError(f"name '{name}' is not defined"))

    def get_NamedExpr(self, node: Any, env: _Env) -> Any:
        value = self.eval(node.value, env)
        self.assign(node.target, value, env)
        return value

    def spread(self, elts: List[Any], env: _Env) -> List[Any]:
        """Evaluate items, opening up any *items."""
        result: List[Any] = []
        for elt in elts:
            if isinstance(elt, ast.Starred):
                value = self.eval(elt.value, env)
                if value is UNKNOWN:
                    raise _Stop(NOTE_UNKNOWN)
                result.extend(self.items(value))
            else:
                result.append(self.eval(elt, env))
        return result

    def get_List(self, node: Any, env: _Env) -> Any:
        return self.known(self.spread(node.elts, env))

    def get_Tuple(self, node: Any, env: _Env) -> Any:
        return self.known(tuple(self.spread(node.elts, env)))

    def get_Set(self, node: Any, env: _Env) -> Any:
        return self.known(self.native(set, self.spread(node.elts, env)))

    def get_Dict(self, node: Any, env: _Env) -> Any:
        result: Dict[Any, Any] = {}
        for key, value in zip(node.keys, node.values):
            item = self.eval(value, env)
            if key is None:
                if item is UNKNOWN:
                    return UNKNOWN
                self.native(result.update, item)
            else:
                self.native(operator.setitem, result, self.eval(key, env), item)
        return self.known(result)

    def binary(self, fn: Any, left: Any, right: Any) -> Any:
        if fn is None or self.has_unknown(left) or self.has_unknown(right):
            # A list with an unknown item can still be joined to another.
            if not (fn in (operator.add, operator.iadd) and isinstance(left, list)
                    and isinstance(right, list)):
                return UNKNOWN
        return self.known(self.native(fn, left, right))

    def get_BinOp(self, node: Any, env: _Env) -> Any:
        left, right = self.eval(node.left, env), self.eval(node.right, env)
        return self.binary(_BINARY.get(type(node.op)), left, right)

    def get_UnaryOp(self, node: Any, env: _Env) -> Any:
        value = self.eval(node.operand, env)
        if isinstance(node.op, ast.Not):
            test = self.truth(value)
            return UNKNOWN if test is UNKNOWN else not test
        fn = _UNARY.get(type(node.op))
        return UNKNOWN if fn is None or value is UNKNOWN else self.native(fn, value)

    def get_BoolOp(self, node: Any, env: _Env) -> Any:
        """`and` / `or` give back one of the values, like Python does."""
        stop_at = isinstance(node.op, ast.Or)
        value: Any = None
        for part in node.values:
            value = self.eval(part, env)
            test = self.truth(value)
            if test is UNKNOWN or test == stop_at:
                return value
        return value

    def compare(self, op: Any, left: Any, right: Any) -> Any:
        if self.has_unknown(left) or self.has_unknown(right):
            return UNKNOWN
        return self.native(_COMPARE[type(op)], left, right)

    def get_Compare(self, node: Any, env: _Env) -> Any:
        left: Any = self.eval(node.left, env)
        result: Any = True
        for op, part in zip(node.ops, node.comparators):
            right = self.eval(part, env)
            result = self.compare(op, left, right)
            if result is UNKNOWN or not result:
                return result
            left = right
        return result

    def get_IfExp(self, node: Any, env: _Env) -> Any:
        test = self.truth(self.eval(node.test, env))
        if test is UNKNOWN:
            return UNKNOWN
        return self.eval(node.body if test else node.orelse, env)

    def get_JoinedStr(self, node: Any, env: _Env) -> Any:
        return self.known("".join(self.eval(v, env) if isinstance(v, ast.FormattedValue)
                                  else v.value for v in node.values))

    def get_FormattedValue(self, node: Any, env: _Env) -> Any:
        value = self.eval(node.value, env)
        spec = self.eval(node.format_spec, env) if node.format_spec else ""
        if self.has_unknown(value) and spec or re.search(r"\d{4}", spec):
            return "?"
        if node.conversion == ord("r"):
            value = self.native(repr, value)
        elif node.conversion == ord("s") or not spec:
            value = self.show(value)
        return self.native(format, value, spec)

    def get_Subscript(self, node: Any, env: _Env) -> Any:
        box, key = self.eval(node.value, env), self.eval(node.slice, env)
        if box is UNKNOWN or key is UNKNOWN:
            return UNKNOWN
        return self.native(operator.getitem, box, key)

    def get_Index(self, node: Any, env: _Env) -> Any:      # Python 3.8
        return self.eval(node.value, env)

    def get_Slice(self, node: Any, env: _Env) -> Any:
        parts = [self.eval(p, env) if p is not None else None
                 for p in (node.lower, node.upper, node.step)]
        return UNKNOWN if UNKNOWN in parts else slice(*parts)

    def get_Attribute(self, node: Any, env: _Env) -> Any:
        return self.attribute(self.eval(node.value, env), node.attr)

    @staticmethod
    def lookup(cls: type, name: str, after: Any = None) -> Any:
        """Find a name in a class or its parents; None if it isn't there."""
        parents = list(cls.__mro__)
        if after is not None:
            parents = parents[parents.index(after) + 1:]
        for parent in parents:
            if _is_class(parent) and name in parent.nexus_vars:
                return parent.nexus_vars[name]
        return None

    def attribute(self, value: Any, name: str) -> Any:
        """value.name (methods of str, list... are handled in get_Call)."""
        if value is math:
            return _MATH.get(name, UNKNOWN)
        if isinstance(value, type) and name == "__name__":
            return value.__name__
        if name == "__class__":
            return _type(value)
        if isinstance(value, _Super):
            found = self.lookup(type(value.owner), name, value.after)
            if found is None and name != "__init__":
                if hasattr(object, name) or isinstance(value.owner, Exception):
                    return UNKNOWN
                raise _UserError(AttributeError(f"'super' object has no attribute '{name}'"))
            return self.bind_member(found, value.owner, name)
        if _is_object(value):
            found = self.lookup(type(value), name)
            is_property = isinstance(found, _Decorated) and found.kind == "property"
            if name in vars(value) and not is_property:
                return vars(value)[name]
            if found is not None or name == "__init__":
                return self.bind_member(found, value, name)
            if name == "__dict__":
                return dict(vars(value))
        elif _is_class(value):
            found = self.lookup(value, name)
            if isinstance(found, _Decorated):
                if found.kind == "classmethod":
                    return _Method(found.fn, value)
                return found.fn if found.kind == "staticmethod" else UNKNOWN
            if found is not None:
                return found
        if isinstance(value, Exception) and name == "args":
            return value.args
        if (_is_object(value) or _is_class(value) or value is None
                or type(value) in _TYPES.values()) and not hasattr(value, name):
            self.native(getattr, value, name)               # the real error
        return UNKNOWN

    def bind_member(self, found: Any, owner: Any, name: str) -> Any:
        """Something found in a class, seen through an object of it."""
        if isinstance(found, _Function):
            return _Method(found, owner)
        if isinstance(found, _Decorated):
            if found.kind == "staticmethod":
                return found.fn
            if found.kind == "classmethod":
                return _Method(found.fn, type(owner))
            return self.call_function(found.fn, [owner], {})
        if found is None and name == "__init__":
            # No __init__ in the user's code: the one every class starts with.
            if isinstance(owner, Exception):
                return lambda *args: Exception.__init__(owner, *args)
            return lambda: None
        return found

    def comprehension(self, node: Any, env: _Env, add: Callable[[_Env], None]) -> bool:
        """Run a comprehension's loops; False if something is unknown."""
        inner = _Env(env)

        def loop(level: int) -> bool:
            if level == len(node.generators):
                add(inner)
                return True
            gen = node.generators[level]
            source = self.eval(gen.iter, inner)
            if source is UNKNOWN:
                return False
            for item in self.items(source):
                self.assign(gen.target, item, inner)
                keep: Any = True
                for test in gen.ifs:
                    keep = self.truth(self.eval(test, inner))
                    if keep is UNKNOWN:
                        return False
                    if not keep:
                        break
                if keep and not loop(level + 1):
                    return False
            return True
        return loop(0)

    def get_ListComp(self, node: Any, env: _Env) -> Any:
        result: List[Any] = []
        ok = self.comprehension(node, env, lambda e: result.append(self.eval(node.elt, e)))
        return self.known(result) if ok else UNKNOWN

    def get_GeneratorExp(self, node: Any, env: _Env) -> Any:
        result = self.get_ListComp(node, env)
        return UNKNOWN if result is UNKNOWN else _Lazy(result)

    def get_SetComp(self, node: Any, env: _Env) -> Any:
        result = self.get_ListComp(node, env)
        return UNKNOWN if result is UNKNOWN else self.native(set, result)

    def get_DictComp(self, node: Any, env: _Env) -> Any:
        result: Dict[Any, Any] = {}
        ok = self.comprehension(node, env, lambda e: self.native(
            operator.setitem, result, self.eval(node.key, e), self.eval(node.value, e)))
        return self.known(result) if ok else UNKNOWN

    # ── calls ───────────────────────────────────────────────────────
    def function(self, name: str, node: Any, env: _Env) -> _Function:
        # A function written in a class doesn't see the class's variables.
        home = env.parent if env.is_class and env.parent is not None else env
        return _Function(name, node, home,
                         [self.eval(d, env) for d in node.args.defaults],
                         [self.eval(d, env) if d else None for d in node.args.kw_defaults])

    def get_Lambda(self, node: Any, env: _Env) -> Any:
        return self.function("<lambda>", node, env)

    def get_Call(self, node: Any, env: _Env) -> Any:
        line = self.line
        owner = None
        if isinstance(node.func, ast.Attribute):
            owner = self.eval(node.func.value, env)
            method = node.func.attr
            if owner is UNKNOWN or type(owner) not in _METHODS:
                owner, fn = None, (UNKNOWN if owner is UNKNOWN
                                   else self.attribute(owner, method))
        elif isinstance(node.func, ast.Name) and node.func.id == "print" \
                and self.find("print", env) is None:
            fn = "print"
        elif isinstance(node.func, ast.Name) and node.func.id == "super" and not node.args:
            scope: Optional[_Env] = env
            while scope is not None and scope.method is None:
                scope = scope.parent
            return UNKNOWN if scope is None else _Super(*scope.method)
        else:
            fn = self.eval(node.func, env)

        args = self.spread(node.args, env)
        kwargs: Dict[str, Any] = {}
        for kw in node.keywords:
            value = self.eval(kw.value, env)
            if kw.arg is not None:
                kwargs[kw.arg] = value
            elif isinstance(value, dict):
                kwargs.update(value)
            else:
                return UNKNOWN

        if owner is not None:
            result = self.call_method(owner, method, args, kwargs)
        elif isinstance(fn, str) and fn == "print":
            self.print(args, kwargs)
            result = None
        elif fn is UNKNOWN:
            result = UNKNOWN
        elif isinstance(fn, _Function):
            result = self.call_function(fn, args, kwargs)
        elif isinstance(fn, _Method):
            result = self.call_function(fn.fn, [fn.owner, *args], kwargs)
        elif _is_class(fn):
            result = self.create(fn, args, kwargs)
        elif _is_object(fn) and isinstance(self.lookup(type(fn), "__call__"), _Function):
            result = self.call_function(self.lookup(type(fn), "__call__"), [fn, *args], kwargs)
        else:
            result = self.call_builtin(fn, args, kwargs)
        self.line = line
        return result

    def create(self, cls: Any, args: List[Any], kwargs: Dict[str, Any]) -> Any:
        """Cls(...): make the object, then run its __init__."""
        is_error = issubclass(cls, Exception)
        obj = cls.__new__(cls, *args) if is_error else cls.__new__(cls)
        init = self.lookup(cls, "__init__")
        if isinstance(init, _Function):
            self.call_function(init, [obj, *args], kwargs)
        elif init is not None:
            return UNKNOWN
        elif (args or kwargs) and not is_error:
            raise _UserError(TypeError(f"{cls.__name__}() takes no arguments"))
        return obj

    def python_function(self, value: Any) -> Any:
        """Let sorted(), map()... call a function written by the user."""
        if isinstance(value, _Method):
            return lambda *a: self.call_function(value.fn, [value.owner, *a], {})
        if isinstance(value, _Function):
            return lambda *a: self.call_function(value, list(a), {})
        return value

    def call_builtin(self, fn: Any, args: List[Any], kwargs: Dict[str, Any]) -> Any:
        if not callable(fn):
            return self.native(fn, *args)                   # the real TypeError
        if fn is len and len(args) == 1 and args[0] is not UNKNOWN:
            return self.native(len, args[0])
        if fn is isinstance and any(self.has_unknown(a) for a in args):
            return UNKNOWN
        lazy = fn in (_FUNCTIONS["enumerate"], _FUNCTIONS["zip"], _FUNCTIONS["reversed"], list, tuple)
        for arg in [*args, *kwargs.values()]:
            if arg is UNKNOWN or (self.has_unknown(arg) and not lazy):
                return UNKNOWN
            if isinstance(arg, range) and fn is not range:
                self.tick(min(len(arg), _MAX_STEPS + 1))
        if fn is _FUNCTIONS["map"] and args and _is_class(args[0]):
            cls = args[0]
            args = [lambda *a: self.create(cls, list(a), {}), *args[1:]]
        args = [self.python_function(a) for a in args]
        kwargs = {k: self.python_function(v) for k, v in kwargs.items()}
        result = self.native(fn, *args, **kwargs)
        return result if isinstance(result, range) else self.known(result)

    def call_method(self, owner: Any, name: str, args: List[Any],
                    kwargs: Dict[str, Any]) -> Any:
        kind = type(owner)
        if name not in _METHODS[kind]:
            if not hasattr(owner, name):
                self.native(getattr, owner, name)           # e.g. list has no .add()
            return UNKNOWN
        values = [*args, *kwargs.values()]
        unknown = any([self.has_unknown(v) for v in values])
        if name not in _SAFE_WITH_UNKNOWN and (unknown or (
                name in ("sort", "remove", "index", "count") and self.has_unknown(owner))):
            if name in _CHANGES_VALUE:
                raise _Stop(NOTE_UNKNOWN)
            return UNKNOWN
        if kind is str:
            if any(isinstance(v, int) and v > _MAX_SIZE for v in values):
                return UNKNOWN
            if name == "format" and re.search(r"\d{4}|__|\{[^}]*\{", owner):
                return UNKNOWN
            if name in ("replace", "join"):
                self.tick(sum(len(v) for v in values if isinstance(v, str)) // 50)
                if len(owner) * sum(len(v) for v in values
                                    if isinstance(v, (str, list, tuple))) > _MAX_SIZE * 10:
                    return UNKNOWN
        kwargs = {k: self.python_function(v) for k, v in kwargs.items()}
        result = self.native(getattr(owner, name), *args, **kwargs)
        self.known(owner)
        return self.known(result)

    def call_function(self, fn: _Function, args: List[Any], kwargs: Dict[str, Any]) -> Any:
        if self.depth >= _MAX_DEPTH:
            raise _Stop(NOTE_LIMIT)
        env = _Env(fn.env)
        if fn.owner is not None and args:
            env.method = (fn.owner, args[0])
        self.bind(fn, args, kwargs, env)
        if isinstance(fn.node, ast.Lambda):
            return self.eval(fn.node.body, env)

        for node in _walk_scope(fn.node.body):
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
                env.locals.add(node.id)
            elif isinstance(node, ast.Global):
                env.globals.update(node.names)
        env.locals -= env.globals
        self.depth += 1
        try:
            self.block(fn.node.body, env)
        except _Return as result:
            return result.value
        finally:
            self.depth -= 1
        return None

    def bind(self, fn: _Function, args: List[Any], kwargs: Dict[str, Any], env: _Env) -> None:
        """Match arguments to parameters, with Python's own error texts."""
        spec = fn.node.args
        title = f"{fn.owner.__name__}.{fn.name}" if fn.owner is not None else fn.name
        names = [a.arg for a in getattr(spec, "posonlyargs", []) + spec.args]
        kw_names = [a.arg for a in spec.kwonlyargs]
        values = dict(zip(names, args))
        if len(args) > len(names):
            if spec.vararg is None:
                was = "was" if len(args) == 1 else "were"
                low = len(names) - len(fn.defaults)
                takes = f"from {low} to {len(names)}" if fn.defaults else str(len(names))
                plural = "" if takes == "1" else "s"
                raise _UserError(TypeError(
                    f"{title}() takes {takes} positional argument{plural} "
                    f"but {len(args)} {was} given"))
        if spec.vararg is not None:
            values[spec.vararg.arg] = tuple(args[len(names):])
        extra: Dict[str, Any] = {}
        for key, value in kwargs.items():
            if key in names or key in kw_names:
                if key in values:
                    raise _UserError(TypeError(
                        f"{title}() got multiple values for argument '{key}'"))
                values[key] = value
            elif spec.kwarg is not None:
                extra[key] = value
            else:
                raise _UserError(TypeError(
                    f"{title}() got an unexpected keyword argument '{key}'"))
        if spec.kwarg is not None:
            values[spec.kwarg.arg] = extra
        for name, default in zip(names[len(names) - len(fn.defaults):], fn.defaults):
            values.setdefault(name, default)
        for name, node, default in zip(kw_names, spec.kw_defaults, fn.kw_defaults):
            if node is not None:
                values.setdefault(name, default)
        for group, label in ((names, "positional"), (kw_names, "keyword-only")):
            missing = [n for n in group if n not in values]
            if missing:
                plural = "s" if len(missing) > 1 else ""
                raise _UserError(TypeError(
                    f"{title}() missing {len(missing)} required {label} "
                    f"argument{plural}: {_join_names(missing)}"))
        env.vars.update(values)


def simulate_output(code: str) -> List[str]:
    """Predicted output of the code, one item per line ([] if it prints
    nothing or has a syntax error)."""
    try:
        tree = ast.parse(code)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return []
    return _Simulator(tree).run()
