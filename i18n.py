"""Двуязычность сервера (ru/en). Ключ перевода — английский текст (он же текст по умолчанию), русский — в lang/ru.json.

T(шаблон, **параметры)  — перевести и подставить параметры сразу (уведомления, отчёты, ответы на действия).
P(шаблон, **параметры)  — «упаковать» сообщение: строка-метка, которая переводится при выдаче (/api/*, отчёт).
                          Нужно для всего, что хранится или лежит в кэше: события в журналах, находки проверки.
N(текст)                — только пометить текст для словаря (значения в константах модуля), перевод — T(значение) там, где показываем.
PL(n, один, много)      — форма слова по числу (русский: «хоп|хопа|хопов» в словаре под ключом «hop|hops»).
render(s) / deep(obj)   — развернуть упакованные сообщения в строку / во всей структуре перед отправкой клиенту.
"""
import json
import os

LANGS = ('ru', 'en')
LANG = 'en'
_MARK = '\x1e'
_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'lang', 'ru.json')
RU = {}


def load():
    global RU
    try:
        with open(_PATH, encoding='utf-8') as f:
            RU = json.load(f)
    except (OSError, ValueError):
        RU = {}


def detect():
    """Язык интерфейса Windows: русский — ru, иначе en."""
    try:
        import ctypes
        return 'ru' if ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3FF == 0x19 else 'en'
    except Exception:  # noqa: BLE001
        return 'en'


def set_lang(lang):
    global LANG
    LANG = lang if lang in LANGS else 'en'
    return LANG


def _tr(tpl):
    return RU.get(tpl, tpl) if LANG == 'ru' else tpl


def T(tpl, **kw):
    s = _tr(tpl)
    if kw:
        s = s.format(**{k: render(v) if isinstance(v, str) else v for k, v in kw.items()})
    return s


def P(tpl, **kw):
    return _MARK + json.dumps([tpl, kw], ensure_ascii=False, default=str)


def N(text):
    return text


def PL(n, one, many):
    """Слово в нужной форме. По-русски три формы (1 хоп, 2 хопа, 5 хопов) лежат в словаре одной строкой «а|б|в»."""
    forms = RU.get(one + '|' + many, '').split('|') if LANG == 'ru' else []
    if len(forms) == 3:
        n = abs(int(n))
        if n % 10 == 1 and n % 100 != 11:
            return forms[0]
        if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
            return forms[1]
        return forms[2]
    return one if n == 1 else many


def render(s):
    if isinstance(s, str) and s.startswith(_MARK):
        try:
            tpl, kw = json.loads(s[1:])
        except ValueError:
            return s
        return T(tpl, **kw)
    return s


def deep(o):
    """Развернуть упакованные сообщения во вложенной структуре (dict/list/tuple)."""
    if isinstance(o, str):
        return render(o)
    if isinstance(o, dict):
        return {k: deep(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [deep(v) for v in o]
    return o


load()
