def mover_kind(path, source="", size=0.0):
    return "door" if "door" in path else "break" if "crate" in path else ""


def movers(items, made, to_game, stats):
    if made.get("fail"):
        raise RuntimeError("a door without a frame")
    stats["doors"] = sum(1 for x in items if x[2] == "door")
    stats["breakables"] = sum(1 for x in items if x[2] == "break")
    return ['{\n"classname" "%s"\n"origin" "%.3f %.3f %.3f"\n}\n' % (("func_door" if kind == "door" else "misc_model_breakable",) + tuple(to_game(m[:3, 3]))) for _, m, kind in items]
