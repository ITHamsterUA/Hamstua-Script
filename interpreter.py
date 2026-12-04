import importlib
import operator
import re
import threading

from lexer import tokenize
from hamstua_parser import Parser


class BreakSig(BaseException):
    pass


class ContinueSig(BaseException):
    pass


class ReturnSig(BaseException):
    def __init__(self, value):
        self.value = value


OPS = {
    "+": operator.add, "-": operator.sub, "*": operator.mul,
    "/": operator.truediv, "div": operator.floordiv, "%": operator.mod,
    "**": operator.pow, "@": operator.matmul,
    "&": operator.and_, "|": operator.or_, "^": operator.xor,
    "<<": operator.lshift, ">>": operator.rshift,
    "==": operator.eq, "!=": operator.ne,
    "<": operator.lt, ">": operator.gt, "<=": operator.le, ">=": operator.ge,
    "in": lambda a, b: a in b, "not in": lambda a, b: a not in b,
    "is": operator.is_, "is not": operator.is_not,
}


class ClassObj:
    def __init__(self, name, methods, attrs, bases):
        self.name = name
        self.methods = methods
        self.attrs = attrs
        self.bases = bases

    def find(self, name):
        if name in self.methods:
            return self.methods[name]
        if name in self.attrs:
            return self.attrs[name]
        for base in self.bases:
            if isinstance(base, ClassObj):
                found = base.find(name)
                if found is not None:
                    return found
        return None


def class_is_sub(a, b):
    if a is b:
        return True
    return any(isinstance(x, ClassObj) and class_is_sub(x, b) for x in a.bases)


def h_isinstance(obj, cls):
    if isinstance(cls, tuple):
        return any(h_isinstance(obj, c) for c in cls)
    if isinstance(cls, ClassObj):
        return isinstance(obj, Instance) and class_is_sub(obj.cls, cls)
    return isinstance(obj, cls)


def h_type(obj):
    return obj.cls if isinstance(obj, Instance) else type(obj)


CURRENT = {"interp": None}


def to_str(value):
    if isinstance(value, Instance):
        method = value.cls.find("__str__")
        if isinstance(method, Function):
            return str(method.call([value]))
        return f"<{value.cls.name} object>"
    return str(value)


def to_repr(value):
    if isinstance(value, Instance):
        method = value.cls.find("__repr__")
        if isinstance(method, Function):
            return str(method.call([value]))
        return f"<{value.cls.name} object>"
    return repr(value)


def h_print(*args, sep=" ", end="\n"):
    print(sep.join(to_str(a) for a in args), end=end)


BUILTINS = {
    "print": h_print, "input": input, "len": len, "range": range,
    "int": int, "str": to_str, "float": float, "bool": bool, "abs": abs,
    "list": list, "dict": dict, "set": set, "tuple": tuple, "frozenset": frozenset,
    "bytes": bytes, "min": min, "max": max, "sum": sum, "sorted": sorted,
    "round": round, "any": any, "all": all, "enumerate": enumerate, "zip": zip,
    "map": map, "filter": filter, "next": next, "iter": iter, "callable": callable,
    "format": format, "id": id, "hash": hash, "reversed": reversed, "divmod": divmod,
    "pow": pow, "chr": chr, "ord": ord, "hex": hex, "bin": bin, "oct": oct,
    "repr": to_repr, "hasattr": hasattr, "getattr": getattr, "setattr": setattr,
    "isinstance": h_isinstance, "type": h_type, "property": property,
    "BaseException": BaseException, "Exception": Exception,
    "ValueError": ValueError, "TypeError": TypeError, "KeyError": KeyError,
    "IndexError": IndexError, "ZeroDivisionError": ZeroDivisionError,
    "NameError": NameError, "AttributeError": AttributeError,
    "AssertionError": AssertionError, "RuntimeError": RuntimeError,
    "StopIteration": StopIteration, "ImportError": ImportError,
    "LookupError": LookupError, "ArithmeticError": ArithmeticError,
    "NotImplementedError": NotImplementedError,
}

