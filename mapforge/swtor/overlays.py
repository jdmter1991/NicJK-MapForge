"""Dirt and stains of a cooked world. SWTOR lays nearly white pictures over floors and walls that only darken what is under them
(GL_DST_COLOR GL_ZERO). In the shaders of the cooked world ("<name>_tw") that blend is missing: the overlay is drawn solid and
covers the floor in white. The shader of the same name without "_tw", the one the map file uses, still has the blend: it is
taken over, and the material is marked as blended and as one that takes no light (NicJK: TWMAT_BLEND, TWMAT_UNLIT in
codemp/rd-vulkan/tr_tworld.cpp). A renderer that does not know the second mark darkens the floor too much, but shows it."""
import re
import struct

BLEND, UNLIT = 1, 32
HEADER, RECORD = 112, 80
_SHADER = re.compile(r"^[ \t]*(textures/\S+)[ \t]*\r?\n?\s*\{((?:[^{}]|\{[^{}]*\})*)\}", re.M)


def is_overlay(body):
    """One stage, multiplied onto the picture, without light."""
    stages = re.findall(r"\{([^{}]*)\}", body)
    return (len(stages) == 1 and bool(re.search(r"\bblendFunc\s+(?:GL_DST_COLOR\s+GL_ZERO|filter)\b", stages[0], re.I))
            and bool(re.search(r"\brgbGen\s+identity\b", stages[0], re.I)))


def repair(text, world):
    """(shader text, cooked world, names of the overlays that were put right). Both come back unchanged when there is none."""
    if world[:4] != b"TWLD" or len(world) < HEADER:
        raise ValueError("not a .tworld")
    version, count = struct.unpack_from("<2I", world, 4)
    if version != 2 or len(world) < HEADER + RECORD * count:
        return text, world, []
    found = {m[1]: m for m in _SHADER.finditer(text)}
    out, done, parts = bytearray(world), [], []
    for i in range(count):
        at = HEADER + RECORD * i
        name = world[at:at + 64].split(b"\0")[0].decode("latin-1")
        plain = found.get(name[:-3]) if name.endswith("_tw") else None
        if plain is None or name not in found or not is_overlay(plain[2]):
            continue
        flags = struct.unpack_from("<I", world, at + 76)[0]
        if flags & (BLEND | UNLIT) == BLEND | UNLIT and is_overlay(found[name][2]):
            continue
        struct.pack_into("<I", out, at + 76, flags | BLEND | UNLIT)
        parts.append((found[name].span(2), plain[2]))
        done.append(name)
    for (a, b), body in sorted(set(parts), reverse=True):
        text = text[:a] + body + text[b:]
    return text, bytes(out) if done else world, done
