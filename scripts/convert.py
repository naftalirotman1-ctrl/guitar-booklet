"""Convert machine-readable scores to song dicts (token bars, written guitar pitch).

Supported: MusicXML (.xml .musicxml .mxl), MIDI (.mid .midi), Guitar Pro 3-5 (.gp3 .gp4 .gp5),
Guitar Pro 7/8 (.gp, built-in parser), Guitar Pro 6 (.gpx, via MuseScore if installed),
plus anything music21 reads (.abc, .krn, .mei ...).

usage: python3 convert.py FILE [FILE...] -o new_songs.json [--part N] [--transpose SEMITONES] [--title T]
Prints one summary line per song (key, time, bars, frets, warnings). Titles/credit/pill/category are
left for you to fill in the JSON (fields marked "TODO").
"""
import sys as _s, os as _o; _s.path.insert(0, _o.path.dirname(_o.path.abspath(__file__)))
import sys, os, json, argparse, zipfile, subprocess, tempfile, shutil
import xml.etree.ElementTree as ET
from fractions import Fraction as Fr
import music21 as m21
from engrave import place

LY_ACC = {-2: 'eses', -1: 'es', 0: '', 1: 'is', 2: 'isis'}


# ---------- loading ----------
def load(path, part=None):
    ext = os.path.splitext(path)[1].lower()
    if ext in ('.gp3', '.gp4', '.gp5'):
        return from_pyguitarpro(path, part)
    if ext == '.gp':
        try:
            return from_gpif(path, part)
        except Exception as e:
            print(f'  gpif parser failed ({e}); trying MuseScore', file=sys.stderr)
            return load_via_musescore(path, part)
    if ext == '.gpx':
        return load_via_musescore(path, part)
    s = m21.converter.parse(path, quantizePost=ext in ('.mid', '.midi'), quarterLengthDivisors=(4, 3))
    return pick_part(s, part, midi=ext in ('.mid', '.midi'))


def load_via_musescore(path, part):
    exe = shutil.which('mscore3') or shutil.which('musescore3') or shutil.which('mscore')
    if not exe:
        raise SystemExit('Need MuseScore for this format: apt-get install -y musescore3')
    out = tempfile.mktemp(suffix='.musicxml')
    subprocess.run([exe, '-o', out, path], env=dict(os.environ, QT_QPA_PLATFORM='offscreen'),
                   capture_output=True, timeout=180)
    if not os.path.exists(out): raise SystemExit(f'MuseScore could not convert {path}')
    return pick_part(m21.converter.parse(out), part)


def pick_part(score, part, midi=False):
    parts = list(score.parts) if hasattr(score, 'parts') and len(score.parts) else [score]
    if part is not None:
        return parts[part]
    def score_part(p):
        ns = [n for n in p.recurse().notes]
        if not ns: return -1
        drum = any(getattr(i, 'midiChannel', None) == 9 for i in p.recurse().getElementsByClass(m21.instrument.Instrument))
        if drum: return -1
        avg = sum(max(x.midi for x in n.pitches) for n in ns) / len(ns)
        return avg + min(len(ns), 200) / 20      # melody: high register, enough notes
    return max(parts, key=score_part) if midi else next((p for p in parts if score_part(p) > 0), parts[0])


def build_stream(measures, key_fifths, mode, title):
    """measures: list of dict(ts=(n,d)|None, events=[(midi|None, ql Fraction, tuplet bool, tie_start bool)], rep_start, rep_end)"""
    p = m21.stream.Part()
    for i, mm in enumerate(measures):
        m = m21.stream.Measure(number=i + 1)
        if i == 0:
            m.insert(0, m21.key.KeySignature(key_fifths))
        if mm.get('ts'): m.insert(0, m21.meter.TimeSignature(f"{mm['ts'][0]}/{mm['ts'][1]}"))
        if mm.get('rep_start'): m.leftBarline = m21.bar.Repeat(direction='start')
        if mm.get('rep_end'): m.rightBarline = m21.bar.Repeat(direction='end')
        for midi, ql, tup, tie in mm['events']:
            el = m21.note.Rest() if midi is None else m21.note.Note(midi)
            el.duration = m21.duration.Duration(ql)
            if tie and midi is not None: el.tie = m21.tie.Tie('start')
            m.append(el)
        p.append(m)
    p.insert(0, m21.metadata.Metadata(title=title))
    if mode == 'minor': p.keyMode = 'minor'
    return p


