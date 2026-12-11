#!/usr/bin/env python3
"""Nowy numer „POZa Linią”: pliki od redakcji → src/content. Opis: scripts/NOWY-NUMER.md.

    python scripts/numer.py plan   "<folder wydania>" --numer 6 --nazwa "Tytuł" --data 2027-03-20
    python scripts/numer.py import "<folder wydania>" [--na-sucho] [--nadpisz slug,slug]
    python scripts/numer.py status "<folder wydania>" [--bez-budowania]

Tylko biblioteka standardowa. Duże obrazy zmniejsza sharp z node_modules.
"""
import argparse
import html
import json
import re
import shutil
import subprocess
import sys
import unicodedata
import zipfile
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import unquote

W = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
NB = '\xa0'
BLANK = ' \t' + NB
ORDER_FILE = 'Kolejność osób autorskich.docx'
PLAN_FILE = 'plan.json'
MAX_WIDTH = 1920
JPEG_FROM = 600_000

PH_FOREWORD = 'Przedmowa w przygotowaniu.'
PH_CRITIC = 'Tekst krytyczny w przygotowaniu.'
PH_PREMIERE = 'Godzina, miejsce i program wydarzenia wkrótce.'
ACCESS = (
    '### Dostępność\n\n'
    'Informacje o dostępności miejsca (m.in. wejście, toaleta, miejsca siedzące) podamy razem z godziną i adresem.\n\n'
    'Jeśli potrzebujesz wsparcia, żeby wziąć udział w premierze, napisz do nas: '
    '[redakcja@pozalinią.pl](mailto:redakcja@xn--pozalini-p8a.pl).'
)
MONTHS = ('stycznia lutego marca kwietnia maja czerwca lipca sierpnia września października listopada grudnia').split()


# ------------------------------------------------------------------ docx
def _on(rpr, name):
    el = rpr.find(W + name) if rpr is not None else None
    return el is not None and el.get(W + 'val') not in ('0', 'false', 'none')


def read_docx(path):
    """Akapity: wyrównanie, wcięcia, odstępy i biegi (tekst, format). Znak \\f = podział strony."""
    with zipfile.ZipFile(path) as z:
        root = ET.fromstring(z.read('word/document.xml'))
    out = []
    for i, p in enumerate(root.find(W + 'body').iter(W + 'p')):
        ppr = p.find(W + 'pPr')
        find = lambda name: ppr.find(W + name) if ppr is not None else None
        jc, ind, spacing = find('jc'), find('ind'), find('spacing')
        runs, extras = [], set()
        if p.find(f'.//{W}hyperlink') is not None:
            extras.add('odnośnik')
        for r in p.iter(W + 'r'):
            rpr = r.find(W + 'rPr')
            fmt = ('b' if _on(rpr, 'b') else '') + ('i' if _on(rpr, 'i') else '')
            text = ''
            for e in r:
                if e.tag == W + 't':
                    text += e.text or ''
                elif e.tag == W + 'tab':
                    text += '\t'
                elif e.tag == W + 'br':
                    text += '\f' if e.get(W + 'type') == 'page' else '\n'
                elif e.tag == W + 'noBreakHyphen':
                    text += '‑'
                elif e.tag in (W + 'footnoteReference', W + 'endnoteReference'):
                    extras.add('przypis')
                elif e.tag in (W + 'drawing', W + 'pict'):
                    extras.add('obraz')
            if not text:
                continue
            if runs and runs[-1][1] == fmt:
                runs[-1][0] += text
            else:
                runs.append([text, fmt])
        num = lambda el, name: int(float(el.get(W + name, 0))) if el is not None else 0
        contextual = find('contextualSpacing') is not None
        out.append({
            'i': i,
            'align': jc.get(W + 'val') if jc is not None else '',
            'left': num(ind, 'left') or num(ind, 'start'),
            'first': num(ind, 'firstLine'),
            'before': 0 if contextual else num(spacing, 'before'),
            'after': 0 if contextual else num(spacing, 'after'),
            'runs': runs,
            'text': ''.join(t for t, _ in runs),
            'extras': extras,
        })
    return out


# ------------------------------------------------------------------ tekst
def visible_text(p):
    return p['text'].replace('\f', '').strip()


def first_line(p):
    return visible_text(p).split('\n')[0].strip()


def is_bold(p):
    runs = [f for t, f in p['runs'] if t.strip()]
    return bool(runs) and all('b' in f for f in runs)


def norm(s):
    s = unicodedata.normalize('NFC', s).replace(NB, ' ').replace('…', '...')
    s = re.sub('[„”“"]', '"', re.sub('[–—‑]', '-', s))
    return re.sub(r'\s+', ' ', s).strip().casefold()


def slugify(name, limit=60):
    s = unicodedata.normalize('NFD', name.lower().replace('ł', 'l'))
    s = re.sub(r'[^a-z0-9]+', '-', ''.join(c for c in s if not unicodedata.combining(c))).strip('-')
    if len(s) > limit:
        s = s[:limit + 1].rsplit('-', 1)[0]
    return s or 'tekst'


def squash(text):
    return re.sub(r'\s+', '', text.replace('\f', ''))


def visible_html(markup):
    text = re.sub(r'(?<!\\)</?[a-zA-Z][^>]*>', '', markup)
    text = re.sub(r'(?<!\\)\[((?:\\\]|[^\]])+)\]\([^)]+\)', r'\1', text)
    text = re.sub(r'(?m)^#{1,6}\s+', '', text)
    text = re.sub(r'(?m)^>\s?', '', text)
    text = re.sub(r'\\\n', '\n', text)
    text = re.sub(r'(?<!\\)\*\*((?:\\\*|[^*\n])+?)(?<!\\)\*\*', r'\1', text)
    text = re.sub(r'(?<!\\)\*((?:\\\*|[^*\n])+?)(?<!\\)\*', r'\1', text)
    text = re.sub(r'\\([\\*_[\]#`<>.\-+])', r'\1', text)
    return squash(html.unescape(text))


def plain(markup):
    return re.sub(r'\s+', ' ', html.unescape(re.sub(r'<[^>]+>', ' ', markup or '')).replace(NB, ' ')).strip()


def esc(s):
    return html.escape(s, quote=False)


# ------------------------------------------------------------------ konwersja treści
def inline(runs, bold=True):
    out = ''
    for text, fmt in runs:
        text = text.replace('\f', '')
        core = text.strip(BLANK)
        if not core:
            out += text
            continue
        start = text.index(core[0])
        piece = esc(core)
        if 'i' in fmt:
            piece = f'<em>{piece}</em>'
        if 'b' in fmt and bold:
            piece = f'<strong>{piece}</strong>'
        out += text[:start] + piece + text[start + len(core):]
    return out.replace('</em><em>', '')


def split_lines(runs):
    lines = [[]]
    for text, fmt in runs:
        for k, part in enumerate(text.replace('\f', '').split('\n')):
            if k:
                lines.append([])
            if part:
                lines[-1].append((part, fmt))
    return lines


def p_tag(text, cls=''):
    # motto (<small>) to nie wers: na telefonie ma się zawijać mimo szablonu wiersza,
    # a prawe 15% szerokości wiersza jest tam wygaszone maską
    style = ' style="white-space: normal; padding-right: 15%"' if text.startswith('<small>') else ''
    return f'<p class="{cls}"{style}>{text}</p>' if cls else f'<p{style}>{text}</p>'


def within(index, span):
    return bool(span) and span[0] <= index <= span[1]