ALLOWED_MODULES = {"math", "random", "time", "string"}


class Env:
    def __init__(self, parent=None):
        self.vars = {}
        self.parent = parent
        self.global_names = set()
        self.nonlocal_names = set()
        self.owner = None
        self.self_obj = None
        self.yields = None
        self.emit = None

    def get(self, name):
        env = self
        while env is not None:
            if name in env.vars:
                return env.vars[name]
            env = env.parent
        raise NameError(f"Hamstua: змінна {name!r} не визначена")

    def set(self, name, value):
        if name in self.global_names:
            root = self
            while root.parent is not None:
                root = root.parent
            root.vars[name] = value
        elif name in self.nonlocal_names:
            env = self.parent
            while env is not None and name not in env.vars:
                env = env.parent
            if env is None:
                raise SyntaxError(f"Hamstua: nonlocal {name!r} не знайдено")
            env.vars[name] = value
        else:
            self.vars[name] = value


def bind_params(fname, params, args, kwargs, env, default_env, interp):
    pos = list(args)
    kw = dict(kwargs)
    kwonly = False
    for kind, name, default in params:
        if kind == "/":
            continue
        if kind == "*":
            kwonly = True
            if name is not None:
                env.set(name, tuple(pos))
                pos = []
            continue
        if kind == "**":
            env.set(name, dict(kw))
            kw = {}
            continue
        if not kwonly and pos:
            env.set(name, pos.pop(0))
        elif name in kw:
            env.set(name, kw.pop(name))
        elif default is not None:
            env.set(name, interp.eval(default, default_env))
        else:
            raise TypeError(f"Hamstua: {fname}() не отримала аргумент {name!r}")
    if pos:
        raise TypeError(f"Hamstua: {fname}() отримала забагато позиційних аргументів")
    if kw:
        raise TypeError(f"Hamstua: {fname}() отримала неочікувані аргументи {sorted(kw)}")


class LazyGen:
    """Ледачий генератор: тіло функції виконується в окремому потоці і
    віддає значення по одному, на кожен next()."""

    def __init__(self, body_fn):
        self.body_fn = body_fn
        self.started = False
        self.done = False
        self.error = None
        self.value = None
        self.to_consumer = threading.Semaphore(0)
        self.to_worker = threading.Semaphore(0)

    def _run(self):
        try:
            self.body_fn(self._emit)
        except BaseException as e:
            self.error = e
        finally:
            self.done = True
            self.to_consumer.release()

    def _emit(self, value):
        self.value = value
        self.to_consumer.release()
        self.to_worker.acquire()

    def __iter__(self):
        return self

    def __next__(self):
        if self.done:
            raise StopIteration
        if not self.started:
            self.started = True
            threading.Thread(target=self._run, daemon=True).start()
        else:
            self.to_worker.release()
        self.to_consumer.acquire()
        if self.done:
            if self.error is not None:
                err, self.error = self.error, None
                raise err
            raise StopIteration
        return self.value


class Coroutine:
    def __init__(self, thunk):
        self.thunk = thunk

    def run(self):
        return self.thunk()


def has_yield(x):
    if isinstance(x, tuple) and x and isinstance(x[0], str):
        if x[0] == "yield_expr":
            return True
        if x[0] in ("def", "class", "lambda"):
            return False
        return any(has_yield(c) for c in x[1:])
    if isinstance(x, (list, tuple)):
        return any(has_yield(c) for c in x)
    return False


