"""Booklet look (part-B song frame, repertoire TOC) + page packing.

build_section(repertoire, first_page, out_pdf, workdir) -> info dict
  renders: TOC pages for the whole repertoire, then every song (numbered from repertoire['first_num']).
"""
import sys as _s, os as _o; _s.path.insert(0, _o.path.dirname(_o.path.abspath(__file__)))
import os, json
from concurrent.futures import ThreadPoolExecutor
import pymupdf
from bidi.algorithm import get_display
from reportlab.pdfgen import canvas
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.lib.colors import Color, HexColor
from engrave import engrave

FONTS = os.path.join(os.path.dirname(__file__), '..', 'assets', 'fonts')
for n, f in [('RubikL', 'Rubik-300'), ('Assistant', 'Assistant-200')]:
    pdfmetrics.registerFont(TTFont(n, os.path.join(FONTS, f + '.ttf')))

W, H = 595.28, 841.89
R, LX = 561.3, 34
ORANGE = Color(0.706, 0.392, 0.165)
RULE = Color(0.788, 0.745, 0.69)
C_TITLE, C_META, C_TEXT, C_PILL = HexColor('#b4642a'), HexColor('#8a7a68'), HexColor('#2b2119'), HexColor('#6b4a2a')
TOP, BOTTOM, GAP = 96, 652, 6          # music area on a song page
STAGE = "שלב ו' · דרגה 6 מתוך 6"


def Y(y): return H - y


def heb(c, font, size, color, x, y, text, align='right'):
    c.setFont(font, size); c.setFillColor(color)
    t = get_display(text)
    {'right': c.drawRightString, 'left': c.drawString, 'center': c.drawCentredString}[align](x, Y(y), t)
    return pdfmetrics.stringWidth(t, font, size)


def segments_rtl(c, font, size, color, xr, y, segs, gap=4):
    x = xr
    for s in segs:
        x -= heb(c, font, size, color, x, y, s) + gap


def footer(c, page_no):
    c.setFont('Assistant', 8.5); c.setFillColor(C_META); c.drawCentredString(W / 2, Y(817.9), str(page_no))
    heb(c, 'Assistant', 8, C_META, LX, 817.9, 'כיף לנגן', 'left')


def frame(c, song, page_no, music_bottom, k=1, n=1):
    tw = heb(c, 'RubikL', 18, C_TITLE, R, 46, song['title'])
    if song.get('num'): c.drawRightString(R - tw - 5, Y(46), f"{song['num']}.")
    segs = ([f'דף {k} מתוך {n}', '|'] if n > 1 else []) + [song.get('credit', 'לחן עממי'), '•', song.get('meta_time', song['time']), '|', 'תווים וטאב']
    segments_rtl(c, 'RubikL', 9.5, C_META, R, 60, segs, gap=5)
    heb(c, 'Assistant', 9, C_META, LX, 60, STAGE, 'left')
    c.setFillColor(ORANGE)
    for i in range(6): c.circle(42 + 9 * i, Y(42.5), 3, fill=1, stroke=0)
    c.setStrokeColor(RULE); c.setLineWidth(0.9); c.line(LX, Y(69), R, Y(69))
    if song.get('pill'):
        t = get_display(song['pill']); w = pdfmetrics.stringWidth(t, 'Assistant', 8.5)
        c.setFillColor(Color(0.937, 0.906, 0.859)); c.roundRect(R - w - 16, Y(85), w + 16, 13, 6.5, fill=1, stroke=0)
        c.setFont('Assistant', 8.5); c.setFillColor(C_PILL); c.drawRightString(R - 8, Y(81.5), t)
    top = music_bottom + 22
    heb(c, 'Assistant', 8.5, C_META, R, top, 'מקום לרישום אצבועים, תרגילים והערות')
    c.setStrokeColor(Color(0.863, 0.824, 0.765)); c.setLineWidth(0.7)
    y = top + 22
    while y < 700:
        c.line(LX, Y(y), R, Y(y)); y += 22
    heb(c, 'RubikL', 10, C_TEXT, R, 715.9, 'פריטה / מקצב:')
    heb(c, 'Assistant', 8, HexColor('#b3a694'), LX, 715.9, '(המורה ממלא)', 'left')
    c.setFillColor(Color(0.984, 0.973, 0.953)); c.setStrokeColor(RULE); c.setLineWidth(0.9)
    c.roundRect(LX, Y(767.9), R - LX, 46, 5, fill=1, stroke=1)
    c.setStrokeColor(Color(0.867, 0.827, 0.769))
    for x in (165.8, 297.6, 429.5): c.line(x, Y(724), x, Y(766))
    c.setStrokeColor(Color(0.902, 0.863, 0.804)); c.line(40, Y(753.9), 555.3, Y(753.9))
    c.setFont('Assistant', 7); c.setFillColor(HexColor('#b3a694'))
    cell = (R - LX) / 4
    for q in range(4):
        for j, s in enumerate('1 & 2 & 3 & 4 &'.split()):
            c.drawCentredString(LX + q * cell + 12 + j * (cell - 24) / 7, Y(762.9), s)
    heb(c, 'RubikL', 10, C_TEXT, R, 781.9, 'הערות:')
    c.setStrokeColor(Color(0.863, 0.824, 0.765)); c.setLineWidth(0.7); c.line(LX, Y(783.9), 513.3, Y(783.9))
    c.setStrokeColor(RULE); c.setLineWidth(0.9); c.line(LX, Y(799.9), R, Y(799.9))
    footer(c, page_no)