def poem_line(text):
    text = text.rstrip(BLANK)
    body = text.lstrip(BLANK)
    lead = text[:len(text) - len(body)]
    indent = NB * (8 * lead.count('\t') + len(lead.replace('\t', '')))
    body = body.replace('\t', NB * 6)
    return indent + re.sub(r' {2,}', lambda m: NB * len(m.group()), body)


def md_esc(s):
    return re.sub(r'([\\*_[\]`<>])', r'\\\1', s)


def md_line_start(s):
    # Zapobiega zamianie dialogów („- …”), numeracji („1. …”) czy „# ” w listy/nagłówki Markdown
    s = re.sub(r'^([-+#])(\s)', r'\\\1\2', s)
    s = re.sub(r'^(\d+)\.(\s)', r'\1\\.\2', s)
    return s


def md_inline(runs, bold=True):
    out = ''
    for text, fmt in runs:
        text = text.replace('\f', '')
        core = text.strip(BLANK)
        if not core:
            out += text
            continue
        start = text.index(core[0])
        piece = md_esc(core)
        if 'i' in fmt:
            piece = f'*{piece}*'
        if 'b' in fmt and bold:
            piece = f'**{piece}**'
        out += text[:start] + piece + text[start + len(core):]
    return out


def poem(paras, opts):
    lines, prev = [], None
    for p in paras:
        # odstęp przed/po akapicie w Wordzie wygląda jak pusty wers
        spaced = prev is not None and (opts.get('odstepy') or max(prev['after'], p['before']) >= 240)
        if spaced and visible_text(p) and lines and lines[-1] is not None:
            lines.append(None)
        columns = opts.get('kolumny')  # długie ciągi spacji użyte w pliku jako łamanie wersu
        cls = ''
        if not columns:
            if p['align'] in ('right', 'center'):
                cls = 'align-' + p['align']
            elif p['left'] >= 700 or p['first'] >= 700:
                cls = 'tekst-wciecie'
        small = within(p['i'], opts.get('drobne'))
        if columns and p['text'].startswith(' ' * 30) and lines and lines[-1] is not None:
            lines.append(None)
        for seg in split_lines(p['runs']) if p['runs'] else [[]]:
            if (cls and cls != 'tekst-wciecie') or small:
                parts = re.split(r'[ \t\xa0]{5,}', inline(seg).strip(BLANK)) if columns else [poem_line(inline(seg))]
                for part in parts:
                    if not part.strip():
                        lines.append(None)
                    else:
                        lines.append(('html', f'<small>{part}</small>' if small else part, cls))
            else:
                parts = re.split(r'[ \t\xa0]{5,}', md_inline(seg).strip(BLANK)) if columns else [poem_line(md_inline(seg))]
                kind_line = 'quote' if cls == 'tekst-wciecie' else 'md'
                for part in parts:
                    if not part.strip():
                        lines.append(None)
                    else:
                        lines.append((kind_line, md_line_start(part), ''))
        prev = p
    while lines and lines[0] is None:
        lines.pop(0)
    while lines and lines[-1] is None:
        lines.pop()
    blocks, stanza, qbuf = [], [], []

    def flush():
        if stanza:
            blocks.append('\\\n'.join(stanza))
            stanza.clear()
        if qbuf:
            blocks.append('\n'.join(f'> {l}\\' if i + 1 < len(qbuf) else f'> {l}' for i, l in enumerate(qbuf)))
            qbuf.clear()

    for line in lines:
        if line is None:
            flush()
        elif line[0] == 'html':
            flush()
            blocks.append(p_tag(line[1], line[2]))
        elif line[0] == 'quote':
            if stanza:
                flush()
            qbuf.append(line[1])
        else:
            if qbuf:
                flush()
            stanza.append(line[1])
    flush()
    return '\n\n'.join(blocks)


def prose(paras, opts):
    full = [p for p in paras if visible_text(p)]
    indented = lambda p: p['left'] >= 700 or p['first'] >= 700 or p['text'].replace('\f', '').startswith('\t')
    # gdy wcięta jest większość akapitów, to zwykłe wcięcie akapitowe, a nie cytaty
    quotes = sum(map(indented, full)) <= 0.6 * len(full)
    headings = opts.get('naglowki')
    if headings is None:
        headings = [p['i'] for p in full if is_bold(p) and len(visible_text(p)) < 120]
        if len(headings) == len(full):
            headings = []
    blocks = []
    for p in paras:
        if not visible_text(p):
            if opts.get('puste_linie') and blocks and blocks[-1][0] != 'gap':
                blocks.append(('gap', []))
            continue
        if p['i'] in headings:
            blocks.append(('h4', [md_inline(p['runs'], bold=False).strip()]))
            continue
        if p['align'] in ('right', 'center'):
            kind = 'align-' + p['align']
        elif quotes and indented(p):
            kind = 'quote'
        elif within(p['i'], opts.get('litania')):
            kind = 'verse'
        else:
            kind = 'p'
        if kind in ('p', 'verse', 'quote'):
            line = '\\\n'.join(md_line_start(md_inline(seg).strip(' \t').replace('\t', ' ')) for seg in split_lines(p['runs']))
        else:
            line = '<br>'.join(inline(seg).strip(' \t').replace('\t', ' ') for seg in split_lines(p['runs']))
        if kind in ('quote', 'verse') and blocks and blocks[-1][0] == kind:
            blocks[-1][1].append(line)
        else:
            blocks.append((kind, [line]))
    while blocks and blocks[-1][0] == 'gap':
        blocks.pop()
    out = []
    for kind, lines in blocks:
        if kind == 'gap':
            out.append(p_tag(NB))
        elif kind == 'h4':
            out.append(f'#### {" ".join(lines)}')
        elif kind in ('p', 'verse'):
            out.append('\\\n'.join(lines))
        elif kind == 'quote':
            joined = '\\\n'.join(lines).split('\n')
            out.append('\n'.join(f'> {l}' for l in joined))
        else:
            out.append(p_tag('<br>'.join(lines), kind))
    return '\n\n'.join(out)


def guess_template(paras):
    """(szablon, opcje): długie linie to proza, chyba że łamią się na długich ciągach spacji."""
    lines = [l for p in paras for l in visible_text(p).split(chr(10)) if l.strip()]
    average = lambda items: sum(map(len, items)) / max(len(items), 1)
    if average(lines) <= 90:
        return 'poem', {}
    parts = [x for l in lines for x in re.split(f'[ {NB}\t]{{5,}}', l) if x.strip()]
    if len(parts) > len(lines) and average(parts) <= 90:
        return 'poem', {'kolumny': True}
    return 'review', {}


def drop_first_line(p):
    """Tytuł i treść w jednym akapicie: akapit bez pierwszego wersu."""
    runs, seen = [], False
    for text, fmt in p['runs']:
        if not seen:
            if '\n' not in text:
                continue
            text, seen = text.split('\n', 1)[1], True
        runs.append([text, fmt])
    return {**p, 'runs': runs, 'text': ''.join(t for t, _ in runs)}


