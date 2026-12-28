"""Add songs to the booklet's melody repertoire section and rebuild it in place.

The repertoire (all songs of the section, as token bars) travels INSIDE the booklet PDF as an embedded
file "repertoire.json", so every run starts from the booklet itself. First run: seed from
assets/repertoire.json.

usage:
  python3 booklet.py --book BOOK.pdf --add new.json [--category NAME] --preview OUT_preview.pdf
      -> only the new songs, numbered as they will be, + MIDI zip for listening. Nothing integrated.
  python3 booklet.py --book BOOK.pdf --add new.json [--category NAME] --out NEW_BOOK.pdf
      -> rebuild the whole section (TOC + songs), renumber following pages, update counts, verify.
  python3 booklet.py --book BOOK.pdf --rebuild --out NEW_BOOK.pdf      (after editing repertoire)
  python3 booklet.py --book BOOK.pdf --export rep.json                 (dump embedded repertoire)
  python3 booklet.py --book BOOK.pdf --import rep.json --out NEW.pdf   (replace repertoire, rebuild)
"""
import sys as _s, os as _o; _s.path.insert(0, _o.path.dirname(_o.path.abspath(__file__)))
import argparse, json, os, re, sys, zipfile, copy
import pymupdf
from reportlab.pdfgen import canvas
import layout
from layout import heb, W, H, R, LX, Y, C_TITLE, C_TEXT, C_PILL, C_META

HERE = os.path.dirname(os.path.abspath(__file__))
SEED = os.path.join(HERE, '..', 'assets', 'repertoire.json')
TOC_TITLE = 'תוכן העניינים · מאגר מנגינות'
SONG_MARK = 'פריטה / מקצב'
WORK = '/tmp/booklet_ly'

UNITS = ['', 'אחד', 'שניים', 'שלושה', 'ארבעה', 'חמישה', 'שישה', 'שבעה', 'שמונה', 'תשעה']
TEENS = ['עשרה', 'אחד עשר', 'שנים עשר', 'שלושה עשר', 'ארבעה עשר', 'חמישה עשר', 'שישה עשר', 'שבעה עשר', 'שמונה עשר', 'תשעה עשר']
TENS = ['', '', 'עשרים', 'שלושים', 'ארבעים', 'חמישים', 'שישים', 'שבעים', 'שמונים', 'תשעים']


def heb_num(n):
    """masculine number words (for 'שירים'), 1..199"""
    pre = ''
    if n >= 100:
        pre, n = 'מאה', n - 100
        if not n: return pre
        pre += ' ו' if (n < 20 or n % 10 == 0) else ' '
    if n < 10: w = UNITS[n]
    elif n < 20: w = TEENS[n - 10]
    else: w = TENS[n // 10] + (' ו' + UNITS[n % 10] if n % 10 else '')
    return pre + w


def norm(t):
    return re.sub(r'[\s\-־"\'״׳()]+', '', re.sub(r'\(.*?\)', '', t))


def get_rep(doc):
    if 'repertoire.json' in doc.embfile_names():
        return json.loads(doc.embfile_get('repertoire.json'))
    print('no embedded repertoire: seeding from assets/repertoire.json')
    return json.load(open(SEED))


def find_section(doc):
    start = next((i for i, p in enumerate(doc) if TOC_TITLE in p.get_text()), None)
    if start is None: return None, None
    end = start
    while end < len(doc) and (TOC_TITLE in doc[end].get_text() or SONG_MARK in doc[end].get_text()):
        end += 1
    return start, end


def redact(page, rects):
    for r in rects: page.add_redact_annot(r, fill=(1, 1, 1))
    page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE)


def spans(page):
    for b in page.get_text('dict')['blocks']:
        for l in b.get('lines', []):
            for s in l['spans']: yield s


def overlay(page, draw):
    tmp = '/tmp/_ov.pdf'; c = canvas.Canvas(tmp, pagesize=(W, H)); draw(c); c.save()
    page.show_pdf_page(page.rect, pymupdf.open(tmp), 0)


def add_songs(rep, new, category):
    have = {norm(s['title']) for g in rep['categories'] for s in g['songs']}
    for s in new:
        if 'TODO' in (s.get('credit'), s.get('pill')):
            sys.exit(f"fill credit/pill for {s['title']} in the JSON first")
        if norm(s['title']) in have and 'לחן נוסף' not in s['title']:
            print(f"WARNING: '{s['title']}' already in repertoire (add '(לחן נוסף)' if it is a different tune)")
        cat = s.pop('category', None) or category or rep['categories'][-1]['name']
        g = next((g for g in rep['categories'] if g['name'] == cat), None)
        if g is None: g = {'name': cat, 'songs': []}; rep['categories'].append(g)
        g['songs'].append(s)


def booklet_dupes(doc, new, start):
    toc_text = ' '.join(doc[i].get_text() for i in range(min(10, start or 10)))
    toc_n = norm(toc_text)
    return [s['title'] for s in new if norm(s['title']) and norm(s['title']) in toc_n]


def preview(rep_before, new, out):
    groups, last = layout.numbered(rep_before)
    n = last + 1; songs = []
    for s in new:
        s = dict(s); s['num'] = n; n += 1; songs.append(s)
    toc, _, midis, warns = layout.song_pages(songs, 1, out, WORK)
    zp = os.path.splitext(out)[0] + ' - MIDI.zip'
    with zipfile.ZipFile(zp, 'w') as z:
        for s, m in zip(songs, midis): z.write(m, f"{s['num']} {s['title']}.mid")
    print('preview:', out, '| midi:', zp); [print('WARN', w) for w in warns]


