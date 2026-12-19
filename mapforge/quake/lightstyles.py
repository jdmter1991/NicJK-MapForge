"""Quake light styles in Jedi Academy.

Quake animates light with style patterns, one letter per tenth of a second: 'a' is dark, 'm' normal, 'z' about
twice normal (value (letter - 'a') * 22, 256 = normal). Each style's light is baked into its own lightmap.

JA does the same with up to four lightmap slots per surface and 64 styles: 0-31 are patterns set by worldspawn
"ls_<N>r/g/b" keys, 32-63 are switched by light entities with a targetname. A JA pattern steps 20 times a second,
and its letters go from 'a' (off) to 'z' (the lightmap as stored).

So a Quake style becomes:
  * letters doubled (10 to 20 steps per second), up to 255 of them (NicJK cgame; JA's own limit was 63);
  * a headroom H = the pattern's brightest value over normal (at least 1): the style's lightmap is stored H times
    brighter (clipped at 255) and its letters scaled down by H, so Quake's brighter-than-normal steps still show.
Style 0 and the switchable styles (on = 'm') have H = 1.
"""

# id1 world.qc
QUAKE_STYLES = {
    0: 'm',
    1: 'mmnmmommommnonmmonqnmmo',
    2: 'abcdefghijklmnopqrstuvwxyzyxwvutsrqponmlkjihgfedcba',
    3: 'mmmmmaaaaammmmmaaaaaabcdefgabcdefg',
    4: 'mamamamamama',
    5: 'jklmnopqrstuvwxyzyxwvutsrqponmlkj',
    6: 'nmonqnmomnmomomno',
    7: 'mmmaaaabcdefgmmmmaaaammmaamm',
    8: 'mmmaaammmaaammmabcdefaaaammmmabcdefmmmaaaa',
    9: 'aaaaaaaazzzzzzzz',
    10: 'mmamammmmammamamaaamammma',
    11: 'abcdefghijklmnopqrrqponmlkjihgfedcba',
    63: 'a',
}
NORMAL = 12 * 22          # Quake's value of 'm'
MAX_LEN = 255             # NicJK cgame pattern limit (cg_light.c LIGHTSTYLE_MAXLEN - 1)


def pattern(style):
    return QUAKE_STYLES.get(style, 'm')


def headroom(style):
    """how much brighter than normal the style's brightest step is (>= 1)"""
    if style == 0 or style >= 32:
        return 1.0
    p = pattern(style)
    return max(1.0, max((ord(c) - 97) * 22 for c in p) / NORMAL)


def ja_pattern(style):
    """the JA letters of a Quake style (one channel; JA keeps r, g and b apart)"""
    h = headroom(style)
    out = []
    for c in pattern(style):
        v = (ord(c) - 97) * 22 / (NORMAL * h)          # 0..1 of the stored lightmap
        out.append(chr(97 + max(0, min(25, int(round(v * 25))))) * 2)
    s = ''.join(out)
    return s[:MAX_LEN] if len(s) <= MAX_LEN else ''.join(c for c in s[::2])[:MAX_LEN]


def worldspawn_keys(styles):
    """worldspawn keys for the pattern styles (1-31) a map uses"""
    keys = {}
    for st in sorted(set(styles)):
        if 1 <= st <= 31:
            p = ja_pattern(st)
            for ch in 'rgb':
                keys['ls_%d%s' % (st, ch)] = p
    return keys
