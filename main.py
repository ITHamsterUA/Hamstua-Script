import sys
from pathlib import Path
from lexer import tokenize
from hamstua_parser import Parser
from interpreter import Interpreter

def main():
    if len(sys.argv) != 2:
        print("Використання: python main.py програма.hamstua")
        sys.exit(1)
    path = Path(sys.argv[1])
    if path.suffix != ".hamstua":
        print("Помилка: файл має мати розширення .hamstua")
        sys.exit(1)
    code = path.read_text(encoding="utf-8")
    tokens = tokenize(code)
    ast = Parser(tokens).parse()
    Interpreter().run(ast)

if __name__ == "__main__":
    main()