def bboxes(path):
    out = []
    for p in pymupdf.open(path):
        r = pymupdf.Rect()
        for it in p.get_bboxlog():
            b = pymupdf.Rect(it[1])
            if b.is_valid and not b.is_empty and b.width < p.rect.width: r |= b
        out.append(r)
    return out


def pack(src):
    """one LilyPond page = one system; pack systems onto booklet pages."""
    bbs = bboxes(src)
    x0, x1 = 49.4, 545.9
    sc = min(min((x1 - x0) / b.width for b in bbs), 1.0)
    pages, y = [[]], TOP
    for i, b in enumerate(bbs):
        h = b.height * sc
        if pages[-1] and y + h > BOTTOM:
            pages.append([]); y = TOP
        pages[-1].append((i, b, pymupdf.Rect(x0, y, x0 + b.width * sc, y + h))); y += h + GAP
    return pages


def engrave_all(songs, workdir):
    with ThreadPoolExecutor(max_workers=os.cpu_count() or 2) as ex:
        return list(ex.map(lambda s: engrave(s, workdir), songs))


def song_pages(entries, first_page, out, workdir):
    """entries: list of song dicts with 'num'. Returns toc [(num, song, page)], next page, midis, warnings."""
    res = engrave_all([s for s in entries], workdir)
    c = canvas.Canvas(out + '.frame.pdf', pagesize=(W, H))
    place, toc, pno, warns = [], [], first_page, []
    for s, (pdf, mid, w) in zip(entries, res):
        warns += [f"{s['title']}: {x}" for x in w]
        pages = pack(pdf); toc.append((s.get('num'), s, pno))
        for k, items in enumerate(pages):
            frame(c, s, pno, items[-1][2].y1, k + 1, len(pages))
            c.showPage(); place.append((pdf, items)); pno += 1
    c.save()
    doc = pymupdf.open(out + '.frame.pdf')
    for pg, (src, items) in zip(doc, place):
        sd = pymupdf.open(src)
        for i, b, dest in items: pg.show_pdf_page(dest, sd, i, clip=b)
    doc.save(out, garbage=3, deflate=True); os.remove(out + '.frame.pdf')
    return toc, pno, [m for _, m, _ in res], warns


INFO_BOX = ['כל המנגינות בחלק הזה הועתקו מחדש: קו מנגינה בלבד, בלי עיבוד ובלי אקורדים.',
            'המקורות: לחנים עממיים ומסורתיים, ולחנים של מלחינים שנפטרו לפני יותר משבעים שנה.',
            'מספר מעל כל תו הוא הסריג בטאב. התווים כתובים כמקובל בגיטרה, אוקטבה מעל הצליל.',
            'בלחנים של עדות המזרח הושמטו רבעי הטונים, כדי שאפשר יהיה לנגן אותם בגיטרה.',
            '"לחן נוסף" מסמן מנגינה אחרת לשיר שכבר מופיע בחוברת.']


