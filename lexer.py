import re

TOKEN_SPEC = [
    ("COMMENT",  r"//[^\n]*"),
    ("BYTES",    r'b"[^"]*"'),
    ("RAW",      r'r"[^"]*"'),
    ("NUMBER",   r"0[xX][0-9a-fA-F_]+|0[oO][0-7_]+|0[bB][01_]+|\d[\d_]*(?:\.[\d_]+)?(?:[eE][+-]?\d+)?"),
    ("FSTRING",  r'f"(?:\\.|[^"\\])*"'),
    ("STRING",   r'"(?:\\.|[^"\\])*"'),
    ("ID",       r"[A-Za-z_][A-Za-z_0-9]*"),
    ("OP",       r"\.\.\.|\*\*=|<<=|>>=|:=|->|\*\*|==|!=|<=|>=|<<|>>|\+=|-=|\*=|/=|%=|&=|\|=|\^=|@=|[+\-*/%=<>()\[\]{}:,.&|^~@;]"),
    ("SKIP",     r"[ \t]+"),
    ("MISMATCH", r"."),
]

KEYWORDS = {
    "if", "elif", "else", "while", "for", "in", "break", "continue",
    "pass", "fn", "return", "lambda", "and", "or", "not", "True", "False",
    "None", "try", "except", "finally", "class", "import", "from", "as",
    "raise", "is", "div", "global", "nonlocal", "del", "assert", "with",
    "yield", "async", "await",
}
PATTERN = "|".join(f"(?P<{name}>{rx})" for name, rx in TOKEN_SPEC)
ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "0": "\0", '"': '"', "'": "'", "\\": "\\"}
OPEN_BRACKETS = "([{"
CLOSE_BRACKETS = ")]}"


def unescape(text):
    return re.sub(r"\\(.)", lambda m: ESCAPES.get(m.group(1), "\\" + m.group(1)), text)


def convert_number(value):
    clean = value.replace("_", "")
    low = clean.lower()
    if low.startswith("0x"):
        return int(clean[2:], 16)
    if low.startswith("0o"):
        return int(clean[2:], 8)
    if low.startswith("0b"):
        return int(clean[2:], 2)
    if "." in clean or "e" in low:
        return float(clean)
    return int(clean)


def tokenize(code):
    code = code.replace("\r\n", "\n")
    blocks = []

    def stash(m):
        blocks.append(m.group(1))
        return f'"@@ML{len(blocks) - 1}@@"'

    code = re.sub(r'"""(.*?)"""', stash, code, flags=re.S)
    code = re.sub(r"\\\n", " ", code)

    tokens = []
    indents = [0]
    depth = 0
    line_no = 0
    for line_no, raw in enumerate(code.split("\n"), start=1):
        if depth == 0:
            body = raw.lstrip(" \t")
            if not body.strip() or body.startswith("//"):
                continue
            indent = len(raw) - len(body)
            if indent > indents[-1]:
                indents.append(indent)
                tokens.append(("INDENT", None, line_no))
            while indent < indents[-1]:
                indents.pop()
                tokens.append(("DEDENT", None, line_no))
            if indent != indents[-1]:
                raise SyntaxError(f"Hamstua: некоректний відступ у рядку {line_no}")
        else:
            body = raw.strip()
            if not body or body.startswith("//"):
                continue
        for m in re.finditer(PATTERN, body):
            kind, value = m.lastgroup, m.group()
            if kind in ("SKIP", "COMMENT"):
                continue
            if kind == "MISMATCH":
                raise SyntaxError(f"Hamstua: невідомий символ {value!r} у рядку {line_no}")
            if kind == "ID" and value in KEYWORDS:
                tokens.append(("KW", value, line_no))
            elif kind == "NUMBER":
                tokens.append(("NUMBER", convert_number(value), line_no))
            elif kind == "STRING":
                ml = re.fullmatch(r"@@ML(\d+)@@", value[1:-1])
                if ml:
                    tokens.append(("STRING", blocks[int(ml.group(1))], line_no))
                else:
                    tokens.append(("STRING", unescape(value[1:-1]), line_no))
            elif kind == "RAW":
                tokens.append(("STRING", value[2:-1], line_no))
            elif kind == "BYTES":
                tokens.append(("STRING", value[2:-1].encode("utf-8"), line_no))
            elif kind == "FSTRING":
                tokens.append(("FSTRING", unescape(value[2:-1]), line_no))
            else:
                if kind == "OP":
                    if value in OPEN_BRACKETS:
                        depth += 1
                    elif value in CLOSE_BRACKETS:
                        depth = max(0, depth - 1)
                tokens.append((kind, value, line_no))
        if depth == 0:
            tokens.append(("NEWLINE", None, line_no))
    if depth != 0:
        raise SyntaxError("Hamstua: незакрита дужка в кінці файлу")
    while len(indents) > 1:
        indents.pop()
        tokens.append(("DEDENT", None, line_no))
    tokens.append(("EOF", None, line_no))
    return tokens