def integrate(doc, rep, out, after=None):
    start, end = find_section(doc)
    if start is None:
        if after is None: sys.exit('no repertoire section in booklet: pass --after PAGE')
        start = end = after
    info = layout.build_section(rep, start + 1, '/tmp/_section.pdf', WORK)
    sec = pymupdf.open('/tmp/_section.pdf')
    new = pymupdf.open()
    if start: new.insert_pdf(doc, from_page=0, to_page=start - 1)
    new.insert_pdf(sec)
    tail0 = len(new)
    if end < len(doc): new.insert_pdf(doc, from_page=end, to_page=len(doc) - 1)
    # renumber pages after the section
    for i in range(tail0, len(new)):
        p = new[i]
        nums = [pymupdf.Rect(s['bbox']) for s in spans(p) if s['bbox'][1] > 805 and s['text'].strip().isdigit()
                and abs((s['bbox'][0] + s['bbox'][2]) / 2 - W / 2) < 40]
        if nums:
            redact(p, [r + (-2, -1, 2, 1) for r in nums])
            overlay(p, lambda c, n=i + 1: (c.setFont('Assistant', 8.5), c.setFillColor(C_META), c.drawCentredString(W / 2, Y(817.9), str(n))))
    # song count on the title pages ("... שירים, ...")
    total = info['last_num']
    for i in range(min(4, start)):
        p = new[i]; hits = [s for s in spans(p) if 'שירים' in s['text'] and len(s['text']) < 80]
        if hits:
            s0 = max(hits, key=lambda h: len(h['text'])); txt = s0['text']; base = pymupdf.Rect(s0['bbox'])
            m = re.search(r'שירים(.*)$', txt.strip()); tailtxt = m.group(1) if m else ''
            redact(p, [pymupdf.Rect(h['bbox']) + (-2, -1, 2, 1) for h in hits])
            overlay(p, lambda c: heb(c, 'RubikL', round(s0['size'], 1), C_META, (base.x0 + base.x1) / 2, base.y1 - 3,
                                     f'{heb_num(total)} שירים{tailtxt}', 'center'))
            break
    # pointer row in the main TOC
    for i in range(min(10, start)):
        p = new[i]; hit = next((s for s in spans(p) if 'תוכן מפורט בעמוד' in s['text']), None)
        if hit:
            yb = hit['bbox'][3]
            redact(p, [pymupdf.Rect(LX - 2, yb - 13, R + 2, yb + 2)])
            def draw(c, yb=yb - 2.5):
                c.setFont('RubikL', 11); c.setFillColor(C_TITLE); c.drawRightString(R, Y(yb), f"{info['first_num']}–{total}")
                heb(c, 'RubikL', 11.5, C_TEXT, 518, yb, 'מאגר מנגינות מסורתיות · תווים וטאב')
                heb(c, 'Assistant', 9.5, C_PILL, 311.3, yb, f"{total - info['first_num'] + 1} מנגינות, תוכן מפורט בעמוד {start + 1}")
                c.setFont('Assistant', 10.5); c.setFillColor(C_TEXT); c.drawString(LX, Y(yb + .5), str(start + 1))
            overlay(p, draw); break
    if 'repertoire.json' in new.embfile_names(): new.embfile_del('repertoire.json')
    new.embfile_add('repertoire.json', json.dumps(rep, ensure_ascii=False).encode(), filename='repertoire.json')
    new.save(out, garbage=3, deflate=True)
    # verify
    chk = pymupdf.open(out); bad = []
    for n, t, pg in info['toc']:
        if f'{n}.' not in chk[pg - 1].get_text().replace(' ', '') and str(n) not in chk[pg - 1].get_text():
            bad.append((n, t, pg))
    for i in range(start, len(chk)):
        if not any(s['text'].strip() == str(i + 1) for s in spans(chk[i]) if s['bbox'][1] > 805):
            bad.append(('footer', i + 1))
    print(f"{out}: {len(chk)} pages | songs {info['first_num']}-{total} | section p.{start+1}-{start+info['pages']}")
    print('CHECK OK' if not bad else f'CHECK FAILED: {bad[:10]}')
    [print('WARN', w) for w in info['warnings']]
    info['check'] = bad
    return info


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--book', required=True); ap.add_argument('--add'); ap.add_argument('--category')
    ap.add_argument('--out'); ap.add_argument('--preview'); ap.add_argument('--rebuild', action='store_true')
    ap.add_argument('--export'); ap.add_argument('--import', dest='imp'); ap.add_argument('--after', type=int)
    a = ap.parse_args()
    doc = pymupdf.open(a.book); rep = get_rep(doc)
    if a.export:
        json.dump(rep, open(a.export, 'w'), ensure_ascii=False, indent=1); print('->', a.export); sys.exit()
    if a.imp: rep = json.load(open(a.imp))
    new = json.load(open(a.add)) if a.add else []
    if new:
        d = booklet_dupes(doc, new, find_section(doc)[0])
        if d: print('WARNING: titles already in the booklet TOC:', d)
    if a.preview:
        preview(rep, new, a.preview); sys.exit()
    rep2 = copy.deepcopy(rep); add_songs(rep2, copy.deepcopy(new), a.category)
    if not a.out: sys.exit('--out required')
    integrate(doc, rep2, a.out, a.after)
