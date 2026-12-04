# Hamstua Script

Експериментальна мова програмування з розширенням `.hamstua`, синтаксис схожий на Python.

Ключові відмінності від Python:
- функції оголошуються через `fn`, а не `def`
- коментарі починаються з `//`, а не з `#`
- цілочисельне ділення пишеться як `a div b`
- `print` — звичайна функція: `print(x)`

Приклад:

    fn add(a, b=2):
        return a + b

    result = add(5, 3)
    print(f"Результат: {result}")

Файли для прикладу: `test.hamstua`, `demo.hamstua`, `full.hamstua`, `all.hamstua`, `syntax_all.hamstua`, `syntax_more.hamstua`.

Запуск:

    python main.py syntax_all.hamstua

Обмеження (свідомі): імпорт дозволено лише для модулів `math`, `random`, `time`, `string`; файлові операції, `exec` і `eval` не додані з міркувань безпеки; `except*` працює як звичайний `except`, без груп винятків; `async`/`await` виконуються без циклу подій.

## 👥 Автори проєкту
* **Артем ITHamsterUA** — Автор і головний розробник
* **Claude (Anthropic)** — Головний AI-архітектор та помічник у міграції на Rust