def from_pyguitarpro(path, part):
    import guitarpro as gp
    song = gp.parse(path)
    tracks = [t for t in song.tracks if not t.isPercussionTrack]
    tr = tracks[part or 0]
    tuning = {s.number: s.value for s in tr.strings}
    measures, prev_ts = [], None
    for meas in tr.measures:
        h = meas.header
        ts = (h.timeSignature.numerator, h.timeSignature.denominator.value)
        ev = []
        for beat in meas.voices[0].beats:
            d = beat.duration
            ql = Fr(4, d.value) * (Fr(3, 2) if d.isDotted else 1)
            if d.tuplet.enters != 1: ql = ql * d.tuplet.times / d.tuplet.enters
            notes = [n for n in beat.notes if n.type != gp.NoteType.dead]
            if not notes or beat.status == gp.BeatStatus.rest:
                ev.append((None, ql, d.tuplet.enters != 1, False)); continue
            top = max(notes, key=lambda n: tuning[n.string] + n.value)
            pitch = tuning[top.string] + top.value
            if top.type == gp.NoteType.tie and ev and ev[-1][0] is not None:
                a = ev[-1]; ev[-1] = (a[0], a[1], a[2], True)
            ev.append((pitch, ql, d.tuplet.enters != 1, False))
        measures.append(dict(ts=ts if ts != prev_ts else None, events=ev,
                             rep_start=h.isRepeatOpen, rep_end=h.repeatClose > 0))
        prev_ts = ts
    ks = song.measureHeaders[0].keySignature.value
    return build_stream(measures, ks[0], 'minor' if ks[1] else 'major', song.title or os.path.basename(path)), +12


NV = {'Whole': 4, 'Half': 2, 'Quarter': 1, 'Eighth': Fr(1, 2), '16th': Fr(1, 4), '32nd': Fr(1, 8), '64th': Fr(1, 16)}


def from_gpif(path, part):
    """Guitar Pro 7/8 (.gp = zip with Content/score.gpif)."""
    with zipfile.ZipFile(path) as z:
        root = ET.fromstring(z.read('Content/score.gpif'))
    by = lambda tag: {e.get('id'): e for e in root.iter(tag) if e.get('id') is not None}
    rhythms, notes, beats, voices, bars = by('Rhythm'), by('Note'), by('Beat'), by('Voice'), by('Bar')
    tracks = list(root.find('Tracks'))
    ti = part or 0
    tuning = None
    for pp in tracks[ti].iter('Pitches'):
        tuning = [int(x) for x in pp.text.split()]; break
    tuning = tuning or [40, 45, 50, 55, 59, 64]

    def note_pitch(n):
        props = {p.get('name'): p for p in n.iter('Property')}
        if 'Midi' in props: return int(props['Midi'].findtext('Number'))
        if 'String' in props and 'Fret' in props:
            return tuning[int(props['String'].findtext('String'))] + int(props['Fret'].findtext('Fret'))
        cp = props.get('ConcertPitch') or props.get('TransposedPitch')
        if cp is not None:
            p = cp.find('Pitch'); acc = {'#': 1, 'b': -1, '##': 2, 'bb': -2}.get(p.findtext('Accidental') or '', 0)
            return m21.pitch.Pitch(p.findtext('Step') + str(int(p.findtext('Octave')))).midi + acc
        raise ValueError('note without pitch')

    measures, prev_ts, fifths, mode = [], None, 0, 'major'
    for i, mb in enumerate(root.find('MasterBars')):
        if i == 0:
            k = mb.find('Key')
            if k is not None:
                fifths = int(k.findtext('AccidentalCount') or 0); mode = (k.findtext('Mode') or 'Major').lower()
        ts = tuple(int(x) for x in mb.findtext('Time').split('/'))
        bar = bars[mb.findtext('Bars').split()[ti]]
        vid = bar.findtext('Voices').split()[0]
        ev = []
        if vid != '-1':
            for bid in voices[vid].findtext('Beats').split():
                b = beats[bid]; r = rhythms[b.find('Rhythm').get('ref')]
                ql = Fr(NV[r.findtext('NoteValue')])
                dots = r.find('AugmentationDot')
                if dots is not None:
                    add = ql
                    for _ in range(int(dots.get('count', 1))): add /= 2; ql += add
                tu = r.find('PrimaryTuplet')
                tup = tu is not None
                if tup: ql = ql * int(tu.get('den')) / int(tu.get('num'))
                ids = (b.findtext('Notes') or '').split()
                if not ids:
                    ev.append((None, ql, tup, False)); continue
                ns = [notes[x] for x in ids]
                top = max(ns, key=note_pitch)
                tie = top.find('Tie')
                if tie is not None and tie.get('destination') == 'true' and ev and ev[-1][0] is not None:
                    a = ev[-1]; ev[-1] = (a[0], a[1], a[2], True)
                ev.append((note_pitch(top), ql, tup, False))
        rep = mb.find('Repeat')
        measures.append(dict(ts=ts if ts != prev_ts else None, events=ev,
                             rep_start=rep is not None and rep.get('start') == 'true',
                             rep_end=rep is not None and rep.get('end') == 'true'))
        prev_ts = ts
    title = root.findtext('Score/Title') or os.path.basename(path)
    return build_stream(measures, fifths, mode, title), +12


