"""Проверка словаря: какие тексты в коде есть, а русского перевода нет (и какие записи словаря ничего не используют).
Запуск: python\\python.exe tools\\i18n_check.py   (из папки программы)
Ключ перевода — английский текст; русский — в lang/ru.json. Тексты в коде: T('…')/P('…')/N('…')/PL(n,'…','…') в Python,
__('…')/plural(n,'…','…') в web/app.js, статический текст web/index.html (узлы и атрибуты title/placeholder/aria-label/alt).
"""
import ast
import json
import re
import sys
from html.parser import HTMLParser
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.stdout.reconfigure(encoding='utf-8')


def py_keys():
    keys = {}
    for f in ('airsweep.py', 'diagnose.py', 'mtr.py', 'net.py', 'wlan.py'):
        for c in ast.walk(ast.parse((BASE / f).read_text(encoding='utf-8'))):
            if isinstance(c, ast.Call) and isinstance(c.func, ast.Name) and c.func.id in ('T', 'P', 'N', 'PL') and c.args:
                a = c.args
                if c.func.id == 'PL' and len(a) >= 3 and all(isinstance(x, ast.Constant) for x in a[1:3]):
                    keys.setdefault(a[1].value + '|' + a[2].value, f'{f}:{c.lineno}')
                elif isinstance(a[0], ast.Constant) and isinstance(a[0].value, str):
                    keys.setdefault(a[0].value, f'{f}:{c.lineno}')
    return keys


def unesc(raw):
    return re.sub(r'\\(.)', lambda m: {'n': '\n', 't': '\t'}.get(m.group(1), m.group(1)), raw)


def js_keys():
    keys = {}
    src = (BASE / 'web' / 'app.js').read_text(encoding='utf-8')
    for m in re.finditer(r"\b__\('((?:[^'\\]|\\.)*)'", src):
        keys.setdefault(unesc(m.group(1)), 'app.js:%d' % (src.count('\n', 0, m.start()) + 1))
    for m in re.finditer(r"\bplural\([^,]+,\s*'((?:[^'\\]|\\.)*)',\s*'((?:[^'\\]|\\.)*)'", src):
        keys.setdefault(unesc(m.group(1)) + '|' + unesc(m.group(2)), 'app.js')
    return keys


class Html(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.keys, self.skip = {}, 0

    def add(self, t):
        t = re.sub(r'\s+', ' ', t.strip())
        if re.search(r'[A-Za-z]{2}', t):
            self.keys.setdefault(t, 'index.html')

    def handle_starttag(self, tag, attrs):
        if tag in ('script', 'style'):
            self.skip += 1
        for k, v in attrs:
            if k in ('placeholder', 'title', 'aria-label', 'alt') and v:
                self.add(v)

    def handle_endtag(self, tag):
        if tag in ('script', 'style'):
            self.skip -= 1

    def handle_data(self, data):
        if not self.skip:
            self.add(data)


def main():
    ru = json.loads((BASE / 'lang' / 'ru.json').read_text(encoding='utf-8'))
    h = Html()
    h.feed((BASE / 'web' / 'index.html').read_text(encoding='utf-8'))
    allk = {}
    for d in (py_keys(), js_keys(), h.keys):
        for k, v in d.items():
            allk.setdefault(k, v)
    missing = [(v, k) for k, v in allk.items() if k not in ru]
    unused = [k for k in ru if k not in allk]
    print(f'Ключей в коде: {len(allk)}, в словаре: {len(ru)}')
    print(f'\nНет перевода ({len(missing)}) — для идентичных названий и кода это нормально:')
    for v, k in sorted(missing):
        print(f'  {v}: {k[:110]!r}')
    print(f'\nЛишние записи словаря ({len(unused)}):')
    for k in unused:
        print(f'  {k[:110]!r}')


main()