class Function:
    def __init__(self, name, params, body, closure, interp):
        self.name = name
        self.params = params
        self.body = body
        self.closure = closure
        self.interp = interp
        self.owner = None
        self.is_gen = has_yield(body)
        self.is_async = False

    def _invoke(self, args, kwargs):
        env = Env(self.closure)
        env.owner = self.owner
        env.self_obj = args[0] if (self.owner is not None and args) else None
        bind_params(self.name, self.params, args, kwargs, env, self.closure, self.interp)
        if self.is_gen:
            def body_fn(emit):
                env.emit = emit
                try:
                    self.interp.run_block(self.body, env)
                except ReturnSig:
                    pass
            return LazyGen(body_fn)
        try:
            self.interp.run_block(self.body, env)
        except ReturnSig as r:
            return r.value
        return None

    def call(self, args, kwargs=None):
        kwargs = kwargs or {}
        if self.is_async:
            return Coroutine(lambda: self._invoke(args, kwargs))
        return self._invoke(args, kwargs)


class Lambda:
    def __init__(self, params, body, closure, interp):
        self.params = params
        self.body = body
        self.closure = closure
        self.interp = interp

    def call(self, args, kwargs=None):
        env = Env(self.closure)
        bind_params("lambda", self.params, args, kwargs or {}, env, self.closure, self.interp)
        return self.interp.eval(self.body, env)


class Instance:
    def __init__(self, cls):
        self.cls = cls
        self.attrs = {}


class BoundMethod:
    def __init__(self, func, obj):
        self.func = func
        self.obj = obj

    def call(self, args, kwargs=None):
        return self.func.call([self.obj] + list(args), kwargs)


class SuperProxy:
    def __init__(self, owner, obj):
        self.owner = owner
        self.obj = obj


def call_value(func, args, kwargs):
    if isinstance(func, (Function, Lambda, BoundMethod)):
        return func.call(args, kwargs)
    if isinstance(func, ClassObj):
        inst = Instance(func)
        init = func.find("__init__")
        if isinstance(init, Function):
            init.call([inst] + list(args), kwargs)
        return inst
    return func(*args, **kwargs)


def split_fspec(inner):
    depth = 0
    in_q = None
    split_at = None
    conv_at = None
    conv = None
    k = 0
    while k < len(inner):
        ch = inner[k]
        if in_q:
            if ch == in_q:
                in_q = None
        elif ch in "\"'":
            in_q = ch
        elif ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        elif depth == 0 and ch == "!" and k + 1 < len(inner) and inner[k + 1] in "rsa" \
                and (k + 2 == len(inner) or inner[k + 2] == ":"):
            conv_at = k
            conv = inner[k + 1]
            break
        elif depth == 0 and ch == ":":
            split_at = k
            break
        k += 1
    if conv_at is not None:
        rest = inner[conv_at + 2:]
        spec = rest[1:] if rest.startswith(":") else ""
        return inner[:conv_at], spec, conv
    if split_at is not None:
        return inner[:split_at], inner[split_at + 1:], None
    return inner, "", None