# ---------- music21 stream -> token bars ----------
def ly_name(p, shift):
    p = p.transpose(shift) if shift else p
    acc = int(p.accidental.alter) if p.accidental else 0
    o = p.octave - 3
    return p.step.lower() + LY_ACC[acc] + ("'" * o if o > 0 else ',' * (-o))


CANDS = sorted(((base * mult, str(int(4 / base)) + '.' * dots)
                for base in (Fr(4), Fr(2), Fr(1), Fr(1, 2), Fr(1, 4), Fr(1, 8), Fr(1, 16))
                for dots, mult in ((0, Fr(1)), (1, Fr(3, 2)), (2, Fr(7, 4)))), reverse=True)


def dur_tokens(ql):
    """split a (non-tuplet) quarterLength into tied LilyPond durations, longest first"""
    out, rest = [], Fr(ql)
    while rest > 0:
        v, tok = next(((v, t) for v, t in CANDS if v <= rest), (None, None))
        if v is None: raise ValueError(f'unrepresentable duration {ql}')
        out.append(tok); rest -= v
    return out


def melody_events(part):
    """yield per measure: (timesig or None, [(pitch|None, ql, is_tuplet, tie)], rep_start, rep_end, bar_ql)"""
    res, last_ts = [], None
    for m in part.getElementsByClass(m21.stream.Measure):
        src = m.voices[0] if m.voices else m
        ts = m.timeSignature
        tsr = ts.ratioString if ts is not None else None
        evs = []
        for n in src.notesAndRests:
            if n.duration.quarterLength == 0: continue        # grace notes
            ql = Fr(n.duration.quarterLength).limit_denominator(48)
            tup = bool(n.duration.tuplets) or Fr(ql * 3).denominator == 1 and Fr(ql).denominator % 3 == 0
            if n.isRest: p = None
            elif n.isChord: p = max(n.pitches, key=lambda x: x.midi)
            else: p = n.pitch
            tie = n.tie is not None and n.tie.type in ('start', 'continue')
            evs.append((p, ql, tup, tie))
        rs = isinstance(m.leftBarline, m21.bar.Repeat) and m.leftBarline.direction == 'start'
        re_ = isinstance(m.rightBarline, m21.bar.Repeat) and m.rightBarline.direction == 'end'
        res.append((tsr if tsr != last_ts else None, evs, rs, re_, sum(e[1] for e in evs)))
        if tsr: last_ts = tsr
    # trim trailing empty measures
    while res and all(e[0] is None for e in res[-1][1]): res.pop()
    return res


