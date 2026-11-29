"""Configurable device-tag formats.

Template syntax (one string per format):
    #        one digit
    A        any letter
    [ABC]    one letter from the set
    -  /  .  separators (rendered as written, ignored when matching OCR)
    other    literal character (e.g. H, M)

Example (Nordstrom E-134): ["[BLPSVW]H#-#-#-##", "[BLPSVW]M-#-#-##"]
"""
import re

TO_DIGIT = {'O': '0', 'Q': '0', 'D': '0', 'U': '0', 'I': '1', 'L': '1', 'J': '1', 'T': '1',
            'S': '5', 'B': '8', 'Z': '2', 'G': '6', 'A': '4'}
TO_ALPHA = {'0': 'O', '1': 'I', '5': 'S', '8': 'B', '6': 'G', '2': 'Z', '4': 'A'}
# letters OCR commonly confuses with each other on bold, blurry drawing text
LETTER_CONF = {'H': 'NKR', 'M': 'WN', 'S': 'O58B', 'L': 'I1', 'V': 'UYW', 'P': 'FR', 'B': '8S', 'W': 'VM'}
SEPS = '-/.'


def _tokens(tpl):
    toks, i = [], 0
    while i < len(tpl):
        c = tpl[i]
        if c == '[':
            j = tpl.index(']', i); toks.append(('set', tpl[i + 1:j])); i = j + 1
        elif c == '#':
            toks.append(('digit', None)); i += 1
        elif c == 'A':
            toks.append(('alpha', None)); i += 1
        elif c in SEPS:
            toks.append(('sep', c)); i += 1
        else:
            toks.append(('lit', c)); i += 1
    return toks


class TagFormats:
    def __init__(self, templates):
        self.templates = [_tokens(t) for t in templates]
        parts = []
        for toks in self.templates:
            rx = ''
            for k, v in toks:
                rx += {'set': f'[{v}]', 'digit': r'\d', 'alpha': '[A-Z]', 'sep': re.escape(v or ''),
                       'lit': re.escape(v or '')}[k]
            parts.append(rx)
        self.regex = re.compile('^(?:' + '|'.join(parts) + ')$')

    def valid(self, t):
        return bool(t) and bool(self.regex.match(t))

    def _fit(self, s, toks):
        core = [t for t in toks if t[0] != 'sep']
        if len(core) != len(s):
            return None
        out, k = [], 0
        for kind, v in toks:
            if kind == 'sep':
                out.append(v); continue
            c = s[k]; k += 1
            if kind == 'digit':
                c = c if c.isdigit() else TO_DIGIT.get(c)
            elif kind == 'alpha':
                c = c if c.isalpha() else TO_ALPHA.get(c)
            elif kind == 'set':
                if c not in v:
                    c = next((m for m in v if c in LETTER_CONF.get(m, '')), None)
            elif kind == 'lit':
                if c != v and c not in LETTER_CONF.get(v, ''):
                    c = None
                else:
                    c = v
            if c is None:
                return None
            out.append(c)
        return ''.join(out)

    def parse(self, raw):
        """OCR string -> formatted tag, or None. Tolerates one stray character at either end."""
        s0 = re.sub(r'[^A-Z0-9]', '', (raw or '').upper())
        for a, b in ((0, 0), (1, 0), (0, 1), (1, 1)):
            s = s0[a:len(s0) - b]
            for toks in self.templates:
                r = self._fit(s, toks)
                if r:
                    return r
        return None


def split(t):
    """(type letter, middle segment, last number) for context checks, or None."""
    if not t or '-' not in t:
        return None
    head, last = t.rsplit('-', 1)
    if not last.isdigit() or len(head) < 2:
        return None
    return t[0], head[1:], int(last)
