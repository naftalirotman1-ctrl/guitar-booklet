"""Song dict (token bars) -> LilyPond source -> PDF (one system per page) + MIDI.

Token language for `bars` (one string per bar, written guitar pitch, LilyPond absolute names):
  c' d'8 fis'4. bes'16 r8      notes/rests; duration sticks until changed (LilyPond rule)
  ~  ( )  \\trill \\fermata    suffixes appended to a note token: e'4~  f'8(  g')
  3[e'8 f' g']                 triplet group (open with '3[', close with ']')
  RS / RE / RER                repeat start / end / end+start
  V1 / V2 / VE                 1st / 2nd ending open, end of endings
  FINE / FINEM / DCF           Fine (with || / mark only) / D.C. al Fine
  T3/4                         time change before this bar's notes
  P8                           mid-piece pickup (\\partial)
Song fields: title, key (LilyPond, e.g. "\\key g \\major"), time, partial (dur of bars[0] pickup),
  per (bars per system), marks {bar_index: text}, auto (derive \\time per bar), dc (D.C. at end),
  repeat (end with :|.), tempo (bpm for MIDI).
"""
import re, subprocess, os, math, hashlib
from fractions import Fraction as Fr

OPEN = [64, 59, 55, 50, 45, 40]  # strings 1..6, sounding MIDI
BASE = {'c': 0, 'd': 2, 'e': 4, 'f': 5, 'g': 7, 'a': 9, 'b': 11}
MK = r'\once \override Score.RehearsalMark.self-alignment-X = #RIGHT \once \override Score.RehearsalMark.break-visibility = ##(#t #t #f) \mark \markup \bold \fontsize #-2 '
SPECIAL = {
    'RS': r'\bar ".|:"', 'RE': r'\bar ":|."', 'RER': r'\bar ":|.|:"',
    'V1': r"""\set Score.repeatCommands = #'((volta "1."))""",
    'V2': r"""\set Score.repeatCommands = #'((volta #f) (volta "2.") end-repeat)""",
    'VE': r"""\set Score.repeatCommands = #'((volta #f))""",
    'FINEM': MK + '"Fine"', 'FINE': r'\bar "||" ' + MK + '"Fine"', 'DCF': MK + '"D.C. al Fine"',
}
TOK = re.compile(r"^([a-gr])((?:is|es)*)([',]*)(\d+\.*)?(.*)$")


def midi_of(name, acc, octs):
    m = 48 + BASE[name] + acc.count('is') - acc.count('es')  # c (no mark) = C3
    return m + 12 * octs.count("'") - 12 * octs.count(',')


def place(sounding):
    """first-position fingering: lowest string offering fret 0-4, else lowest fret anywhere (<=12)."""
    for s, o in enumerate(OPEN, 1):
        if 0 <= sounding - o <= 4:
            return s, sounding - o
    best = min(((sounding - o, s) for s, o in enumerate(OPEN, 1) if 0 <= sounding - o <= 12), default=None)
    if best is None:
        raise ValueError(f'note out of guitar range: MIDI {sounding}')
    return best[1], best[0]


def dur_len(dur):
    base = Fr(1, int(dur.rstrip('.'))); d = add = base
    for _ in range(dur.count('.')):
        add /= 2; d += add
    return d