def best_shift(meas, base_shift):
    ms = [e[0].midi for _, evs, *_ in meas for e in evs if e[0] is not None]
    if ms and all(52 <= x + base_shift <= 84 for x in ms):
        return base_shift                          # true octave is playable: keep it
    best = None
    for k in range(-3, 4):
        sh = base_shift + 12 * k
        ws = [x + sh for x in ms]
        ok = sum(52 <= w <= 84 for w in ws)          # playable written range (E3..C6)
        first = sum(55 <= w <= 76 for w in ws)       # first-position comfort zone
        sc = (ok, first, -abs(sorted(ws)[len(ws) // 2] - 67))
        if best is None or sc > best[0]: best = (sc, sh)
    return best[1]


def to_song(part, title, base_shift=0, transpose=0):
    meas = melody_events(part)
    shift = best_shift(meas, base_shift + transpose)
    # key
    ks = next(iter(part.recurse().getElementsByClass(m21.key.KeySignature)), None)
    if ks is None:
        k = part.analyze('key')
    else:
        k = ks.asKey('minor' if getattr(part, 'keyMode', None) == 'minor' or (isinstance(ks, m21.key.Key) and ks.mode == 'minor') else 'major')
    if shift % 12:
        k = k.transpose(shift % 12 if shift % 12 <= 6 else shift % 12 - 12)
    tonic = ly_name(m21.pitch.Pitch(k.tonic.name + '4'), 0).rstrip("'")
    key = rf"\key {tonic} \{k.mode}"
    first_ts = next((t for t, *_ in meas if t), '4/4')
    bars, warns = [], []
    cur_dur, frets = None, []
    for bi, (ts, evs, rs, re_, blen) in enumerate(meas):
        toks = []
        if ts and bi > 0: toks.append('T' + ts)
        if rs: toks.append('RS')
        i = 0
        while i < len(evs):
            p, ql, tup, tie = evs[i]
            if tup:                       # group a triplet run
                written = ql * Fr(3, 2); target = ql * 3
                grp, acc_ = [], Fr(0)
                while i < len(evs) and evs[i][2] and acc_ < target:
                    grp.append(evs[i]); acc_ += evs[i][1]; i += 1
                for j, (gp_, gql, _, gtie) in enumerate(grp):
                    d = dur_tokens(gql * Fr(3, 2))[0]
                    nm = 'r' if gp_ is None else ly_name(gp_, shift)
                    t = nm + d + ('~' if gtie and gp_ is not None else '')
                    toks.append(('3[' if j == 0 else '') + t + (']' if j == len(grp) - 1 else ''))
                cur_dur = None
                continue
            ds = dur_tokens(ql)
            nm = 'r' if p is None else ly_name(p, shift)
            for j, d in enumerate(ds):
                t = nm + (d if d != cur_dur else '')
                cur_dur = d
                if p is not None and (j < len(ds) - 1 or tie): t += '~'
                toks.append(t)
            if p is not None:
                try: frets.append(place(p.transpose(shift).midi - 12)[1])
                except ValueError as e: warns.append(f'bar {bi+1}: {e}')
            i += 1
        if re_: toks.append('RE')
        bars.append(' '.join(toks) if toks else 'r1')
    # pickup
    num, den = map(int, first_ts.split('/'))
    full = Fr(num * 4, den)
    partial = None
    if meas and 0 < meas[0][4] < full:
        partial = dur_tokens(meas[0][4])[0] if len(dur_tokens(meas[0][4])) == 1 else None
        if partial is None: warns.append('pickup length not a single duration; left as full bar')
    per = {'2/4': 6, '3/8': 6, '2/2': 4}.get(first_ts, 4)
    dens = sum(len(b.split()) for b in bars) / max(1, len(bars))
    if dens > 9: per = max(2, per - 1)
    if dens > 12: per = max(2, per - 2)
    song = dict(title=title, key=key, time=first_ts, credit='TODO', pill='TODO', bars=bars, per=per)
    if partial: song['partial'] = partial
    if any(t for t, *_ in meas[1:]): song['meta_time'] = ' · '.join(dict.fromkeys(t for t, *_ in meas if t))
    info = dict(key=f'{k.tonic.name} {k.mode}', time=first_ts, bars=len(bars),
                frets=f'{min(frets, default=0)}-{max(frets, default=0)}', shift=shift, warnings=warns)
    return song, info


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('files', nargs='+'); ap.add_argument('-o', '--out', default='new_songs.json')
    ap.add_argument('--part', type=int); ap.add_argument('--transpose', type=int, default=0)
    ap.add_argument('--title')
    a = ap.parse_args()
    out = []
    for f in a.files:
        r = load(f, a.part)
        part, base = (r if isinstance(r, tuple) else (r, 0))
        title = a.title or (part.metadata.title if part.metadata and part.metadata.title else None) \
            or os.path.splitext(os.path.basename(f))[0]
        song, info = to_song(part, title, base, a.transpose)
        song['src'] = os.path.basename(f)
        out.append(song)
        print(f"{song['title']}: {info}")
    json.dump(out, open(a.out, 'w'), ensure_ascii=False, indent=1)
    print('->', a.out)