# ------------------------------------------------------------------ repozytorium
class Repo:
    def __init__(self, root, dry=False):
        self.root, self.dry = Path(root), dry
        self.posts = self.root / 'src/content/posts'
        self.tags = self.root / 'src/content/tags'
        self.authors = self.root / 'src/content/authors'
        if not self.posts.is_dir():
            raise SystemExit(f'To nie jest katalog strony: {root}')
        self.log = {'utworzone': [], 'zmienione': []}

    def post(self, slug):
        return self.posts / f'{slug}.md'

    @staticmethod
    def read(path):
        raw = path.read_bytes().decode('utf-8')
        return raw.replace('\r\n', '\n'), '\r\n' if '\r\n' in raw else '\n'

    def write(self, path, text, eol='\n'):
        data = text.replace('\n', eol).encode('utf-8')
        if path.exists() and path.read_bytes() == data:
            return
        key = 'zmienione' if path.exists() else 'utworzone'
        name = path.relative_to(self.root).as_posix()
        if name not in self.log[key] + self.log['utworzone']:
            self.log[key].append(name)
        if not self.dry:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)

    def write_json(self, path, data, eol='\n'):
        self.write(path, json.dumps(data, ensure_ascii=False, indent=2) + '\n', eol)

    @staticmethod
    def field(text, key):
        match = re.search(rf'^{key}: *(.*)$', text.split('\n---', 1)[0], re.M)
        if not match:
            return None
        value = match.group(1).strip()
        if value.startswith('"'):
            return json.loads(value)
        return value.strip("'")

    def owned_by(self, slug, issue_tag):
        path = self.post(slug)
        return path.exists() and issue_tag in path.read_text(encoding='utf-8')

    def author_names(self):
        return {norm(json.loads(p.read_text(encoding='utf-8'))['name']): p.stem for p in self.authors.glob('*.json')}

    def issue_posts(self, issue_tag):
        for path in self.posts.glob('*.md'):
            text, _ = self.read(path)
            if issue_tag in text.split('\n---', 1)[0]:
                yield path.stem, text


# ------------------------------------------------------------------ źródła
class Sources:
    def __init__(self, folder):
        self.folder = Path(folder)
        found = sorted(self.folder.rglob(ORDER_FILE), key=lambda p: len(p.parts))
        if not found:
            raise SystemExit(f'Brak pliku „{ORDER_FILE}” w {folder}')
        self.base = found[0].parent
        self.order_file = found[0]
        files = [p for p in self.base.glob('*.docx') if re.match(r'\d+\.\s', p.name)]
        self.sections = sorted(files, key=lambda p: int(p.name.split('.')[0]))
        if not self.sections:
            raise SystemExit(f'Brak plików działów („1. Nazwa.docx”) w {self.base}')
        self.docs = {p.name: read_docx(p) for p in self.sections}

    def find(self, pattern, suffixes=('.docx',)):
        return sorted(p for p in self.folder.rglob('*')
                      if p.suffix.lower() in suffixes and not p.name.startswith('~')
                      and re.search(pattern, p.relative_to(self.folder).as_posix(), re.I))


def issue_names(plan):
    n, date = plan['numer'], datetime.strptime(plan['data'], '%Y-%m-%d')
    tag = f'wydanie-{n}-{slugify(plan["nazwa"])}'
    return {
        'tag': tag,
        'issue': f'{tag}-{date:%d%m%Y}',
        'premiere': f'premiera-wydanie-{n}-{date:%d%m%Y}',
        'foreword': f'przedmowa-wydania-{n}',
        'toc': f'spis-osob-autorskich-{n}',
    }


# ------------------------------------------------------------------ plan
def bio_of(paragraph, name):
    """Treść biogramu, gdy akapit ma postać „Imię Nazwisko - …”."""
    clean = lambda v: re.sub(f'[ {NB}]+', ' ', v)
    match = re.match(re.escape(clean(name)) + r' ?[-–—]\s*(.*)$', clean(visible_text(paragraph)), re.S | re.I)
    return match.group(1) if match else None


def classify_order(src, known):
    """Plik kolejności → [(osoba, [tytuły])]. Osoba = ma biogram w działach albo profil na stronie."""
    entries, problems = [], []
    paragraphs = [p for doc in src.docs.values() for p in doc]
    for p in read_docx(src.order_file):
        line = re.sub(r'\s+', ' ', visible_text(p)).strip()
        if not line:
            continue
        has_bio = any(len(b) > 20 or b.lower() == 'taki sam'
                      for b in (bio_of(q, line) for q in paragraphs) if b is not None)
        if len(line) < 60 and (has_bio or norm(line) in known):
            entries.append((line, []))
        elif entries:
            entries[-1][1].append(line)
        else:
            problems.append(f'kolejność: tytuł przed pierwszą osobą: {line!r}')
    return entries, problems


def locate_titles(src, entries):
    """Dla każdego tytułu z kolejności: (plik, akapit). Zwraca teksty i miejsca biogramów."""
    bios = {}
    for name, _ in entries:
        for file, doc in src.docs.items():
            for p in doc:
                if bio_of(p, name) is not None:
                    bios[(file, p['i'])] = name

    def next_bio_owner(file, i):
        later = [k[1] for k in bios if k[0] == file and k[1] > i]
        return bios[(file, min(later))] if later else None

    used, texts, problems = set(), [], []
    for name, titles in entries:
        mine = []
        for line in titles:
            untitled = re.match(r'^\*\*\*\s*\[(.*)\]$', line)
            wanted = [norm(line)] + ([norm('***'), norm(untitled.group(1))] if untitled else [])
            found = []
            for file, doc in src.docs.items():
                for p in doc:
                    head = norm(first_line(p))
                    if not head or (file, p['i']) in used or (file, p['i']) in bios:
                        continue
                    exact = head in wanted
                    loose = not exact and min(len(head), len(wanted[0])) >= 12 and \
                        (head.startswith(wanted[0]) or wanted[0].startswith(head))
                    if exact or loose:
                        score = (next_bio_owner(file, p['i']) == name, is_bold(p), exact)
                        found.append((score, file, p))
            if not found:
                problems.append(f'nie znaleziono tytułu {line!r} ({name})')
                continue
            _, file, p = max(found, key=lambda f: (f[0], -f[2]['i']))
            used.add((file, p['i']))
            mine.append({
                'autor': name,
                'tytul': '***' if untitled else line,
                **({'notatka': untitled.group(1)} if untitled else {}),
                'plik': file, 'tytul_akapit': p['i'], 'tytul_do': p['i'],
                'w_akapicie': '\n' in visible_text(p),
            })
        # tytuł złożony z dwóch akapitów to w pliku kolejności dwie linie
        merged = []
        for t in mine:
            last = merged[-1] if merged else None
            adjacent = last and t['plik'] == last['plik'] and t['tytul_akapit'] == last['tytul_do'] + 1
            if adjacent and not (t['w_akapicie'] or last['w_akapicie']):
                last['tytul'] += ' ' + t['tytul']
                last['tytul_do'] = t['tytul_akapit']
            else:
                merged.append(t)
        texts += merged
    return texts, bios, problems


