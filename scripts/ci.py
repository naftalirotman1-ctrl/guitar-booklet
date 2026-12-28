"""GitHub Actions entry point.

Takes every song file in new/ (MIDI, Guitar Pro, MusicXML, ABC), reads its optional details file
(same name + .txt), adds the songs to the booklet, checks it, and moves the processed files to done/.

Details file (UTF-8, all lines optional):
    שם: דיינו
    קרדיט: לחן עממי
    הערה: שמיניות רצופות · חוזרים פעמיים
    קטגוריה: חגים ומועדים
    טרנספוזיציה: -2        (semitones, optional)
    ערוץ: 1                (track number for MIDI/GP with several tracks, optional)
"""
import sys, os, glob, json, shutil, zipfile, copy
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pymupdf
import convert, booklet, layout

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NEW, DONE, OUT = (os.path.join(ROOT, d) for d in ('new', 'done', 'output'))
BOOK = os.path.join(ROOT, 'booklet', 'חוברת גיטרה.pdf')
IMG = ('.pdf', '.png', '.jpg', '.jpeg')
EXT = IMG + ('.mid', '.midi', '.gp3', '.gp4', '.gp5', '.gp', '.gpx', '.xml', '.musicxml', '.mxl', '.abc')
KEYS = {'שם': 'title', 'קרדיט': 'credit', 'הערה': 'pill', 'קטגוריה': 'category',
        'טרנספוזיציה': 'transpose', 'ערוץ': 'part'}


def details(path):
    txt = os.path.splitext(path)[0] + '.txt'
    d = {}
    if os.path.exists(txt):
        for line in open(txt, encoding='utf-8-sig'):
            if ':' in line:
                k, v = line.split(':', 1)
                if k.strip() in KEYS and v.strip(): d[KEYS[k.strip()]] = v.strip()
    return d, (txt if os.path.exists(txt) else None)


def scan_to_xml(path):
    """sheet-music image or PDF -> MusicXML with homr (one file = one song; PDF pages in order)."""
    import subprocess, tempfile
    work = tempfile.mkdtemp()
    if path.lower().endswith('.pdf'):
        pages = []
        for i, pg in enumerate(pymupdf.open(path)):
            f = os.path.join(work, f'p{i+1:02d}.png'); pg.get_pixmap(dpi=300).save(f); pages.append(f)
    else:
        f = os.path.join(work, 'p01' + os.path.splitext(path)[1].lower()); shutil.copy(path, f); pages = [f]
    r = subprocess.run(['homr', '--no-title'] + pages, capture_output=True, text=True)
    out = os.path.splitext(pages[0])[0] + '.musicxml'
    if r.returncode or not os.path.exists(out):
        raise SystemExit(f'זיהוי התווים נכשל עבור {os.path.basename(path)}:\n' + r.stdout[-800:] + r.stderr[-800:])
    return out


def main():
    os.makedirs(OUT, exist_ok=True)
    files = sorted(f for f in glob.glob(os.path.join(NEW, '*')) if f.lower().endswith(EXT))
    rebuild = os.environ.get('REBUILD') == '1'
    if not files and not rebuild:
        print('אין קבצים חדשים בתיקייה new'); return
    new, report = [], []
    for f in files:
        d, _ = details(f)
        src = scan_to_xml(f) if f.lower().endswith(IMG) else f
        r = convert.load(src, int(d['part']) - 1 if 'part' in d else None)
        part, base = r if isinstance(r, tuple) else (r, 0)
        title = d.get('title') or os.path.splitext(os.path.basename(f))[0]
        song, info = convert.to_song(part, title, base, int(d.get('transpose', 0)))
        song['credit'] = d.get('credit', 'לחן עממי')
        song['pill'] = d.get('pill', '')
        if 'category' in d: song['category'] = d['category']
        song['src'] = os.path.basename(f)
        new.append(song)
        scan = ' (זוהה מתמונה, לבדוק!)' if f.lower().endswith(IMG) else ''
        report.append(f"{title}{scan}: סולם {info['key']}, משקל {info['time']}, {info['bars']} תיבות, סריגים {info['frets']}"
                      + (f" | אזהרות: {'; '.join(info['warnings'])}" if info['warnings'] else ''))
    doc = pymupdf.open(BOOK)
    rep = booklet.get_rep(doc)
    dup = booklet.booklet_dupes(doc, new, booklet.find_section(doc)[0])
    if dup: report.append('שים לב, שמות שכבר מופיעים בחוברת: ' + ', '.join(dup))
    rep2 = copy.deepcopy(rep); booklet.add_songs(rep2, copy.deepcopy(new), None)
    tmp = os.path.join(OUT, 'booklet.pdf')
    info = booklet.integrate(doc, rep2, tmp, None)
    doc.close()
    if info['check']: raise SystemExit(f"הבדיקה נכשלה: {info['check'][:5]}")
    shutil.move(tmp, BOOK)
    # MIDI of the new songs, for listening
    if new:
        titles = {s['title'] for s in new}
        with zipfile.ZipFile(os.path.join(OUT, 'MIDI של השירים החדשים.zip'), 'w') as z:
            groups, _ = layout.numbered(rep2)
            for _, rows in groups:
                for s in rows:
                    if s['title'] in titles:
                        _, mid, _ = layout.engrave(s, booklet.WORK)
                        z.write(mid, f"{s['num']} {s['title']}.mid")
    for f in files:
        _, txt = details(f)
        for x in filter(None, (f, txt)):
            shutil.move(x, os.path.join(DONE, os.path.basename(x)))
    summary = '\n'.join(['## החוברת עודכנה',
                         f"שירים {info['first_num']}–{info['last_num']}, עמודים {info['first_page']}–{info['first_page'] + info['pages'] - 1}",
                         ''] + [f'- {r}' for r in report])
    print(summary)
    if os.environ.get('GITHUB_STEP_SUMMARY'):
        open(os.environ['GITHUB_STEP_SUMMARY'], 'a').write(summary + '\n')


if __name__ == '__main__':
    main()