def build(song):
    notes, fingers = [], []
    cur = Fr(1, 4); last_ts = None
    bars = song['bars']
    marks = {int(k): v for k, v in (song.get('marks') or {}).items()}
    nb = len(bars) - (1 if song.get('partial') else 0)
    nsys = max(1, math.ceil(nb / song.get('per', 4)))
    q, r = divmod(nb, nsys)
    ends, acc = set(), 0
    for z in [q + (1 if i < r else 0) for i in range(nsys)][:-1]:
        acc += z; ends.add(acc)
    for bi, bar in enumerate(bars):
        if bi in marks:
            notes.append(r'''\mark \markup \override #'(font-name . "Rubik") \fontsize #-1 "%s"''' % marks[bi])
        barlen, out, tup = Fr(0), [], False
        for t in bar.split():
            if t in SPECIAL:
                out.append(SPECIAL[t]); continue
            if re.match(r'^P\d+\.*$', t):
                out.append(r'\partial ' + t[1:]); continue
            if re.match(r'^T\d+/\d+$', t):
                out.append(r'\time ' + t[1:]); continue
            pre = ''
            if t.startswith('3['):
                pre, t, tup = r'\tuplet 3/2 { ', t[2:], True
            close = t.endswith(']')
            if close: t = t[:-1]
            m = TOK.match(t)
            if not m: raise ValueError(f"{song['title']}: bad token {t!r} in bar {bi+1}")
            name, acc_, octs, dur, rest = m.groups()
            if dur: cur = dur_len(dur)
            barlen += cur * (Fr(2, 3) if tup else 1)
            if name == 'r':
                out.append(pre + t)
            else:
                s_, f = place(midi_of(name, acc_, octs) - 12)
                out.append(f"{pre}{name}{acc_}{octs}{dur or ''}\\{s_}{rest}")
                fingers.append('"%d"' % f)
            if close:
                out[-1] += ' }'; tup = False
        if song.get('auto'):
            den = 8 if (barlen * 8).denominator == 1 else 16
            ts = f"{int(barlen * den)}/{den}"
            if ts != last_ts: notes.append(r'\time ' + ts); last_ts = ts
        notes.extend(out)
        last = bi == len(bars) - 1
        if not (song.get('partial') and bi == 0) and not last: notes.append('|')
        idx = bi + (0 if song.get('partial') else 1)
        if idx in ends and not last: notes.append(r'\pageBreak')
    return ' '.join(notes), ' '.join(fingers)


def ly(song, staff=28):
    mus, fing = build(song)
    partial = rf"\partial {song['partial']}" if song.get('partial') else ''
    end = r'\bar ":|."' if song.get('repeat') else r'\bar "|."'
    dc = (MK + '"D.C."') if song.get('dc') else ''
    tsig = '' if song.get('auto') else rf"\time {song['time']}"
    num, den = (song.get('time') or '4/4').split('/')
    tempo = song.get('tempo', 96 if den == '4' else 72)
    unit = '4' if den in ('4', '2') else '4.'
    return rf'''\version "2.24.0"
#(set-global-staff-size {staff})
\paper {{
  paper-width = 520\pt paper-height = 400\pt
  left-margin = 10\pt right-margin = 10\pt top-margin = 10\pt bottom-margin = 10\pt
  indent = 0 short-indent = 0 ragged-last = ##f ragged-bottom = ##t
  print-page-number = ##f
  oddHeaderMarkup = ##f evenHeaderMarkup = ##f oddFooterMarkup = ##f evenFooterMarkup = ##f
}}
\header {{ tagline = ##f }}
mel = {{ \numericTimeSignature {song['key']} {tsig} \autoLineBreaksOff {partial} {mus} {dc} {end} }}
fing = \lyricmode {{ \set ignoreMelismata = ##t {fing} }}
\score {{
  <<
    \new Staff = "s" \with {{ \omit StringNumber }} {{ \new Voice = "v" {{ \mel }} }}
    \new Lyrics \with {{ alignAboveContext = "s"
       \override LyricText.font-series = #'bold \override LyricText.font-size = #-1
       \override VerticalAxisGroup.nonstaff-relatedstaff-spacing = #'((basic-distance . 2.5) (padding . 0.6)) }}
       \lyricsto "v" {{ \fing }}
    \new TabStaff \with {{ \override TabNoteHead.font-series = #'bold \override TabNoteHead.font-size = #-1
        \omit StringNumber \omit Slur \omit PhrasingSlur \omit Rest
        \override VerticalAxisGroup.staff-staff-spacing = #'((basic-distance . 9) (padding . 1)) }}
      {{ \transpose c c, {{ \mel }} }}
  >>
  \layout {{
    \context {{ \Score \override SpacingSpanner.uniform-stretching = ##t \remove "Bar_number_engraver" }}
  }}
}}
\score {{ \unfoldRepeats {{ \transpose c c, {{ \tempo {unit} = {tempo} \mel }} }} \midi {{ }} }}
'''


def engrave(song, workdir):
    os.makedirs(workdir, exist_ok=True)
    src = ly(song)
    fn = os.path.join(workdir, hashlib.md5(src.encode()).hexdigest()[:12])
    if os.path.exists(fn + '.pdf'):          # cache: identical source already engraved
        return fn + '.pdf', fn + '.midi', []
    open(fn + '.ly', 'w').write(src)
    r = subprocess.run(['lilypond', '-o', fn, fn + '.ly'], capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(f"lilypond failed for {song['title']}:\n" + r.stderr[-1500:])
    warns = [l for l in r.stderr.splitlines() if 'barcheck' in l.lower() or 'error' in l]
    return fn + '.pdf', fn + '.midi', warns