def build_plan(src, repo, args, old):
    meta = {'numer': args.numer, 'nazwa': args.nazwa, 'data': args.data}
    names = issue_names(meta)
    known = repo.author_names()
    entries, problems = classify_order(src, known)
    texts, bios, more = locate_titles(src, entries)
    problems += more

    existing = dict(repo.issue_posts(names['tag']))
    by_text = {}
    for slug, body in existing.items():
        author, label = repo.field(body, 'author'), repo.field(body, 'note') or repo.field(body, 'title')
        by_text[(author, norm(label or ''))] = slug
    taken = {names[k] for k in ('issue', 'premiere', 'foreword', 'toc')}

    def free_slug(base):
        slug, n = base, 2
        while slug in taken or (repo.post(slug).exists() and not repo.owned_by(slug, names['tag'])):
            slug = f'{base}-{n if n > 2 else meta["numer"]}'
            n += 1
        taken.add(slug)
        return slug

    sections = []
    for path in src.sections:
        title = re.sub(r'^\d+\.\s*', '', path.stem)
        sections.append({'slug': free_slug(slugify(title)), 'nazwa': title, 'plik': path.name, 'teksty': []})

    previous = {t['slug']: t for s in old.get('dzialy', []) for t in s['teksty']}
    marks = {}
    for t in texts:
        marks.setdefault(t['plik'], set()).add(t['tytul_akapit'])
    for file, i in bios:
        marks.setdefault(file, set()).add(i)

    for t in sorted(texts, key=lambda t: (t['plik'], t['tytul_akapit'])):
        section = next(s for s in sections if s['plik'] == t['plik'])
        doc = src.docs[t['plik']]
        end = min([i for i in marks[t['plik']] if i > t['tytul_do']], default=len(doc)) - 1
        start = t['tytul_akapit'] if t['w_akapicie'] else t['tytul_do'] + 1
        while start <= end and not visible_text(doc[start]):
            start += 1
        while end >= start and not visible_text(doc[end]):
            end -= 1
        if end < start:
            problems.append(f'pusty tekst: {t["tytul"]!r} ({t["autor"]})')
            continue
        body = doc[start:end + 1]
        if t['w_akapicie']:
            body = [drop_first_line(body[0])] + body[1:]
        author_slug = known.get(norm(t['autor']), slugify(t['autor']))
        label = t.get('notatka') or t['tytul']
        slug = by_text.get((author_slug, norm(label)))
        if slug:
            taken.add(slug)
        else:
            slug = free_slug(slugify(label))
        template, opts = guess_template(body)
        entry = {'slug': slug, 'tytul': t['tytul']}
        if t.get('notatka'):
            entry['notatka'] = t['notatka']
        entry.update(autor=t['autor'], szablon=template, tytul_akapit=t['tytul_akapit'], tresc=[[start, end]])
        if t['w_akapicie']:
            opts['w_akapicie'] = True
        if 'kategori' in norm(section['nazwa']):
            opts['recenzja'] = True
        if slug in previous:
            entry['szablon'] = previous[slug]['szablon']
            opts.update(previous[slug].get('opcje', {}))
        if opts:
            entry['opcje'] = opts
        section['teksty'].append(entry)

    def position(t, titles):
        label = norm(t.get('notatka') or t['tytul'])
        keys = [norm(re.sub(r'^\*\*\*\s*\[(.*)\]$', r'\1', line)) for line in titles]
        if label in keys:
            return keys.index(label)
        return next((k for k, key in enumerate(keys) if label.startswith(key)), len(keys))

    order = []
    for name, titles in entries:
        mine = [t for s in sections for t in s['teksty'] if t['autor'] == name]
        order.append([name, [t['slug'] for t in sorted(mine, key=lambda t: position(t, titles))]])
    issue_page = existing.get(names['issue'])
    start = old.get('start') or (issue_page and repo.field(issue_page, 'date')) or \
        datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:00Z')
    plan = {**meta, 'start': start, 'dzialy': sections, 'kolejnosc': order,
            'pomin': old.get('pomin', {}), 'biogramy': old.get('biogramy', {}),
            'krytycy': old.get('krytycy', {}), 'alt': old.get('alt', {})}
    return plan, problems


def check_coverage(src, plan):
    """Każdy akapit z treścią musi trafić do tytułu, treści, biogramu albo listy „pomin”."""
    problems, bios = [], {}
    names = [name for name, _ in plan['kolejnosc']]
    for section in plan['dzialy']:
        doc = src.docs.get(section['plik'])
        if doc is None:
            problems.append(f'brak pliku {section["plik"]}')
            continue
        used = set()
        for a, b in plan.get('pomin', {}).get(section['plik'], []):
            used.update(range(a, b + 1))
        for t in section['teksty']:
            at = t.get('tytul_akapit')
            if at is not None:
                label = norm(t.get('notatka') or t['tytul'])[:15]
                head = norm(visible_text(doc[at])) if at < len(doc) else ''
                if label not in head and head != '***':
                    problems.append(f'{t["slug"]}: akapit {at} to już nie tytuł (plik się zmienił? użyj plan --od-nowa)')
                used.add(at)
                # dalsze akapity tytułu
                j = at + 1
                while j < len(doc) and norm(visible_text(doc[j])) and norm(visible_text(doc[j])) in norm(t['tytul']) \
                        and not any(a <= j <= b for a, b in t['tresc']):
                    used.add(j)
                    j += 1
            for a, b in t['tresc']:
                used.update(range(a, b + 1))
        for p in doc:
            owner = next((n for n in names if bio_of(p, n) is not None), None)
            if owner and p['i'] not in used:
                bios[owner] = re.sub(r'\s+', ' ', bio_of(p, owner)).strip()
                used.add(p['i'])
        loose = [p['i'] for p in doc if visible_text(p) and p['i'] not in used]
        groups = []
        for i in loose:
            if groups and not any(visible_text(doc[k]) for k in range(groups[-1][1] + 1, i)):
                groups[-1][1] = i
            else:
                groups.append([i, i])
        for a, b in groups:
            problems.append(f'{section["plik"]}: akapity {a}–{b} nigdzie nie trafiły: {visible_text(doc[a])[:60]!r}')
    bios.update(plan.get('biogramy', {}))
    listed = {slug for _, slugs in plan['kolejnosc'] for slug in slugs}
    for section in plan['dzialy']:
        problems += [f'{t["slug"]}: brak w „kolejnosc”' for t in section['teksty'] if t['slug'] not in listed]
    problems += [f'brak biogramu w plikach: {n}' for n in names if not bios.get(n)]
    return problems, bios


def render(src, section, t):
    doc, opts = src.docs[section['plik']], t.get('opcje', {})
    paras = [doc[i] for a, b in t['tresc'] for i in range(a, b + 1)]
    if opts.get('w_akapicie'):
        paras = [drop_first_line(paras[0])] + paras[1:]
    markup = (poem if t['szablon'] == 'poem' else prose)(paras, opts)
    same = squash(''.join(p['text'] for p in paras)) == visible_html(markup)
    return markup, same, paras


def warnings_for(t, paras):
    out = []
    extras = sorted(set().union(*(p['extras'] for p in paras)))
    if extras:
        out.append(f'{t["slug"]}: w pliku jest {", ".join(extras)} – skrypt tego nie przenosi')
    if t['szablon'] == 'poem' and not t.get('opcje', {}).get('kolumny'):
        if any(len(l) > 130 for p in paras for l in p['text'].split('\n')):
            out.append(f'{t["slug"]}: bardzo długi wers w wierszu – sprawdź układ (szablon / opcja „kolumny”)')
    return out


