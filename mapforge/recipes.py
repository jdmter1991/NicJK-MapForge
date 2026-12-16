"""Recipes: the build steps of a map made in Blender (the Naboo Theed pipeline and the like), as data.

A recipe (recipes/<name>.json) names the map, its variables (paths relative to the project folder: the pipeline's
own folder with its tools) and per stage a list of operations:

  {"py": [script, args...]}            python <tools>/<script> args          ("optional": true: a failure is only logged)
  {"exe": [program, args...]}          a program (paths filled in like args)
  {"blender": [script, args...]}       a Blender script, read-only on the .blend; consecutive ones share one Blender
                                       session through <tools>/blender_batch.py (loading the scene takes minutes)
  {"copy": [src, dst]}                 copy a file ("copy_opt": only if it exists)
  {"seed": [paths...]}                 copy files / folders the stages do not write from the reference game folder
                                       ({ref}) into the job's game folder; "refs_in" + "refs_prefix": also every file
                                       named <prefix><name> in those files (the textures of door models, ...)
  {"gi": [program, args...], "parts": file}
                                       the vertex GI bake. Options: bake (hours; its parts are kept in the job folder),
                                       reuse (GI_RAW_IN=<parts>: seconds, valid only while the world is unchanged),
                                       skip (keep whatever light files the game folder has)
  {"note": text}                       written to the log
A failed or interrupted stage continues after its last finished command when retried.
  "gi_install": true on an op         it installs the GI bake's output: left out when the bake is skipped

Variables: the paths in "vars" (relative to the project folder unless absolute), the plain values in "values", plus {map}, {game} (the job's game
folder), {job} (the job folder), {pk3} (pk3 output folder), {tag}, {project}."""
import glob
import json
import os
import re
import shutil

from . import config

ROOT = config.ROOT
RECIPES = os.path.join(ROOT, "recipes")


def names():
    return sorted(os.path.splitext(os.path.basename(p))[0] for p in glob.glob(os.path.join(RECIPES, "*.json")))


def load(name):
    with open(os.path.join(RECIPES, name + ".json"), encoding="utf-8") as f:
        return json.load(f)


def project_default(cfg, name):
    return ((cfg.get("blend_projects") or {}).get(name)) or ""


def variables(ctx, recipe):
    o = ctx.job["options"]
    m = ctx.job["map"]
    proj = os.path.normpath(m.get("project") or "")
    v = {}
    for k, val in (recipe.get("vars") or {}).items():  # paths
        p = os.path.expandvars(str(val))
        v[k] = os.path.normpath(p if os.path.isabs(p) or not proj else os.path.join(proj, p))
    for k, val in (recipe.get("values") or {}).items():  # plain values (a region name, ...)
        v[k] = str(val)
    if m.get("ref"):
        v["ref"] = os.path.normpath(m["ref"])
    v.update(map=m["name"], game=ctx.game, job=ctx.dir, project=proj, tag=o.get("tag") or "mapforge",
             pk3=ctx.p("pk3_dir") or os.path.join(ROOT, "work", "pk3"))
    return v


def fill(s, v):
    def sub(mt):
        k = mt.group(1)
        if k not in v:
            raise KeyError("recipe variable {%s} is not set" % k)
        return v[k]
    for _ in range(3):  # variables may name others ({export}/gi uses {export})
        s2 = re.sub(r"\{([a-z_0-9]+)\}", sub, s)
        if s2 == s:
            break
        s = s2
    return s


def blender_paths(ctx, recipe, v):
    """Blender and the .blend: from the project's own config (the Naboo config has "blender" and "blend"), else Settings."""
    blender, blend = ctx.p("blender"), ""
    if recipe.get("blender_from_config") and os.path.isfile(v.get("config", "")):
        c = json.load(open(v["config"], encoding="utf-8"))
        blender = c.get("blender") or blender
        blend = c.get("blend") or ""
    blend = ctx.job["map"].get("blend") or blend
    return blender, blend