def toc_pages(groups, first_page, out):
    """groups: [(name, [(num, song, page)])]. Returns number of pages."""
    c = canvas.Canvas(out, pagesize=(W, H)); st = {'page': 0, 'y': 0}

    def new_page():
        if st['page']: footer(c, first_page + st['page'] - 1); c.showPage()
        st['page'] += 1
        heb(c, 'RubikL', 21, C_TITLE, R, 57, 'תוכן העניינים · מאגר מנגינות' + ('' if st['page'] == 1 else ' (המשך)'))
        if st['page'] == 1:
            heb(c, 'RubikL', 10, C_META, R, 76, "שלב ו' · תווים וטאבים · מנגינות מסורתיות ברשות הציבור, מסודרות לפי נושא")
        c.setStrokeColor(RULE); c.setLineWidth(0.9); c.line(LX, Y(88), R, Y(88)); st['y'] = 107

    new_page()
    for gname, rows in groups:
        if st['y'] + 19 + 29.5 * 2 > 790: new_page()
        y = st['y']
        c.setFillColor(Color(0.965, 0.937, 0.894)); c.roundRect(LX, Y(y + 19), R - LX, 19, 4, fill=1, stroke=0)
        heb(c, 'RubikL', 10, C_TITLE, 553.3, y + 13.5, gname)
        c.setFillColor(ORANGE)
        for i in range(6): c.circle(49 + 9 * i, Y(y + 10), 3, fill=1, stroke=0)
        st['y'] += 24
        for num, s, pno in rows:
            if st['y'] + 29.5 > 795: new_page()
            y = st['y']
            c.setFont('RubikL', 11); c.setFillColor(C_TITLE); c.drawRightString(R, Y(y + 11), str(num))
            heb(c, 'RubikL', 11.5, C_TEXT, 541.3, y + 11, s['title'])
            segments_rtl(c, 'RubikL', 8.5, C_META, 541.3, y + 22.8,
                         [s.get('credit', ''), '·', s.get('meta_time', s['time']), '·', 'תווים וטאב'], gap=3)
            heb(c, 'Assistant', 9.5, C_PILL, 311.3, y + 11, s.get('pill', ''))
            c.setFont('Assistant', 10.5); c.setFillColor(C_TEXT); c.drawString(LX, Y(y + 11.5), str(pno))
            c.setStrokeColor(Color(0.937, 0.906, 0.859)); c.setLineWidth(0.6); c.line(LX, Y(y + 28.6), R, Y(y + 28.6))
            st['y'] += 29.5
    bh = 30 + 17 * len(INFO_BOX)
    if st['y'] + bh + 20 > 795: new_page()
    y = st['y'] + 16
    c.setFillColor(Color(0.984, 0.969, 0.941)); c.setStrokeColor(RULE); c.setLineWidth(0.8)
    c.roundRect(LX, Y(y + bh), R - LX, bh, 6, fill=1, stroke=1)
    heb(c, 'RubikL', 11.5, C_TITLE, 547.3, y + 22, 'על מאגר המנגינות')
    for i, t in enumerate(INFO_BOX):
        heb(c, 'RubikL', 9.5, C_TEXT, 533.3, y + 42 + 17 * i, t)
        c.setFillColor(C_TITLE); c.circle(540, Y(y + 39 + 17 * i), 1.6, fill=1, stroke=0)
    footer(c, first_page + st['page'] - 1); c.save()
    return st['page']


def numbered(rep):
    n = rep.get('first_num', 48); groups = []
    for g in rep['categories']:
        rows = []
        for s in g['songs']:
            s = dict(s); s['num'] = n; n += 1; rows.append(s)
        groups.append((g['name'], rows))
    return groups, n - 1


def build_section(rep, first_page, out, workdir):
    groups, last = numbered(rep)
    songs = [s for _, rows in groups for s in rows]
    for ntoc in (1, 2, 3, 4, 5):          # TOC length decides where songs start; iterate to a fixed point
        toc, end, midis, warns = song_pages(songs, first_page + ntoc, out + '.songs.pdf', workdir)
        it = iter(toc)
        tgroups = [(g, [next(it) for _ in rows]) for g, rows in groups]
        if toc_pages(tgroups, first_page, out + '.toc.pdf') == ntoc: break
    d = pymupdf.open(out + '.toc.pdf'); d.insert_pdf(pymupdf.open(out + '.songs.pdf'))
    d.save(out, garbage=3, deflate=True)
    for f in (out + '.toc.pdf', out + '.songs.pdf'): os.remove(f)
    return dict(first_num=rep.get('first_num', 48), last_num=last, first_page=first_page, toc_pages=ntoc,
                pages=len(d), toc=[(n, s['title'], p) for n, s, p in toc], midis=midis, warnings=warns)