def cmd_plan(src, repo, args):
    path = src.folder / PLAN_FILE
    old = json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}
    if old and not args.od_nowa:
        raise SystemExit(f'{path} już istnieje. --od-nowa przelicza granice i zachowuje szablony, opcje, alt, krytyków.')
    for key in ('numer', 'nazwa', 'data'):
        if getattr(args, key) is None:
            setattr(args, key, old.get(key))
        if getattr(args, key) is None:
            raise SystemExit(f'Podaj --{key}')
    plan, problems = build_plan(src, repo, args, old)
    for section in plan['dzialy']:
        print(f'\n{section["plik"]}  →  {section["slug"]}')
        for t in section['teksty']:
            markup, same, paras = render(src, section, t)
            lines = [plain(l) for l in markup.split('\n') if plain(l)]
            label = t.get('notatka') or t['tytul']
            flags = ' [' + ', '.join(t['opcje']) + ']' if t.get('opcje') else ''
            print(f'  {t["szablon"]:6} {t["tresc"][0][0]:>3}–{t["tresc"][0][1]:<3} {t["autor"]}: {label[:40]}'
                  f'  | {lines[0][:28]!r} … {lines[-1][-28:]!r}{flags}')
            if not same:
                problems.append(f'{t["slug"]}: HTML różni się od źródła')
            problems += warnings_for(t, paras)
    problems += check_coverage(src, plan)[0]
    path.write_text(json.dumps(plan, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
    total = sum(len(s['teksty']) for s in plan['dzialy'])
    print(f'\nTeksty: {total}, osoby: {len(plan["kolejnosc"])}. Plan: {path}')
    report('Do sprawdzenia', problems)


# ------------------------------------------------------------------ import
def front_matter(fields):
    return '\n'.join(f'{k}: {json.dumps(v, ensure_ascii=False)}' for k, v in fields.items() if v not in (None, ''))


class Importer:
    def __init__(self, src, repo, plan, overwrite):
        self.src, self.repo, self.plan, self.overwrite = src, repo, plan, overwrite
        self.names = issue_names(plan)
        self.clock = datetime.strptime(plan['start'][:16], '%Y-%m-%dT%H:%M')
        self.notes, self.differs = [], []
        self.first_run = not repo.post(self.names['issue']).exists()
        self.known = repo.author_names()
        self.chain = [self.names['foreword']]
        for s in plan['dzialy']:
            self.chain += [s['slug']] + [t['slug'] for t in s['teksty']]

    def nav(self, slug):
        return {'releasePost': self.names['issue']}

    def author_slug(self, name):
        return self.known.get(norm(name), slugify(name))

    def create(self, slug, body, title, note=None, **fields):
        """Nowy wpis albo, dla istniejącego, tylko porównanie treści (ręczne poprawki zostają)."""
        self.clock += timedelta(minutes=1)
        path = self.repo.post(slug)
        if path.exists():
            if not self.repo.owned_by(slug, self.names['tag']):
                raise SystemExit(f'Wpis {slug} należy do czegoś innego – zmień slug w planie.')
            if body is None:
                return
            text, eol = self.repo.read(path)
            head, current = text.split('\n---\n', 1)
            if current.strip() != body.strip():
                if slug in self.overwrite:
                    self.repo.write(path, f'{head}\n---\n\n{body}\n', eol)
                else:
                    self.differs.append(slug)
            return
        when = self.clock.strftime('%Y-%m-%dT%H:%M:00Z')
        data = {'title': title, 'note': note, 'date': when, 'updated': when, **fields, 'format': 'markdown'}
        body_block = f'\n\n{body}\n' if body else '\n'
        self.repo.write(path, f'---\n{front_matter(data)}\n---{body_block}')

    def fill(self, slug, placeholder, body, until=None):
        """Podmienia zaślepkę. `until`: podmienia wszystko od początku treści do tego znacznika."""
        path = self.repo.post(slug)
        if not path.exists():
            return False
        text, eol = self.repo.read(path)
        if placeholder not in text:
            return False
        head, current = text.split('\n---\n', 1)
        if until and until in current:
            current = '\n' + body + '\n' + current[current.index(until):]
        else:
            current = current.replace(placeholder, body)
        self.repo.write(path, f'{head}\n---\n{current}', eol)
        return True

    def add_fields(self, slug, **fields):
        path = self.repo.post(slug)
        text, eol = self.repo.read(path)
        head, body = text.split('\n---\n', 1)
        new = {k: v for k, v in fields.items() if self.repo.field(text, k) is None}
        if new:
            self.repo.write(path, f'{head}\n{front_matter(new)}\n---\n{body}', eol)

    # --- strony numeru
    def base_pages(self):
        n, name, names = self.plan['numer'], self.plan['nazwa'], self.names
        date = datetime.strptime(self.plan['data'], '%Y-%m-%d')
        dotted, spoken = f'{date:%d.%m.%Y}', f'{date.day} {MONTHS[date.month - 1]} {date.year}'
        self.create(names['issue'], '' if self.first_run else None,
                    f'Wydanie {n} „{name}”, {dotted}', kind='issue', author='admin', template='default',
                    tags=['wydania', names['tag']], mainTag='wydania', excludeFromHomepage=False, featured=True,
                    readingOrder=self.chain)
        intro = '\n\n'.join([
            f'Zapraszamy na wydarzenie premierowe {n}. numeru czasopisma literackiego „POZa Linią”.',
            f'Tym razem motywem będą „{name}”. W numerze zostaną zaprezentowane teksty '
            f'{len(self.plan["kolejnosc"])} osób autorskich.',
            f'📆 {spoken}', PH_PREMIERE, ACCESS])
        premiere_new = not self.repo.post(names['premiere']).exists()
        self.create(names['premiere'], intro if premiere_new else None, f'Premiera. Wydanie {n}, {dotted}',
                    kind='event', author='admin', template='default', tags=['wydarzenia', names['tag'], 'premiera'],
                    mainTag='wydarzenia', excludeFromHomepage=True, featured=True)
        foreword_new = not self.repo.post(names['foreword']).exists()
        self.create(names['foreword'], PH_FOREWORD if foreword_new else None, 'Przedmowa', note=f'wydania {n}',
                    kind='text', author='admin', template='text', tags=['przedmowa', names['tag']], mainTag=names['tag'],
                    excludeFromHomepage=True, metaTitle='Przedmowa', customTitle='Przedmowa', **self.nav(names['foreword']))

    def texts(self):
        problems = []
        for s in self.plan['dzialy']:
            new = not self.repo.post(s['slug']).exists()
            self.create(s['slug'], PH_CRITIC if new else None, s['nazwa'], kind='text', author='redakcja', template='review',
                        tags=['recenzje', self.names['tag'], s['slug']], mainTag=s['slug'],
                        excludeFromHomepage=True, **self.nav(s['slug']))
            for t in s['teksty']:
                markup, same, paras = render(self.src, s, t)
                if not same:
                    problems.append(f'{t["slug"]}: treść różni się od źródła')
                self.notes += warnings_for(t, paras)
                tags = (['recenzje'] if t.get('opcje', {}).get('recenzja') else []) + [self.names['tag'], s['slug']]
                self.create(t['slug'], markup, t['tytul'], note=t.get('notatka'), kind='text', author=self.author_slug(t['autor']),
                            template=t['szablon'], tags=tags, mainTag=s['slug'], excludeFromHomepage=True,
                            **self.nav(t['slug']), reviewPost=s['slug'])
        return problems

    def toc(self):
        texts = {t['slug']: t for s in self.plan['dzialy'] for t in s['teksty']}
        out = []
        for name, slugs in self.plan['kolejnosc']:
            out.append(f'- [{md_esc(name)}](/post/authors/{self.author_slug(name)}/)')
            for slug in slugs:
                t = texts[slug]
                label = f'{t["tytul"]} [{t["notatka"]}]' if t.get('notatka') else t['tytul']
                out.append(f'  - [{md_esc(label)}](/post/{slug}/)')
        self.create(self.names['toc'], '\n'.join(out), f'Osoby autorskie - Wydanie {self.plan["numer"]}',
                    kind='text', author='redakcja', template='default', tags=['spis-osob-autorskich', self.names['tag']],
                    mainTag='spis-osob-autorskich', excludeFromHomepage=True, releasePost=self.names['issue'],
                    customTitle='Osoby autorskie')

    def tags_and_authors(self, bios):
        flags = {'displayFeaturedImage': True, 'displayPostCounter': False, 'displayDescription': False,
                 'displayPostList': True}
        wanted = {self.names['tag']: {'name': f'Wydanie {self.plan["numer"]} „{self.plan["nazwa"]}”', **flags}}
        for s in self.plan['dzialy']:
            wanted[s['slug']] = {'name': s['nazwa'], 'description': f'<p>Sekcja Wydania {self.plan["numer"]}</p>', **flags}
        for slug, data in wanted.items():
            path = self.repo.tags / f'{slug}.json'
            if not path.exists():
                self.repo.write_json(path, data)
        for name, _ in self.plan['kolejnosc']:
            path = self.repo.authors / f'{self.author_slug(name)}.json'
            bio, same = bios[name], bios[name].lower() == 'taki sam'
            description = f'<p>{esc(bio)}</p>'
            if not path.exists():
                if same:
                    self.notes.append(f'{name}: biogram „taki sam”, ale nie ma profilu na stronie')
                self.repo.write_json(path, {'name': name} if same else {'name': name, 'description': description})
                continue
            text, eol = self.repo.read(path)
            data = json.loads(text)
            if same or plain(data.get('description')) == plain(description):
                continue
            if self.first_run:
                self.notes.append(f'biogram zaktualizowany: {name}')
                data['description'] = description
                self.repo.write_json(path, data, eol)
            else:
                self.notes.append(f'biogram różni się od pliku (nie ruszam): {name}')

    # --- materiały, które przychodzą później
    def document(self, path, *skip):
        paras = read_docx(path)
        skip = {norm(s) for s in skip}
        head = next((p for p in paras if visible_text(p)), None)
        if head and norm(visible_text(head)) in skip:
            paras = paras[head['i'] + 1:]
        extras = sorted(set().union(set(), *(p['extras'] for p in paras)))
        if extras:
            self.notes.append(f'{path.name}: w pliku jest {", ".join(extras)} – skrypt tego nie przenosi')
        markup = prose(paras, {})
        if squash(''.join(p['text'] for p in paras)) != visible_html(markup):
            raise SystemExit(f'{path.name}: HTML różni się od źródła')
        return markup

    def foreword(self):
        files = self.src.find(r'(^|/)przedmowa[^/]*\.docx$')
        if len(files) > 1:
            self.notes.append('kilka plików przedmowy – zostaw jeden')
        elif files:
            self.fill(self.names['foreword'], PH_FOREWORD, self.document(files[0], 'Przedmowa'))

    def premiere_text(self):
        files = self.src.find(r'(^|/)premiera[^/]*\.docx$')
        if len(files) == 1:
            path = self.repo.post(self.names['premiere'])
            text = path.read_text(encoding='utf-8') if path.exists() else ''
            until = '### Dostępność' if '### Dostępność' in text else '<h3>Dostępność</h3>'
            if self.fill(self.names['premiere'], PH_PREMIERE, self.document(files[0]), until=until):
                self.notes.append('zapowiedź premiery wzięta z pliku – przejrzyj i uzupełnij dostępność miejsca')

    def critics(self):
        found = {}
        for path in self.src.find(r'teksty kryty[^/]*/\d+\.\d+\.[^/]*\.docx$'):
            section, order = map(int, path.name.split('.')[:2])
            found.setdefault(section, {})[order] = path
        for number, s in enumerate(self.plan['dzialy'], 1):
            for order, path in sorted(found.get(number, {}).items()):
                surname = re.split(r'[\s,]+', path.stem.strip())[-1]
                author = self.plan.get('krytycy', {}).get(surname)
                if not author:
                    hits = [p.stem for p in self.repo.authors.glob('*.json')
                            if p.stem.endswith('-' + slugify(surname))]
                    if len(hits) != 1:
                        self.notes.append(f'{path.name}: nie wiem, kto to „{surname}” – dopisz w planie "krytycy"')
                        continue
                    author = hits[0]
                body = self.document(path, s['nazwa'])
                page = self.repo.post(s['slug'])
                if not page.exists():
                    continue
                if order == 1:
                    if self.fill(s['slug'], PH_CRITIC, body):
                        text, eol = self.repo.read(page)
                        text = re.sub(r'^author: .*$', f'author: "{author}"', text, count=1, flags=re.M)
                        self.repo.write(page, text, eol)
                elif order == 2:
                    slug = f'{s["slug"]}-2'
                    if self.repo.post(slug).exists():
                        continue
                    name = json.loads((self.repo.authors / f'{author}.json').read_text(encoding='utf-8'))['name']
                    self.create(slug, body, '***', note=f'Drugi tekst krytyczny ({name}) - {s["nazwa"]}', kind='text', author=author,
                                template='review', tags=['recenzje', self.names['tag'], s['slug']],
                                mainTag=s['slug'], excludeFromHomepage=True, releasePost=self.names['issue'],
                                secondTextTitle='***')
                    self.add_fields(s['slug'], coauthor=author, coauthorText=slug)
                else:
                    self.notes.append(f'{path.name}: strona działu mieści dwa teksty krytyczne')

    def graphic_files(self):
        """{klucz: [pliki]} dla grafik, które są już w folderze wydania."""
        files = self.src.find(r'(grafiki/[^/]+|wydarzenie[^/]*)\.(png|jpe?g)$', ('.png', '.jpg', '.jpeg'))
        keys = {'okladka': r'ok[lł]adk', 'przedmowa': r'^przed', 'spis': r'^spis', 'wydarzenie': r'wydarzenie'}
        # redakcja numeruje też grafiki spoza działów („0.0. …”, „6.0. Spis…”), więc numer jest tu pomijany
        found = {key: [f for f in files if re.search(pattern, re.sub(r'^[\d.]+\s*', '', f.name), re.I)]
                 for key, pattern in keys.items()}
        taken = {f for hits in found.values() for f in hits}
        for number, s in enumerate(self.plan['dzialy'], 1):
            pattern = rf'^{number}\.|^{re.escape(s["nazwa"])}'
            found[s['slug']] = [f for f in files if f not in taken and re.search(pattern, f.name, re.I)]
        return {key: hits for key, hits in found.items() if hits}

    def unknown_files(self):
        used = {self.src.order_file} | {self.src.base / s['plik'] for s in self.plan['dzialy']}
        used.update(self.src.find(r'(^|/)(przedmowa|premiera)[^/]*\.docx$'))
        used.update(self.src.find(r'teksty kryty[^/]*/\d+\.\d+\.[^/]*\.docx$'))
        used.update(f for hits in self.graphic_files().values() for f in hits)
        every = self.src.find('', ('.docx', '.odt', '.pdf', '.png', '.jpg', '.jpeg'))
        return [f.relative_to(self.src.folder).as_posix() for f in every if f not in used]

    def graphics(self):
        folder = self.repo.root / 'public/media/posts' / self.names['issue']
        for key, hits in self.graphic_files().items():
            if len(hits) > 1:
                self.notes.append(f'grafika „{key}”: kilka plików ({", ".join(f.name for f in hits)})')
            if len(hits) != 1:
                continue
            image = self.place_image(hits[0], folder, key)
            if image:
                self.wire_image(key, image)

    def place_image(self, source, folder, key):
        data = source.read_bytes()
        wide = image_size(data)[0] > MAX_WIDTH
        # ciężkie PNG bez przezroczystości (malowane grafiki po 2–3 MB) idą na stronę jako JPEG
        heavy = data[:4] == b'\x89PNG' and len(data) > JPEG_FROM and data[25] not in (4, 6)
        if wide or heavy:
            smaller = shrink(self.repo.root, source, jpeg=heavy)
            if smaller is None:
                self.notes.append(f'{source.name}: nie mam jak zmniejszyć (brak node/sharp), kopiuję w całości')
            else:
                data = smaller
        suffix = '.png' if data[:4] == b'\x89PNG' else '.jpg'
        target = folder / (key + suffix)
        width, height = image_size(data)
        changed = not target.exists() or target.read_bytes() != data
        if changed:
            key_name = target.relative_to(self.repo.root).as_posix()
            self.repo.log['zmienione' if target.exists() else 'utworzone'].append(key_name)
            if not self.repo.dry:
                folder.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
        if not self.repo.dry and target.exists() and (changed or not (folder / 'responsive' / f'{key}-xs.webp').exists()):
            make_responsive(self.repo.root, target)
        alt = self.plan.get('alt', {}).get(key)
        if not alt and changed:
            self.notes.append(f'grafika „{key}”: dopisz w planie "alt" (stary opis albo nazwa nie opisują obrazu)')
        return {'src': f'/media/posts/{self.names["issue"]}/{target.name}', 'alt': alt, 'width': width, 'height': height}

    def wire_image(self, key, image):
        names = self.names
        labels = {'okladka': f'Okładka wydania {self.plan["numer"]} „{self.plan["nazwa"]}”', 'przedmowa': 'Przedmowa',
                  'spis': 'Spis osób autorskich', 'wydarzenie': f'Premiera wydania {self.plan["numer"]}'}
        labels.update({s['slug']: s['nazwa'] for s in self.plan['dzialy']})

        def final(old_alt):
            return {**image, 'alt': image['alt'] or old_alt or labels[key]}

        def featured(slug):
            path = self.repo.post(slug)
            if not path.exists():
                return
            text, eol = self.repo.read(path)
            head, body = text.split('\n---\n', 1)
            old = re.search(r'^featuredImage:.*(?:\n[ \t]+.*)*', head, re.M)
            old_alt = None
            if old:
                match = re.search(r'alt"?: *"((?:[^"\\]|\\.)*)"', old.group())
                old_alt = match and json.loads(f'"{match.group(1)}"')
            line = 'featuredImage: ' + json.dumps(final(old_alt), ensure_ascii=False)
            head = head[:old.start()] + line + head[old.end():] if old else f'{head}\n{line}'
            self.repo.write(path, f'{head}\n---\n{body}', eol)

        # tylko tagi tego numeru: „przedmowa” to wspólny tag wszystkich wydań
        tag = names['tag'] if key == 'okladka' else key
        tag_path = self.repo.tags / f'{tag}.json'
        own = key == 'okladka' or any(s['slug'] == key for s in self.plan['dzialy'])
        if own and tag_path.exists():
            text, eol = self.repo.read(tag_path)
            data = json.loads(text)
            data['image'] = final(data.get('image', {}).get('alt'))
            self.repo.write_json(tag_path, data, eol)
        if key == 'okladka':
            featured(names['issue'])
        elif key == 'wydarzenie':
            featured(names['premiere'])
        else:
            slug = {'przedmowa': names['foreword'], 'spis': names['toc']}.get(key, key)
            path = self.repo.post(names['issue'])
            if not path.exists():
                return
            text, eol = self.repo.read(path)
            # Starsze numery (HTML) używały <section id="grid"> w treści; nowe używają pola `tiles` we frontmatterze
            if '<section id="grid">' in text:
                pattern = rf'<a href="/post/{re.escape(slug)}/"[^>]*>.*?</a>'

                def tile_html(match):
                    old = re.search(r'alt="([^"]*)"', match.group())
                    img = final(old and html.unescape(old.group(1)))
                    return (f'<a href="/post/{slug}/" class="post__image"><img class="post__image" src="{img["src"]}" '
                            f'alt="{html.escape(img["alt"])}" width="{img["width"]}" height="{img["height"]}"></a>')

                self.repo.write(path, re.sub(pattern, tile_html, text, count=1, flags=re.S), eol)
                return

            head, body = text.split('\n---\n', 1)
            order = [names['foreword']] + [s['slug'] for s in self.plan['dzialy']] + [names['toc']]
            old_block = re.search(r'^tiles:.*(?:\n[ \t]+.*)*', head, re.M)
            tiles = []
            if old_block:
                raw_tiles = old_block.group().split(':', 1)[1].strip()
                if raw_tiles.startswith('['):
                    tiles = json.loads(raw_tiles)
                else:
                    cur = None
                    for ln in old_block.group().splitlines()[1:]:
                        if re.match(r'^\s*-\s+', ln):
                            cur = {}
                            tiles.append(cur)
                            ln = re.sub(r'^\s*-\s+', '', ln)
                        if cur is not None and ':' in ln:
                            k, v = ln.split(':', 1)
                            v = v.strip()
                            if v.startswith('"'):
                                v = json.loads(v)
                            elif v.isdigit():
                                v = int(v)
                            else:
                                v = v.strip("'")
                            cur[k.strip()] = v
            existing = {t['post']: t for t in tiles if 'post' in t}
            old_alt = existing.get(slug, {}).get('alt')
            img = final(old_alt)
            existing[slug] = {'post': slug, 'src': img['src'], 'alt': img['alt'],
                              'width': img['width'], 'height': img['height']}
            ordered = [existing[s] for s in order if s in existing]
            for s, t in existing.items():
                if s not in order:
                    ordered.append(t)
            line = 'tiles: ' + json.dumps(ordered, ensure_ascii=False)
            head = head[:old_block.start()] + line + head[old_block.end():] if old_block else f'{head}\n{line}'
            self.repo.write(path, f'{head}\n---\n{body}', eol)


def image_size(source):
    data = source if isinstance(source, bytes) else source.read_bytes()
    if data[:8] == b'\x89PNG\r\n\x1a\n':
        return int.from_bytes(data[16:20], 'big'), int.from_bytes(data[20:24], 'big')
    i = 2
    while i + 9 < len(data):
        marker, length = data[i + 1], int.from_bytes(data[i + 2:i + 4], 'big')
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
            return int.from_bytes(data[i + 7:i + 9], 'big'), int.from_bytes(data[i + 5:i + 7], 'big')
        i += 2 + length
    raise SystemExit(f'Nieznany format obrazu: {source}')


def find_node():
    return shutil.which('node') or next((str(p) for p in [Path(r'C:\Program Files\nodejs\node.exe')] if p.exists()), None)


def shrink(root, source, jpeg=False):
    node = find_node()
    if not node:
        return None
    convert = '.jpeg({quality:86,chromaSubsampling:"4:4:4",mozjpeg:true})' if jpeg else ''
    script = ('const sharp=require("sharp");sharp(process.argv[1],{limitInputPixels:false})'
              f'.resize({{width:{MAX_WIDTH},withoutEnlargement:true}}){convert}.toBuffer().then(b=>process.stdout.write(b))')
    result = subprocess.run([node, '-e', script, str(source.resolve())], cwd=root, capture_output=True)
    return result.stdout if result.returncode == 0 and result.stdout else None


def make_responsive(root, target):
    """Generuje warianty responsive/<nazwa>-{xs..2xl}.webp, z których korzysta src/lib/content.ts."""
    node = find_node()
    if not node:
        return
    script = (
        'const fs=require("fs"),path=require("path"),sharp=require("sharp");'
        'const src=process.argv[1],dir=path.join(path.dirname(src),"responsive"),stem=path.parse(src).name;'
        'fs.mkdirSync(dir,{recursive:true});'
        'const W={xs:640,sm:768,md:1024,lg:1366,xl:1600,"2xl":1920};'
        '(async()=>{const m=await sharp(src).metadata();'
        'for(const[k,w]of Object.entries(W)){'
        'await sharp(src).resize({width:Math.min(w,m.width||w),withoutEnlargement:true})'
        '.webp({quality:82}).toFile(path.join(dir,`${stem}-${k}.webp`));}})();'
    )
    subprocess.run([node, '-e', script, str(target.resolve())], cwd=root, capture_output=True)


def load_plan(src):
    path = src.folder / PLAN_FILE
    if not path.exists():
        raise SystemExit(f'Najpierw: numer.py plan "{src.folder}" --numer … --nazwa … --data RRRR-MM-DD')
    return json.loads(path.read_text(encoding='utf-8'))


def report(title, items):
    items = list(dict.fromkeys(items))
    if items:
        print(f'\n{title} ({len(items)}):', *items, sep='\n  ')


def cmd_import(src, repo, args):
    plan = load_plan(src)
    problems, bios = check_coverage(src, plan)
    if problems:
        report('NIC NIE ZAPISANO. Popraw plan.json', problems)
        raise SystemExit(1)
    job = Importer(src, repo, plan, set(filter(None, args.nadpisz.split(','))))
    # najpierw próba na sucho, żeby błąd w połowie nie zostawił niepełnego numeru
    dry, repo.dry = repo.dry, True
    run_import(job, bios)
    if not dry:
        repo.log = {'utworzone': [], 'zmienione': []}
        repo.dry = False
        job = Importer(src, repo, plan, job.overwrite)
        run_import(job, bios)
    print('NA SUCHO – nic nie zapisano.' if dry else 'Zapisane.')
    for key, items in repo.log.items():
        print(f'{key}: {len(items)}')
        if items and (len(items) <= 15 or not job.first_run):
            print(*('  ' + i for i in items), sep='\n')
    report('Istnieją i różnią się od źródła (zostawione; --nadpisz slug, jeśli ma wygrać plik)', job.differs)
    report('Uwagi', job.notes)
    report('Pliki w folderze, których skrypt NIE użył (zła nazwa albo nowy rodzaj materiału)', job.unknown_files())


def run_import(job, bios):
    job.tags_and_authors(bios)
    job.base_pages()
    problems = job.texts()
    if problems:
        raise SystemExit('\n'.join(problems))
    job.toc()
    # na sucho przy pierwszym imporcie stron jeszcze nie ma, więc nie ma czego uzupełniać
    job.foreword()
    job.premiere_text()
    job.critics()
    job.graphics()


# ------------------------------------------------------------------ status
def cmd_status(src, repo, args):
    plan = load_plan(src)
    names = issue_names(plan)
    posts = dict(repo.issue_posts(names['tag']))
    if names['issue'] not in posts:
        raise SystemExit('Numeru nie ma jeszcze na stronie (uruchom import).')
    missing = []
    for slug, text in sorted(posts.items()):
        for placeholder, label in ((PH_FOREWORD, 'przedmowa'), (PH_CRITIC, 'tekst krytyczny'),
                                   (PH_PREMIERE, 'godzina, miejsce i program premiery')):
            if placeholder in text:
                missing.append(f'{slug}: {label}')
        if 'podamy razem z godziną' in text:
            missing.append(f'{slug}: dostępność miejsca')
    tags = [names['tag']] + [s['slug'] for s in plan['dzialy']]
    for tag in tags:
        path = repo.tags / f'{tag}.json'
        if not path.exists() or 'image' not in json.loads(path.read_text(encoding='utf-8')):
            missing.append(f'tag {tag}: brak grafiki')
    if 'featuredImage' not in posts.get(names['premiere'], ''):
        missing.append(f'{names["premiere"]}: brak grafiki wydarzenia')
    for key in Importer(src, repo, plan, set()).graphic_files():
        if not plan.get('alt', {}).get(key):
            missing.append(f'grafika {key}: brak opisu alternatywnego w planie ("alt")')
    hidden = sum(repo.field(t, 'hidden') == 'true' for t in posts.values())
    print(f'Wpisy numeru: {len(posts)} (ukryte: {hidden}). Każdy nieukryty trafi na produkcję przy scaleniu do main.')
    report('Brakuje', missing)
    if args.bez_budowania:
        return
    node = find_node()
    if not node:
        raise SystemExit('Brak node – nie sprawdzę budowania.')
    build = subprocess.run([node, 'node_modules/astro/bin/astro.mjs', 'build'], cwd=repo.root,
                           capture_output=True, text=True, encoding='utf-8', errors='replace')
    if build.returncode:
        print('\nBUDOWANIE NIE PRZESZŁO:', *(build.stdout + build.stderr).strip().split('\n')[-25:], sep='\n')
        raise SystemExit(1)
    broken, checked = check_links(repo.root / 'dist', list(posts) + [f'tags/{t}' for t in tags])
    print(f'\nBudowanie OK. Odnośniki sprawdzone: {checked}, zepsute: {len(broken)}')
    report('Zepsute', broken[:25])


def check_links(dist, slugs):
    def exists(url):
        path = dist / unquote(url.split('#')[0].split('?')[0]).lstrip('/')
        return path.is_file() or (path / 'index.html').is_file()

    broken, checked = [], 0
    for page in [dist / 'index.html'] + [dist / 'post' / s / 'index.html' for s in slugs]:
        if not page.is_file():
            broken.append(f'brak strony {page.relative_to(dist).as_posix()}')
            continue
        for url in re.findall(r'(?:href|src)="(/[^"/][^"]*)"', page.read_text(encoding='utf-8')):
            checked += 1
            if not exists(url):
                broken.append(f'{page.parent.name}: {url}')
    return list(dict.fromkeys(broken)), checked


def main():
    sys.stdout.reconfigure(encoding='utf-8')
    sys.stderr.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--repo', default=Path(__file__).resolve().parent.parent, help='katalog strony (do prób)')
    sub = parser.add_subparsers(dest='command', required=True)
    p = sub.add_parser('plan')
    p.add_argument('folder')
    p.add_argument('--numer', type=int)
    p.add_argument('--nazwa')
    p.add_argument('--data', help='data premiery RRRR-MM-DD')
    p.add_argument('--od-nowa', action='store_true')
    p = sub.add_parser('import')
    p.add_argument('folder')
    p.add_argument('--na-sucho', action='store_true')
    p.add_argument('--nadpisz', default='')
    p = sub.add_parser('status')
    p.add_argument('folder')
    p.add_argument('--bez-budowania', action='store_true')
    args = parser.parse_args()
    repo = Repo(args.repo, dry=getattr(args, 'na_sucho', False))
    {'plan': cmd_plan, 'import': cmd_import, 'status': cmd_status}[args.command](Sources(args.folder), repo, args)


if __name__ == '__main__':
    main()