def run_stage(ctx, stage, StepError):
    recipe = load(ctx.job["map"]["recipe"])
    ops = (recipe.get("stages") or {}).get(stage) or []
    if not ops:
        ctx.log("the recipe has no %s stage" % stage)
        return "skipped"
    v = variables(ctx, recipe)
    if not v["project"] or not os.path.isdir(v["project"]):
        raise StepError("the project folder (%s) does not exist" % (v["project"] or "not set"))
    py = ctx.p("python") or "python"
    tools = v.get("tools", v["project"])
    o = ctx.job["options"]
    # resume: a retried stage goes on after the last command that finished ("Run from this step" starts it over)
    done = ctx.job["result"].setdefault("recipe_done", {})
    i = done.get(stage, -1) + 1
    if i:
        ctx.log("continuing after the %d commands that finished last time" % i)
    n = len(ops)
    while i < n:
        op = ops[i]
        ctx.progress(i / n, None)
        if i > 0:
            done[stage] = i - 1
            ctx.r.dirty(ctx.job)
        if op.get("gi_install") and o.get("gi_mode", "bake") == "skip":
            i += 1  # installs the GI bake's output, which was not made
            continue
        if "note" in op:
            ctx.log("# " + op["note"])
        elif "py" in op:
            a = [fill(x, v) for x in op["py"]]
            _run(ctx, [py, "-u", os.path.join(tools, a[0])] + a[1:], tools, op, StepError)
        elif "exe" in op:
            a = [fill(x, v) for x in op["exe"]]
            _run(ctx, a, tools, op, StepError)
        elif "blender" in op:
            jobs = []
            while i < n and "blender" in ops[i]:
                jobs.append([fill(x, v) for x in ops[i]["blender"]])
                i += 1
            i -= 1
            blender, blend = blender_paths(ctx, recipe, v)
            if not blender or not os.path.isfile(blender):
                raise StepError("Blender is not found (%s): set it in the project config or Settings" % blender)
            if not os.path.isfile(blend):
                raise StepError("the .blend file is not found: %s" % blend)
            jf = os.path.join(ctx.dir, "blender_jobs_%s.json" % stage)
            with open(jf, "w", encoding="utf-8") as f:
                json.dump(jobs, f, indent=1)
            ctx.log("Blender session for %d scripts (the .blend is only read; nothing is saved back)" % len(jobs))
            _run(ctx, [blender, "-b", "--factory-startup", "--disable-autoexec", blend, "--python",
                       os.path.join(tools, "blender_batch.py"), "--", jf], tools, op, StepError)
            if "BATCH failed" in _tail(ctx, stage):
                raise StepError("a Blender script failed (see the log: BATCH failed)")
        elif "copy" in op or "copy_opt" in op:
            src, dst = (fill(x, v) for x in (op.get("copy") or op.get("copy_opt")))
            if not os.path.isfile(src):
                if "copy_opt" in op:
                    ctx.log("(no %s)" % src)
                    i += 1
                    continue
                raise StepError("missing %s" % src)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(src, dst)
            ctx.log("copied %s -> %s" % (src, dst))
        elif "seed" in op:
            _seed(ctx, op, v, StepError)
        elif "gi" in op:
            mode = o.get("gi_mode", "bake")
            if mode == "skip":
                ctx.log("GI bake skipped (option): the game folder keeps the light files it has")
            else:
                a = [fill(x, v) for x in op["gi"]]
                os.makedirs(os.path.dirname(a[3]) if len(a) > 3 else ctx.dir, exist_ok=True)
                env = {}
                if mode == "reuse":
                    parts = fill(op["parts"], v)
                    if not os.path.isfile(parts):
                        raise StepError("no saved GI parts at %s: bake once first" % parts)
                    env["GI_RAW_IN"] = parts
                    ctx.log("GI from the saved parts of the last bake (%s): valid only if the world file is unchanged" % parts)
                else:
                    env["GI_RAW_OUT"] = os.path.join(ctx.dir, "gi", "parts.raw")
                    ctx.log("GI bake: this takes hours (the parts are kept in %s for quick re-fits)" % env["GI_RAW_OUT"])
                _run(ctx, a, tools, op, StepError, env=env)
        i += 1
    done.pop(stage, None)


def _tail(ctx, stage):
    try:
        with open(os.path.join(ctx.dir, ctx.step + ".log"), encoding="utf-8", errors="replace") as f:
            return f.read()[-20000:]
    except OSError:
        return ""


def _run(ctx, args, cwd, op, StepError, env=None):
    try:
        ctx.run(args, cwd=cwd, env=env)
    except StepError as e:
        if op.get("optional"):
            ctx.log("(optional step failed, going on: %s)" % e)
        else:
            raise


def _seed(ctx, op, v, StepError):
    ref = v.get("ref")
    if not ref or not os.path.isdir(ref):
        raise StepError("the reference game folder (%s) does not exist" % ref)
    game = v["game"]
    n = 0
    for rel in op["seed"]:
        rel = fill(rel, v)
        src, dst = os.path.join(ref, rel), os.path.join(game, rel)
        if os.path.isdir(src):
            for dp, _, fs in os.walk(src):
                for f in fs:
                    s = os.path.join(dp, f)
                    d = os.path.join(dst, os.path.relpath(s, src))
                    os.makedirs(os.path.dirname(d), exist_ok=True)
                    shutil.copy2(s, d)
                    n += 1
        elif os.path.isfile(src):
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(src, dst)
            n += 1
        else:
            ctx.log("(not in the reference folder: %s)" % rel)
    prefix = op.get("refs_prefix")
    if prefix:
        names = set()
        for rel in op.get("refs_in") or []:
            p = os.path.join(game, fill(rel, v))
            files = [os.path.join(dp, f) for dp, _, fs in os.walk(p) for f in fs] if os.path.isdir(p) else [p] if os.path.isfile(p) else []
            for f in files:
                with open(f, "rb") as fh:
                    for mt in re.finditer(re.escape(prefix).encode() + rb"([A-Za-z0-9_#.\-/]+)", fh.read()):
                        names.add(mt.group(1).decode("latin1"))
        for nm in sorted(names):
            stem = os.path.splitext(nm)[0]
            for s in glob.glob(os.path.join(ref, *prefix.strip("/").split("/"), glob.escape(stem) + ".*")):
                d = os.path.join(game, os.path.relpath(s, ref))
                if not os.path.isfile(d):
                    os.makedirs(os.path.dirname(d), exist_ok=True)
                    shutil.copy2(s, d)
                    n += 1
    ctx.log("seeded %d files from %s" % (n, ref))
