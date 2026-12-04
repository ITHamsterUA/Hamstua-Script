class Parser:
    AUG = ("+=", "-=", "*=", "/=", "%=", "**=", "&=", "|=", "^=", "<<=", ">>=", "@=")
    CMP = ("==", "!=", "<", ">", "<=", ">=")

    def __init__(self, tokens):
        self.tokens = tokens
        self.pos = 0

    def peek(self, n=0):
        return self.tokens[min(self.pos + n, len(self.tokens) - 1)]

    def advance(self):
        tok = self.tokens[self.pos]
        self.pos += 1
        return tok

    def at(self, kind, value=None, n=0):
        tok = self.peek(n)
        return tok[0] == kind and (value is None or tok[1] == value)

    def expect(self, kind, value=None):
        if not self.at(kind, value):
            tok = self.peek()
            raise SyntaxError(f"Hamstua: очікував {value or kind}, отримав {tok[1]!r} у рядку {tok[2]}")
        return self.advance()

    def at_end(self):
        return self.at("NEWLINE") or self.at("DEDENT") or self.at("EOF")

    def parse(self):
        stmts = []
        while not self.at("EOF"):
            if self.at("NEWLINE"):
                self.advance()
                continue
            stmts.append(self.statement())
        return stmts

    def suite(self):
        self.expect("OP", ":")
        if not self.at("NEWLINE"):
            stmts = [self.simple()]
            while self.at("OP", ";"):
                self.advance()
                if self.at_end():
                    break
                stmts.append(self.simple())
            if self.at("NEWLINE"):
                self.advance()
            return stmts
        while self.at("NEWLINE"):
            self.advance()
        self.expect("INDENT")
        stmts = []
        while not self.at("DEDENT") and not self.at("EOF"):
            if self.at("NEWLINE"):
                self.advance()
                continue
            stmts.append(self.statement())
        self.expect("DEDENT")
        return stmts

    def else_suite(self):
        if self.at("KW", "else"):
            self.advance()
            return self.suite()
        return []

    def dotted_name(self):
        name = self.expect("ID")[1]
        while self.at("OP", "."):
            self.advance()
            name += "." + self.expect("ID")[1]
        return name

    def is_match(self):
        i = self.pos
        while self.tokens[i][0] not in ("NEWLINE", "EOF"):
            i += 1
        return (i > self.pos and self.tokens[i - 1][0] == "OP" and self.tokens[i - 1][1] == ":"
                and i + 1 < len(self.tokens) and self.tokens[i + 1][0] == "INDENT")

    def statement(self):
        if self.at("OP", "@"):
            decs = []
            while self.at("OP", "@"):
                self.advance()
                decs.append(self.expr())
                self.expect("NEWLINE")
            inner = self.statement()
            if inner[0] not in ("def", "class"):
                raise SyntaxError("Hamstua: декоратор має стояти перед fn або class")
            return ("decorated", decs, inner)
        if self.at("KW", "async"):
            self.advance()
            return ("async", self.statement())
        if self.at("KW", "if"):
            self.advance()
            branches = [(self.expr(), self.suite())]
            while self.at("KW", "elif"):
                self.advance()
                branches.append((self.expr(), self.suite()))
            return ("if", branches, self.else_suite())
        if self.at("KW", "while"):
            self.advance()
            cond = self.expr()
            body = self.suite()
            return ("while", cond, body, self.else_suite())
        if self.at("KW", "for"):
            self.advance()
            target = self.target_list()
            self.expect("KW", "in")
            iterable = self.expr()
            body = self.suite()
            return ("for", target, iterable, body, self.else_suite())
        if self.at("KW", "fn"):
            self.advance()
            name = self.expect("ID")[1]
            self.expect("OP", "(")
            params = self.params(")")
            if self.at("OP", "->"):
                self.advance()
                self.expr()
            return ("def", name, params, self.suite())
        if self.at("KW", "class"):
            self.advance()
            name = self.expect("ID")[1]
            bases = []
            if self.at("OP", "("):
                self.advance()
                bases = self.comma_list(")")
            return ("class", name, self.suite(), bases)
        if self.at("KW", "try"):
            self.advance()
            body = self.suite()
            handlers = []
            while self.at("KW", "except"):
                self.advance()
                if self.at("OP", "*"):
                    self.advance()
                exc = None
                name = None
                if not self.at("OP", ":"):
                    exc = self.expr()
                    if self.at("KW", "as"):
                        self.advance()
                        name = self.expect("ID")[1]
                handlers.append((exc, name, self.suite()))
            else_body = self.else_suite()
            final_body = []
            if self.at("KW", "finally"):
                self.advance()
                final_body = self.suite()
            if not handlers and not final_body:
                raise SyntaxError("Hamstua: try має мати except або finally")
            return ("try", body, handlers, else_body, final_body)
        if self.at("KW", "with"):
            self.advance()
            items = []
            while True:
                ctx = self.expr()
                target = None
                if self.at("KW", "as"):
                    self.advance()
                    target = self.postfix()
                items.append((ctx, target))
                if self.at("OP", ","):
                    self.advance()
                    continue
                break
            return ("with", items, self.suite())
        if self.at("ID", "match") and self.is_match():
            return self.match_stmt()
        node = self.simple()
        if self.at("OP", ";"):
            self.advance()
            return node
        if not self.at_end():
            tok = self.peek()
            raise SyntaxError(f"Hamstua: зайвий токен {tok[1]!r} у рядку {tok[2]}")
        return node

    def match_stmt(self):
        self.advance()
        subject = self.expr()
        self.expect("OP", ":")
        while self.at("NEWLINE"):
            self.advance()
        self.expect("INDENT")
        cases = []
        while not self.at("DEDENT") and not self.at("EOF"):
            if self.at("NEWLINE"):
                self.advance()
                continue
            self.expect("ID", "case")
            pat = self.pattern()
            guard = None
            if self.at("KW", "if"):
                self.advance()
                guard = self.expr()
            cases.append((pat, guard, self.suite()))
        self.expect("DEDENT")
        return ("match", subject, cases)

    def pattern(self):
        alts = [self.pattern_atom()]
        while self.at("OP", "|"):
            self.advance()
            alts.append(self.pattern_atom())
        return alts[0] if len(alts) == 1 else ("or_pat", alts)

    def pattern_atom(self):
        if self.at("ID", "_"):
            self.advance()
            return ("wild",)
        if self.at("ID") and self.at("OP", "(", 1):
            cls_node = ("var", self.advance()[1])
            self.advance()
            positional, keywords = [], []
            while not self.at("OP", ")"):
                if self.at("ID") and self.at("OP", "=", 1):
                    name = self.advance()[1]
                    self.advance()
                    keywords.append((name, self.pattern()))
                else:
                    positional.append(self.pattern())
                if self.at("OP", ","):
                    self.advance()
                else:
                    break
            self.expect("OP", ")")
            return ("class_pat", cls_node, positional, keywords)
        if self.at("ID") and not self.at("OP", ".", 1) and not self.at("OP", "(", 1):
            return ("capture", self.advance()[1])
        if self.at("OP", "[") or self.at("OP", "("):
            close = "]" if self.advance()[1] == "[" else ")"
            items = []
            while not self.at("OP", close):
                if self.at("OP", "*"):
                    self.advance()
                    items.append(("star_pat", self.expect("ID")[1]))
                else:
                    items.append(self.pattern())
                if self.at("OP", ","):
                    self.advance()
                else:
                    break
            self.expect("OP", close)
            return ("seq", items)
        if self.at("OP", "{"):
            self.advance()
            pairs = []
            while not self.at("OP", "}"):
                key = self.arith()
                self.expect("OP", ":")
                pairs.append((key, self.pattern()))
                if self.at("OP", ","):
                    self.advance()
                else:
                    break
            self.expect("OP", "}")
            return ("map", pairs)
        return ("value", self.arith())

    def params(self, close):
        params = []
        while not self.at("OP", close):
            if self.at("OP", "/"):
                self.advance()
                params.append(("/", None, None))
                if self.at("OP", ","):
                    self.advance()
                continue
            if self.at("OP", "*") and (self.at("OP", ",", 1) or self.at("OP", close, 1)):
                self.advance()
                params.append(("*", None, None))
                if self.at("OP", ","):
                    self.advance()
                continue
            kind = ""
            if self.at("OP", "**"):
                self.advance()
                kind = "**"
            elif self.at("OP", "*"):
                self.advance()
                kind = "*"
            name = self.expect("ID")[1]
            if close == ")" and self.at("OP", ":"):
                self.advance()
                self.expr()
            default = None
            if self.at("OP", "="):
                self.advance()
                default = self.expr()
            params.append((kind, name, default))
            if self.at("OP", ","):
                self.advance()
            else:
                break
        self.expect("OP", close)
        return params

    def check_target(self, t):
        if t[0] in ("var", "index", "attr"):
            return
        if t[0] in ("tuple", "list"):
            for item in t[1]:
                self.check_target(item)
            return
        if t[0] == "star":
            self.check_target(t[1])
            return
        raise SyntaxError("Hamstua: неможливо присвоїти значення цьому виразу")

    def star_or_expr(self):
        if self.at("OP", "*"):
            self.advance()
            return ("star", self.postfix())
        return self.expr()

    def exprlist(self):
        first = self.star_or_expr()
        if not self.at("OP", ","):
            return first
        items = [first]
        while self.at("OP", ","):
            self.advance()
            if self.at_end() or self.at("OP", "=") or self.at("OP", ";") or self.at("OP", ")"):
                break
            items.append(self.star_or_expr())
        return ("tuple", items)

    def simple(self):
        if self.at("KW", "return"):
            self.advance()
            value = None if self.at_end() or self.at("OP", ";") else self.exprlist()
            return ("return", value)
        if self.at("KW", "raise"):
            self.advance()
            if self.at_end() or self.at("OP", ";"):
                return ("reraise",)
            exc = self.expr()
            cause = None
            if self.at("KW", "from"):
                self.advance()
                cause = self.expr()
            return ("raise", exc, cause)
        if self.at("KW", "assert"):
            self.advance()
            cond = self.expr()
            msg = None
            if self.at("OP", ","):
                self.advance()
                msg = self.expr()
            return ("assert", cond, msg)
        if self.at("KW", "global") or self.at("KW", "nonlocal"):
            kind = self.advance()[1]
            names = [self.expect("ID")[1]]
            while self.at("OP", ","):
                self.advance()
                names.append(self.expect("ID")[1])
            return (kind, names)
        if self.at("KW", "del"):
            self.advance()
            targets = [self.postfix()]
            while self.at("OP", ","):
                self.advance()
                targets.append(self.postfix())
            for t in targets:
                if t[0] not in ("var", "index", "attr"):
                    raise SyntaxError("Hamstua: del підтримує лише змінні, елементи і атрибути")
            return ("del", targets)
        if self.at("KW", "import"):
            self.advance()
            mod = self.dotted_name()
            alias = None
            if self.at("KW", "as"):
                self.advance()
                alias = self.expect("ID")[1]
            return ("import", mod, alias)
        if self.at("KW", "from"):
            self.advance()
            mod = self.dotted_name()
            self.expect("KW", "import")
            names = []
            while True:
                name = self.expect("ID")[1]
                alias = None
                if self.at("KW", "as"):
                    self.advance()
                    alias = self.expect("ID")[1]
                names.append((name, alias))
                if self.at("OP", ","):
                    self.advance()
                else:
                    break
            return ("from", mod, names)
        for kw in ("break", "continue", "pass"):
            if self.at("KW", kw):
                self.advance()
                return (kw,)
        first = self.star_or_expr()
        if self.at("OP", ","):
            items = [first]
            while self.at("OP", ","):
                self.advance()
                if self.at("OP", "="):
                    break
                items.append(self.star_or_expr())
            self.expect("OP", "=")
            for it in items:
                self.check_target(it)
            return ("unpack", items, self.exprlist())
        if self.at("OP", "="):
            parts = [first]
            while self.at("OP", "="):
                self.advance()
                parts.append(self.exprlist())
            targets = parts[:-1]
            for t in targets:
                self.check_target(t)
            if len(targets) == 1:
                return ("assign", targets[0], "=", parts[-1])
            return ("chain_assign", targets, parts[-1])
        if self.at("OP") and self.peek()[1] in self.AUG:
            op = self.advance()[1]
            self.check_target(first)
            return ("assign", first, op, self.exprlist())
        if self.at("OP", ":") and first[0] == "var":
            self.advance()
            self.expr()
            if self.at("OP", "="):
                self.advance()
                return ("assign", first, "=", self.exprlist())
            return ("pass",)
        return ("expr", first)

    def target_item(self):
        if self.at("OP", "*"):
            self.advance()
            return ("star", self.postfix())
        return self.postfix()

    def target_list(self):
        items = [self.target_item()]
        while self.at("OP", ","):
            self.advance()
            if self.at("KW", "in"):
                break
            items.append(self.target_item())
        return items[0] if len(items) == 1 else ("tuple", items)

    def comp_clauses(self):
        clauses = []
        while self.at("KW", "for"):
            self.advance()
            target = self.target_list()
            self.expect("KW", "in")
            iterable = self.or_expr()
            conds = []
            while self.at("KW", "if"):
                self.advance()
                conds.append(self.or_expr())
            clauses.append((target, iterable, conds))
        return clauses

    def expr(self):
        if self.at("ID") and self.at("OP", ":=", 1):
            name = self.advance()[1]
            self.advance()
            return ("walrus", name, self.expr())
        node = self.or_expr()
        if self.at("KW", "if"):
            save = self.pos
            self.advance()
            cond = self.or_expr()
            if self.at("KW", "else"):
                self.advance()
                return ("ternary", cond, node, self.expr())
            self.pos = save
        return node

    def or_expr(self):
        node = self.and_expr()
        while self.at("KW", "or"):
            self.advance()
            node = ("or", node, self.and_expr())
        return node

    def and_expr(self):
        node = self.not_expr()
        while self.at("KW", "and"):
            self.advance()
            node = ("and", node, self.not_expr())
        return node

    def not_expr(self):
        if self.at("KW", "not") and not self.at("KW", "in", 1):
            self.advance()
            return ("not", self.not_expr())
        return self.comparison()

    def cmp_op(self):
        if self.at("OP") and self.peek()[1] in self.CMP:
            return self.advance()[1]
        if self.at("KW", "in"):
            self.advance()
            return "in"
        if self.at("KW", "not") and self.at("KW", "in", 1):
            self.advance()
            self.advance()
            return "not in"
        if self.at("KW", "is"):
            self.advance()
            if self.at("KW", "not"):
                self.advance()
                return "is not"
            return "is"
        return None

    def comparison(self):
        left = self.bitor()
        ops = []
        while True:
            op = self.cmp_op()
            if op is None:
                break
            ops.append((op, self.bitor()))
        if not ops:
            return left
        if len(ops) == 1:
            return ("bin", ops[0][0], left, ops[0][1])
        return ("chain", left, ops)

    def bitor(self):
        node = self.bitxor()
        while self.at("OP", "|"):
            self.advance()
            node = ("bin", "|", node, self.bitxor())
        return node

    def bitxor(self):
        node = self.bitand()
        while self.at("OP", "^"):
            self.advance()
            node = ("bin", "^", node, self.bitand())
        return node

    def bitand(self):
        node = self.shift()
        while self.at("OP", "&"):
            self.advance()
            node = ("bin", "&", node, self.shift())
        return node

    def shift(self):
        node = self.arith()
        while self.at("OP") and self.peek()[1] in ("<<", ">>"):
            op = self.advance()[1]
            node = ("bin", op, node, self.arith())
        return node

    def arith(self):
        node = self.term()
        while self.at("OP") and self.peek()[1] in ("+", "-"):
            op = self.advance()[1]
            node = ("bin", op, node, self.term())
        return node

    def term(self):
        node = self.unary()
        while (self.at("OP") and self.peek()[1] in ("*", "/", "%", "@")) or self.at("KW", "div"):
            op = self.advance()[1]
            node = ("bin", op, node, self.unary())
        return node

    def unary(self):
        if self.at("OP", "-"):
            self.advance()
            return ("neg", self.unary())
        if self.at("OP", "+"):
            self.advance()
            return ("pos", self.unary())
        if self.at("OP", "~"):
            self.advance()
            return ("inv", self.unary())
        return self.power()

    def power(self):
        base = self.postfix()
        if self.at("OP", "**"):
            self.advance()
            return ("bin", "**", base, self.unary())
        return base

    def postfix(self):
        node = self.atom()
        while True:
            if self.at("OP", "("):
                self.advance()
                args, kwargs = self.call_args()
                node = ("call", node, args, kwargs)
            elif self.at("OP", "["):
                self.advance()
                start = None if self.at("OP", ":") else self.expr()
                if self.at("OP", ":"):
                    self.advance()
                    stop = None if (self.at("OP", ":") or self.at("OP", "]")) else self.expr()
                    step = None
                    if self.at("OP", ":"):
                        self.advance()
                        step = None if self.at("OP", "]") else self.expr()
                    self.expect("OP", "]")
                    node = ("slice", node, start, stop, step)
                elif self.at("OP", ","):
                    items = [start]
                    while self.at("OP", ","):
                        self.advance()
                        if self.at("OP", "]"):
                            break
                        items.append(self.expr())
                    self.expect("OP", "]")
                    node = ("index", node, ("tuple", items))
                else:
                    self.expect("OP", "]")
                    node = ("index", node, start)
            elif self.at("OP", "."):
                self.advance()
                node = ("attr", node, self.expect("ID")[1])
            else:
                return node

    def call_args(self):
        args, kwargs = [], []
        while not self.at("OP", ")"):
            if self.at("OP", "**"):
                self.advance()
                kwargs.append(("**", self.expr()))
            elif self.at("OP", "*"):
                self.advance()
                args.append(("star", self.expr()))
            elif self.at("ID") and self.at("OP", "=", 1):
                name = self.advance()[1]
                self.advance()
                kwargs.append((name, self.expr()))
            else:
                first = self.expr()
                if self.at("KW", "for"):
                    args.append(("genexp", first, self.comp_clauses()))
                else:
                    args.append(first)
            if self.at("OP", ","):
                self.advance()
            else:
                break
        self.expect("OP", ")")
        return args, kwargs

    def comma_list(self, close):
        items = []
        while not self.at("OP", close):
            items.append(self.expr())
            if self.at("OP", ","):
                self.advance()
            else:
                break
        self.expect("OP", close)
        return items

    def atom(self):
        kind, value, line = self.advance()
        if kind in ("STRING", "FSTRING"):
            parts = [("fstr", value) if kind == "FSTRING" else ("lit", value)]
            while self.at("STRING") or self.at("FSTRING"):
                k, v, _ = self.advance()
                parts.append(("fstr", v) if k == "FSTRING" else ("lit", v))
            return parts[0] if len(parts) == 1 else ("concat", parts)
        if kind == "NUMBER":
            return ("lit", value)
        if kind == "KW":
            if value == "True":
                return ("lit", True)
            if value == "False":
                return ("lit", False)
            if value == "None":
                return ("lit", None)
            if value == "lambda":
                params = self.params(":")
                return ("lambda", params, self.expr())
            if value == "yield":
                if self.at_end() or (self.at("OP") and self.peek()[1] in (")", "]", "}", ";", ",", "=")):
                    return ("yield_expr", None)
                return ("yield_expr", self.exprlist())
            if value == "await":
                return ("await", self.postfix())
        if kind == "ID":
            return ("var", value)
        if kind == "OP" and value == "...":
            return ("lit", Ellipsis)
        if kind == "OP" and value == "(":
            if self.at("OP", ")"):
                self.advance()
                return ("tuple", [])
            first = self.star_or_expr()
            if self.at("KW", "for"):
                clauses = self.comp_clauses()
                self.expect("OP", ")")
                return ("genexp", first, clauses)
            if self.at("OP", ","):
                items = [first]
                while self.at("OP", ","):
                    self.advance()
                    if self.at("OP", ")"):
                        break
                    items.append(self.star_or_expr())
                self.expect("OP", ")")
                return ("tuple", items)
            self.expect("OP", ")")
            return first
        if kind == "OP" and value == "[":
            if self.at("OP", "]"):
                self.advance()
                return ("list", [])
            first = self.star_or_expr()
            if self.at("KW", "for"):
                clauses = self.comp_clauses()
                self.expect("OP", "]")
                return ("listcomp", first, clauses)
            items = [first]
            while self.at("OP", ","):
                self.advance()
                if self.at("OP", "]"):
                    break
                items.append(self.star_or_expr())
            self.expect("OP", "]")
            return ("list", items)
        if kind == "OP" and value == "{":
            if self.at("OP", "}"):
                self.advance()
                return ("dict", [])
            if self.at("OP", "**"):
                return self.dict_rest([], True)
            first = self.star_or_expr()
            if self.at("OP", ":"):
                self.advance()
                val = self.expr()
                if self.at("KW", "for"):
                    clauses = self.comp_clauses()
                    self.expect("OP", "}")
                    return ("dictcomp", first, val, clauses)
                return self.dict_rest([(first, val)], False)
            if self.at("KW", "for"):
                clauses = self.comp_clauses()
                self.expect("OP", "}")
                return ("setcomp", first, clauses)
            items = [first]
            while self.at("OP", ","):
                self.advance()
                if self.at("OP", "}"):
                    break
                items.append(self.star_or_expr())
            self.expect("OP", "}")
            return ("set", items)
        raise SyntaxError(f"Hamstua: несподіваний токен {value!r} у рядку {line}" if value is not None else f"Hamstua: несподіваний кінець рядка {line}")

    def dict_rest(self, pairs, _starts_with_unpack):
        if _starts_with_unpack:
            self.expect("OP", "**")
            pairs.append((("dstar", self.expr()), None))
            if self.at("OP", ","):
                self.advance()
        while not self.at("OP", "}"):
            if self.at("OP", "**"):
                self.advance()
                pairs.append((("dstar", self.expr()), None))
            else:
                key = self.expr()
                self.expect("OP", ":")
                pairs.append((key, self.expr()))
            if self.at("OP", ","):
                self.advance()
            else:
                break
        self.expect("OP", "}")
        return ("dict", pairs)