class Interpreter:
    def __init__(self):
        CURRENT["interp"] = self
        self.globals = Env()
        for name, value in BUILTINS.items():
            self.globals.set(name, value)
        self.globals.set("__name__", "__main__")

    def run(self, stmts):
        self.run_block(stmts, self.globals)

    def run_block(self, stmts, env):
        for s in stmts:
            self.exec(s, env)

    def load_module(self, name):
        if name.split(".")[0] not in ALLOWED_MODULES:
            raise ImportError(f"Hamstua: модуль {name!r} не дозволено імпортувати")
        return importlib.import_module(name)

    def get_attribute(self, base, name):
        if isinstance(base, Instance):
            if name in base.attrs:
                return base.attrs[name]
            found = base.cls.find(name)
            if found is None:
                raise AttributeError(f"Hamstua: у об'єкта немає атрибута {name!r}")
            if isinstance(found, property):
                return call_value(found.fget, [base], {})
            if isinstance(found, Function):
                return BoundMethod(found, base)
            return found
        if isinstance(base, ClassObj):
            found = base.find(name)
            if found is None:
                raise AttributeError(f"Hamstua: у класу немає атрибута {name!r}")
            return found
        if isinstance(base, SuperProxy):
            for parent in base.owner.bases:
                if isinstance(parent, ClassObj):
                    found = parent.find(name)
                    if found is not None:
                        if isinstance(found, property):
                            return call_value(found.fget, [base.obj], {})
                        if isinstance(found, Function):
                            return BoundMethod(found, base.obj)
                        return found
            raise AttributeError(f"Hamstua: super() не знайшла атрибут {name!r}")
        return getattr(base, name)

    def exec(self, node, env):
        kind = node[0]
        if kind == "expr":
            self.eval(node[1], env)
        elif kind == "async":
            inner = node[1]
            self.exec(inner, env)
            if inner[0] in ("def", "decorated"):
                target = inner[2] if inner[0] == "decorated" else inner
                fn = env.get(target[1])
                if isinstance(fn, Function):
                    fn.is_async = True
        elif kind == "assign":
            _, target, op, value_node = node
            if op == "=":
                self.assign_target(target, self.eval(value_node, env), env)
            else:
                current = self.eval(target, env)
                new = OPS[op[:-1]](current, self.eval(value_node, env))
                self.assign_target(target, new, env)
        elif kind == "chain_assign":
            value = self.eval(node[2], env)
            for t in node[1]:
                self.assign_target(t, value, env)
        elif kind == "unpack":
            self.assign_unpack(node[1], list(self.eval(node[2], env)), env)
        elif kind == "decorated":
            decs, inner = node[1], node[2]
            self.exec(inner, env)
            name = inner[1]
            obj = env.get(name)
            for d in reversed(decs):
                obj = call_value(self.eval(d, env), [obj], {})
            env.set(name, obj)
        elif kind == "if":
            for cond, body in node[1]:
                if self.eval(cond, env):
                    self.run_block(body, env)
                    return
            self.run_block(node[2], env)
        elif kind == "while":
            broke = False
            while self.eval(node[1], env):
                try:
                    self.run_block(node[2], env)
                except BreakSig:
                    broke = True
                    break
                except ContinueSig:
                    continue
            if not broke:
                self.run_block(node[3], env)
        elif kind == "for":
            broke = False
            for item in self.eval(node[2], env):
                self.assign_target(node[1], item, env)
                try:
                    self.run_block(node[3], env)
                except BreakSig:
                    broke = True
                    break
                except ContinueSig:
                    continue
            if not broke:
                self.run_block(node[4], env)
        elif kind == "def":
            env.set(node[1], Function(node[1], node[2], node[3], env, self))
        elif kind == "class":
            class_env = Env(env)
            self.run_block(node[2], class_env)
            methods, attrs = {}, {}
            for k, v in class_env.vars.items():
                if isinstance(v, (Function, property)):
                    methods[k] = v
                else:
                    attrs[k] = v
            bases = [self.eval(b, env) for b in node[3]]
            cls = ClassObj(node[1], methods, attrs, bases)
            for v in methods.values():
                fn = v if isinstance(v, Function) else getattr(v, "fget", None)
                if isinstance(fn, Function):
                    fn.owner = cls
            env.set(node[1], cls)
        elif kind == "try":
            body, handlers, else_body, final_body = node[1], node[2], node[3], node[4]
            try:
                try:
                    self.run_block(body, env)
                except Exception as e:
                    for exc_node, name, hbody in handlers:
                        if exc_node is None or isinstance(e, self.eval(exc_node, env)):
                            if name:
                                env.set(name, e)
                            self.run_block(hbody, env)
                            break
                    else:
                        raise
                else:
                    self.run_block(else_body, env)
            finally:
                self.run_block(final_body, env)
        elif kind == "with":
            self.run_with(node[1], node[2], env)
        elif kind == "match":
            subject = self.eval(node[1], env)
            for pat, guard, body in node[2]:
                bindings = {}
                if self.match_pattern(pat, subject, env, bindings):
                    for k, v in bindings.items():
                        env.set(k, v)
                    if guard is None or self.eval(guard, env):
                        self.run_block(body, env)
                        return
        elif kind == "raise":
            value = self.eval(node[1], env)
            if not isinstance(value, BaseException):
                value = RuntimeError(str(value))
            if node[2] is not None:
                raise value from self.eval(node[2], env)
            raise value
        elif kind == "reraise":
            raise
        elif kind == "assert":
            if not self.eval(node[1], env):
                raise AssertionError("" if node[2] is None else self.eval(node[2], env))
        elif kind == "global":
            env.global_names.update(node[1])
        elif kind == "nonlocal":
            env.nonlocal_names.update(node[1])
        elif kind == "del":
            for t in node[1]:
                self.delete(t, env)
        elif kind == "import":
            module = self.load_module(node[1])
            env.set(node[2] or node[1].split(".")[0], module)
        elif kind == "from":
            module = self.load_module(node[1])
            for name, alias in node[2]:
                env.set(alias or name, getattr(module, name))
        elif kind == "return":
            raise ReturnSig(None if node[1] is None else self.eval(node[1], env))
        elif kind == "break":
            raise BreakSig()
        elif kind == "continue":
            raise ContinueSig()
        elif kind == "pass":
            pass

    def run_with(self, items, body, env):
        if not items:
            self.run_block(body, env)
            return
        ctx_node, target = items[0]
        ctx = self.eval(ctx_node, env)
        value = call_value(self.get_attribute(ctx, "__enter__"), [], {})
        if target is not None:
            self.assign_target(target, value, env)
        exit_fn = self.get_attribute(ctx, "__exit__")
        try:
            self.run_with(items[1:], body, env)
        except BaseException as ex:
            if not call_value(exit_fn, [type(ex), ex, ex.__traceback__], {}):
                raise
        else:
            call_value(exit_fn, [None, None, None], {})

    def match_pattern(self, p, value, env, bindings):
        kind = p[0]
        if kind == "wild":
            return True
        if kind == "capture":
            bindings[p[1]] = value
            return True
        if kind == "value":
            want = self.eval(p[1], env)
            if want is None or isinstance(want, bool):
                return value is want
            return value == want
        if kind == "or_pat":
            return any(self.match_pattern(alt, value, env, bindings) for alt in p[1])
        if kind == "map":
            if not isinstance(value, dict):
                return False
            for key_node, sub in p[1]:
                key = self.eval(key_node, env)
                if key not in value or not self.match_pattern(sub, value[key], env, bindings):
                    return False
            return True
        if kind == "class_pat":
            cls = self.eval(p[1], env)
            if not h_isinstance(value, cls):
                return False
            for i, sub in enumerate(p[2]):
                if isinstance(value, Instance):
                    names = value.cls.find("__match_args__") or ()
                    attr = self.get_attribute(value, names[i])
                else:
                    attr = value
                if not self.match_pattern(sub, attr, env, bindings):
                    return False
            for name, sub in p[3]:
                attr = self.get_attribute(value, name) if isinstance(value, Instance) else getattr(value, name)
                if not self.match_pattern(sub, attr, env, bindings):
                    return False
            return True
        if kind == "seq":
            if not isinstance(value, (list, tuple)):
                return False
            items = p[1]
            star = [i for i, it in enumerate(items) if it[0] == "star_pat"]
            if not star:
                if len(items) != len(value):
                    return False
                return all(self.match_pattern(it, v, env, bindings) for it, v in zip(items, value))
            i = star[0]
            before, after = items[:i], items[i + 1:]
            if len(value) < len(before) + len(after):
                return False
            tail = list(value[len(value) - len(after):]) if after else []
            mid = list(value[len(before):len(value) - len(after)])
            if not all(self.match_pattern(it, v, env, bindings) for it, v in zip(before, value)):
                return False
            if not all(self.match_pattern(it, v, env, bindings) for it, v in zip(after, tail)):
                return False
            if items[i][1] != "_":
                bindings[items[i][1]] = mid
            return True
        raise RuntimeError(f"Hamstua: невідомий шаблон {kind}")

    def assign_unpack(self, items, vals, env):
        star = [i for i, it in enumerate(items) if it[0] == "star"]
        if not star:
            if len(vals) != len(items):
                raise ValueError(f"Hamstua: очікувалось {len(items)} значень, отримано {len(vals)}")
            for it, v in zip(items, vals):
                self.assign_target(it, v, env)
            return
        i = star[0]
        n_after = len(items) - i - 1
        if len(vals) < len(items) - 1:
            raise ValueError("Hamstua: замало значень для розпакування")
        for it, v in zip(items[:i], vals[:i]):
            self.assign_target(it, v, env)
        self.assign_target(items[i][1], list(vals[i:len(vals) - n_after]), env)
        tail = vals[len(vals) - n_after:] if n_after else []
        for it, v in zip(items[i + 1:], tail):
            self.assign_target(it, v, env)

    def assign_target(self, target, value, env):
        kind = target[0]
        if kind == "var":
            env.set(target[1], value)
        elif kind == "index":
            container = self.eval(target[1], env)
            container[self.eval(target[2], env)] = value
        elif kind == "attr":
            base = self.eval(target[1], env)
            if isinstance(base, Instance):
                base.attrs[target[2]] = value
            else:
                setattr(base, target[2], value)
        elif kind in ("tuple", "list"):
            self.assign_unpack(target[1], list(value), env)
        else:
            raise SyntaxError("Hamstua: неможливо присвоїти значення цьому виразу")

    def delete(self, target, env):
        if target[0] == "var":
            if target[1] not in env.vars:
                raise NameError(f"Hamstua: змінна {target[1]!r} не визначена")
            del env.vars[target[1]]
        elif target[0] == "index":
            container = self.eval(target[1], env)
            del container[self.eval(target[2], env)]
        else:
            base = self.eval(target[1], env)
            if isinstance(base, Instance):
                del base.attrs[target[2]]
            else:
                delattr(base, target[2])

    def format_string(self, text, env):
        out = []
        i = 0
        n = len(text)
        while i < n:
            if text.startswith("{{", i):
                out.append("{")
                i += 2
            elif text.startswith("}}", i):
                out.append("}")
                i += 2
            elif text[i] == "{":
                depth = 0
                j = i + 1
                while j < n:
                    if text[j] == "{":
                        depth += 1
                    elif text[j] == "}":
                        if depth == 0:
                            break
                        depth -= 1
                    j += 1
                if j >= n:
                    raise SyntaxError("Hamstua: незакрита { у f-рядку")
                expr_src, spec, conv = split_fspec(text[i + 1:j])
                value = self.eval(Parser(tokenize(expr_src.strip())).expr(), env)
                if conv == "r":
                    value = repr(value)
                elif conv == "s":
                    value = str(value)
                elif conv == "a":
                    value = ascii(value)
                out.append(format(to_str(value) if conv is None and not spec else value, spec)
                           if not isinstance(value, Instance) else format(to_str(value), spec))
                i = j + 1
            else:
                out.append(text[i])
                i += 1
        return "".join(out)

    def iter_comp(self, env, clauses):
        comp_env = Env(env)

        def rec(level):
            if level == len(clauses):
                yield comp_env
                return
            target, iterable, conds = clauses[level]
            for item in self.eval(iterable, comp_env):
                self.assign_target(target, item, comp_env)
                if all(self.eval(c, comp_env) for c in conds):
                    yield from rec(level + 1)

        return rec(0)

    def eval(self, node, env):
        kind = node[0]
        if kind == "lit":
            return node[1]
        if kind == "var":
            return env.get(node[1])
        if kind == "fstr":
            return self.format_string(node[1], env)
        if kind == "concat":
            result = None
            for part in node[1]:
                piece = self.eval(part, env)
                result = piece if result is None else result + piece
            return result
        if kind == "neg":
            return -self.eval(node[1], env)
        if kind == "pos":
            return +self.eval(node[1], env)
        if kind == "inv":
            return ~self.eval(node[1], env)
        if kind == "not":
            return not self.eval(node[1], env)
        if kind == "bin":
            return OPS[node[1]](self.eval(node[2], env), self.eval(node[3], env))
        if kind == "chain":
            left = self.eval(node[1], env)
            for op, right_node in node[2]:
                right = self.eval(right_node, env)
                if not OPS[op](left, right):
                    return False
                left = right
            return True
        if kind == "and":
            left = self.eval(node[1], env)
            return self.eval(node[2], env) if left else left
        if kind == "or":
            left = self.eval(node[1], env)
            return left if left else self.eval(node[2], env)
        if kind == "ternary":
            return self.eval(node[2], env) if self.eval(node[1], env) else self.eval(node[3], env)
        if kind == "walrus":
            value = self.eval(node[2], env)
            env.set(node[1], value)
            return value
        if kind == "yield_expr":
            e = env
            while e is not None and e.emit is None:
                e = e.parent
            if e is None:
                raise SyntaxError("Hamstua: yield поза функцією-генератором")
            e.emit(None if node[1] is None else self.eval(node[1], env))
            return None
        if kind == "await":
            value = self.eval(node[1], env)
            return value.run() if isinstance(value, Coroutine) else value
        if kind == "call":
            if node[1] == ("var", "super") and not node[2] and not node[3]:
                e = env
                while e is not None and e.owner is None:
                    e = e.parent
                if e is None:
                    raise RuntimeError("Hamstua: super() поза методом класу")
                return SuperProxy(e.owner, e.self_obj)
            func = self.eval(node[1], env)
            args = []
            for a in node[2]:
                if a[0] == "star":
                    args.extend(self.eval(a[1], env))
                else:
                    args.append(self.eval(a, env))
            kwargs = {}
            for name, v in node[3]:
                if name == "**":
                    kwargs.update(self.eval(v, env))
                else:
                    kwargs[name] = self.eval(v, env)
            return call_value(func, args, kwargs)
        if kind == "attr":
            return self.get_attribute(self.eval(node[1], env), node[2])
        if kind == "index":
            return self.eval(node[1], env)[self.eval(node[2], env)]
        if kind == "slice":
            base = self.eval(node[1], env)
            parts = [None if p is None else self.eval(p, env) for p in (node[2], node[3], node[4])]
            return base[slice(*parts)]
        if kind in ("list", "tuple", "set"):
            out = []
            for item in node[1]:
                if item[0] == "star":
                    out.extend(self.eval(item[1], env))
                else:
                    out.append(self.eval(item, env))
            if kind == "list":
                return out
            if kind == "tuple":
                return tuple(out)
            return set(out)
        if kind == "dict":
            result = {}
            for k, v in node[1]:
                if k[0] == "dstar":
                    result.update(self.eval(k[1], env))
                else:
                    result[self.eval(k, env)] = self.eval(v, env)
            return result
        if kind == "listcomp":
            return [self.eval(node[1], e) for e in self.iter_comp(env, node[2])]
        if kind == "setcomp":
            return {self.eval(node[1], e) for e in self.iter_comp(env, node[2])}
        if kind == "dictcomp":
            return {self.eval(node[1], e): self.eval(node[2], e) for e in self.iter_comp(env, node[3])}
        if kind == "genexp":
            return iter([self.eval(node[1], e) for e in self.iter_comp(env, node[2])])
        if kind == "lambda":
            return Lambda(node[1], node[2], env, self)
        raise RuntimeError(f"Hamstua: невідомий вузол {kind}")
