#!/usr/bin/env python3
"""Check that every interface text has its Galician and Spanish translation, and that no translation is left
over. The texts are the English ones in the code: t() and tn() in the pages, data-t elements, tr() in
server.py, and the labels, options and descriptions in systems.json. The vault (vault/) has its own
dictionaries, checked the same way.

Usage: python3 tools/check_translations.py      (exit status 1 if something is missing)
"""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / 'web'
LANGUAGES = ('es', 'gl')
STRING = r"""('(?:[^'\\]|\\.)*'|"(?:[^"\\]|\\.)*")"""


def unquote(literal):
    return json.loads('"%s"' % literal[1:-1].replace('"', '\\"').replace("\\'", "'"))


def used_texts():
    found = set()
    for page in ('app.js', 'upload.html', 'gamepad.html'):
        code = (WEB / page).read_text(encoding='utf-8')
        for m in re.finditer(r'\bt\(\s*' + STRING, code):
            found.add(unquote(m.group(1)))
        for m in re.finditer(r'\btn\([^,]+,\s*' + STRING + r'\s*,\s*' + STRING, code):
            found.update(unquote(m.group(i)) for i in (1, 2))
        for m in re.finditer(r'<(\w+)[^>]*\bdata-t\b[^>]*>(.*?)</\1>', code):
            found.add(m.group(2).strip())
    app = (WEB / 'app.js').read_text(encoding='utf-8')
    # Texts translated through a variable: settings sections and the controls' descriptions
    sections = re.search(r'const SECTIONS = \[(.*?)\];', app, re.S).group(1)
    found.update(unquote(m.group(2)) for m in re.finditer(r"\[" + STRING + r",\s*" + STRING + r"\]", sections))
    controls = re.search(r'const CONTROLS = \{(.*?)\};', app, re.S).group(1)
    found.update(unquote(m.group(1)) for m in re.finditer(STRING + r"\],?\n", controls))
    server = (ROOT / 'server.py').read_text(encoding='utf-8')
    found.update(unquote(m.group(1)) for m in re.finditer(r'\btr\(\s*' + STRING, server))
    # Regions and compatibility are sent in English and translated by the pages
    for name in ('REGIONS', 'COMPAT', 'DAT_REGIONS'):
        block = re.search(r'^%s = \{(.*?)\}' % name, server, re.S | re.M).group(1)
        found.update(unquote(m.group(1)) for m in re.finditer(r':\s*' + STRING, block))

    def walk(node):
        if isinstance(node, dict):
            for key, value in node.items():
                if key in ('label', 'about') and isinstance(value, str):
                    found.add(value)
                elif key == 'options':
                    found.update(label for _, label in value)
                else:
                    walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)
    walk(json.loads((ROOT / 'systems.json').read_text(encoding='utf-8')))
    return found


def vault_texts():
    found = set()
    code = (ROOT / 'vault' / 'web' / 'vault.js').read_text(encoding='utf-8')
    for m in re.finditer(r'\bt\(\s*' + STRING, code):
        found.add(unquote(m.group(1)))
    # t(n === 1 ? 'one' : 'many'): both
    for m in re.finditer(r'\bt\([^()\'"]*\?\s*' + STRING + r'\s*:\s*' + STRING, code):
        found.update(unquote(m.group(i)) for i in (1, 2))
    server = (ROOT / 'vault' / 'vault.py').read_text(encoding='utf-8')
    found.update(unquote(m.group(1)) for m in re.finditer(r'\btr\(\s*' + STRING, server))
    return found


def needs_translation(text):
    # Button names, numbers and proper names read the same in every language
    return bool(re.search(r'[A-Za-z]{2}', text)) and text not in {
        'Start', 'Select', 'OpenGL', 'Vulkan', 'Internet', 'Wi-Fi', 'Bluetooth', 'Normal', 'Australia',
        'Español', 'English', 'Français', 'Deutsch', 'Italiano', 'Nederlands'}


def check(name, folder, texts):
    used = {text for text in texts if needs_translation(text)}
    ok = True
    for lang in LANGUAGES:
        strings = json.loads((folder / ('%s.json' % lang)).read_text(encoding='utf-8'))
        missing = sorted(used - set(strings))
        unused = sorted(set(strings) - used)
        bad = [k for k, v in strings.items() if set(re.findall(r'\{\w+\}|%[sd]', k)) != set(re.findall(r'\{\w+\}|%[sd]', v))]
        for title, items in (('missing', missing), ('not used any more', unused), ('placeholders differ', bad)):
            if items:
                ok = False
                print('%s, %s.json, %s:' % (name, lang, title))
                for text in items:
                    print('  ' + text)
    print('%s: %d texts, %s' % (name, len(used), 'all translated' if ok else 'see above'))
    return ok


def main():
    ok = check('console', WEB / 'i18n', used_texts())
    ok = check('vault', ROOT / 'vault' / 'web' / 'i18n', vault_texts()) and ok
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
