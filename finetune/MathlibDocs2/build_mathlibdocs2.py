#!/usr/bin/env python3
"""Build MathlibDocs2 (Main Task 4, Stage 4): Mathlib definition docstrings + module-doc
"Main results / Main definitions" bullets, merged with A1 (MathLibDocstrings) into one
EXTRA file per training arm. Mathlib v4.19.0 (commit c44e0c8e), same as A1. No LLM.

Usage:
  python3 -I build_mathlibdocs2.py --mathlib <mathlib4@v4.19.0> --extract <extract_a1 out dir>
      --a1 <MathLibDocstrings_v4.19.0.jsonl> --mathlibqr <MathlibQR.json>
      --blueprints <blueprints.json> --scripts <dir holding extract_a1.py> --out <dir>

Writes into <out>:
  mathlibdocs2_defs_v4.19.0.jsonl        definition docstrings, cleaned (new concepts)
  mathlibdocs2_summaries_v4.19.0.jsonl   summary bullets, cleaned (one row per bullet)
  extra_arm1_a1_defs_summaries.jsonl     A1 + defs + summaries, one record per concept_id
  extra_arm2_a1_summaries.jsonl          A1 + summaries, one record per concept_id
  dropped_*.jsonl                        every dropped row with its reason
  build_stats.json                       every count below
"""
import argparse, collections, difflib, json, os, re, sys

KINDS_DEF = {"def", "abbrev", "structure", "class", "inductive", "irreducible_def"}
SKIP_MODULES = ("Mathlib.Tactic", "Mathlib.Lean", "Mathlib.Util", "Mathlib.Testing", "Mathlib.Deprecated",
                "Mathlib.Control", "Mathlib.Std", "Mathlib.Mathport", "Mathlib.Init")
META_SIG = re.compile(r"\b(MetaM|TacticM|TermElabM|CommandElabM|CoreM|MacroM|Expr|Syntax|IO|Json|MessageData|"
                      r"Format|Name|FVarId|MVarId|Simp\.\w+|Lean\.\w+|Qq|Q\(|DelabM|ToExpr|Repr)\b")
NOTE_START = re.compile(r"^(See |See also|Alias of|Deprecated|TODO|Porting note|Note:|Implementation note|`[^`]+`\.?$)", re.I)
IMPL = re.compile(r"\b(auxiliary|implementation detail|implementation of|internal use|used internally|helper (def|function|lemma|definition)|"
                  r"used in the proof|used to prove|do not use|should not be used|for performance|for computation purposes|"
                  r"is irreducible|unfolds? to|defeq|definitional(ly)? equal|this is a technical|allows (us to )?writ\w*|we will construct|"
                  r"avoid timeouts?)\b|^\(impl|^\(implementation\)|^In the following\b|^Heterobasic version of", re.I)
SIM_COPY = 0.8


CUT_TAIL = re.compile(r"\s(/-|section\b|namespace\b|end\b|variable\b|open\b|attribute\b|@\[|instance\b|theorem\b|lemma\b|def\b)")


def fix_sig(sig, name):
    """Cut a signature that ran on past its declaration (a structure/class with no `where` body)."""
    head, _, tail = sig.partition(name)
    m = CUT_TAIL.search(tail)
    return (head + name + (tail[: m.start()] if m else tail)).strip() if name in sig else sig


def bad_sig(sig, name):
    return (name not in sig) or len(sig) < 12 or "/-" in sig or re.search(r"\b(section|namespace|end|variable|open)\b\s", sig.split(":", 1)[-1]) is not None


def norm(t):
    return " ".join(t.split())


def sim(a, b):
    return difflib.SequenceMatcher(None, a.lower(), b.lower()).ratio()


def load_jsonl(p):
    with open(p, encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                yield json.loads(line)


def all_declarations(mathlib, scripts):
    """Every theorem/def-like declaration (with or without docstring): full name -> (kind, module, signature)."""
    sys.path.insert(0, scripts)
    import extract_a1 as ex
    ex.THEOREM_KW = {"theorem", "lemma"} | KINDS_DEF   # record these even without a docstring
    idx, moddocs = {}, []
    for dp, _, fs in sorted(os.walk(os.path.join(mathlib, "Mathlib"))):
        for f in sorted(fs):
            if not f.endswith(".lean"):
                continue
            p = os.path.join(dp, f)
            module = os.path.relpath(p, mathlib)[:-5].replace(os.sep, ".")
            for r in ex.scan_file(p, module):
                if r.get("kind") in ex.THEOREM_KW and r.get("name"):
                    kind = "theorem" if r["kind"] in ("theorem", "lemma") else r["kind"]
                    sig = re.sub(r"^(theorem|lemma|def|abbrev|structure|class|inductive|irreducible_def)\s+\S+",
                                 lambda m: f"{'theorem' if kind == 'theorem' else m.group(1)} {r['name']}",
                                 r["statement_source"], count=1)
                    idx.setdefault(r["name"], (kind, module, fix_sig(sig, r["name"]), r["is_private"]))
            src = open(p, encoding="utf-8").read()
            for kind, text, s, e, ln in ex.lex(src):
                if kind == "moddoc":
                    moddocs.append((module, ln, text[3:-2]))
    return idx, moddocs


HDR = re.compile(r"^#+\s*Main\s+(results?|statements?|theorems?|definitions?|declarations?|constructions?)\b.*$", re.I | re.M)
BULLET_HEAD = re.compile(r"^`([^`]+)`\s*(?:\([^)]*\)\s*)?[:,\-–—]?\s*(.*)$", re.S)
CONTEXT = re.compile(r"^(the same\b|and\b|also\b|similarly\b|same as\b|as above\b|in the settings? of\b|the above\b|both\b|"
                     r"the following\b|for functions which\b|a more familiar\b|variants?\b)|\b(previous (theorem|lemma|result|definition)|"
                     r"the above|\(a\) ?\u2194 ?\(b\)|the same statement|^the version\b|^the proofs?\b|^the (first|second) (one|statement))", re.I)
LEADING_NAMES = re.compile(r"^(?:(?:and|or|/)\s*)?(?:`[^`]+`\s*(?:,|and|or|/)?\s*)+:\s*")
LEAD_FRAG = re.compile(r"^(is|are|states|state|says|shows|proves|gives|constructs|defines|provides|asserts|establishes|"
                       r"computes|returns|expresses|identifies|characterizes|characterises)\b", re.I)


def bullets(moddocs):
    """Yield (module, line, header kind, raw item text) for every bullet in a Main ... section."""
    for module, ln, body in moddocs:
        for h in HDR.finditer(body):
            sect = body[h.end():]
            nx = re.search(r"^#+\s", sect, re.M)
            sect = sect[: nx.start()] if nx else sect
            for item in re.split(r"^\s*[*-]\s+", sect, flags=re.M)[1:]:
                yield module, ln, h.group(1).lower(), norm(item)


def resolve(name, module, idx, by_suffix):
    if "." not in name:                      # bare name: only trust a declaration in the bullet's own file
        same = [c for c in by_suffix.get(name, []) if idx[c][1] == module]
        return same[0] if len(same) == 1 else None
    if name in idx:
        return name
    cands = by_suffix.get(name.split(".")[-1], [])
    cands = [c for c in cands if c == name or c.endswith("." + name)]
    same = [c for c in cands if idx[c][1] == module]
    if len(same) == 1:
        return same[0]
    if len(cands) == 1:
        return cands[0]
    return None


def main():
    ap = argparse.ArgumentParser()
    for k in ("mathlib", "extract", "a1", "mathlibqr", "blueprints", "scripts", "out"):
        ap.add_argument("--" + k, required=True)
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    st = collections.OrderedDict()
    drops = collections.defaultdict(list)

    # ---- guards
    qr = {q["full_name"] for q in json.load(open(a.mathlibqr, encoding="utf-8"))}
    bp = set()
    for proj in json.load(open(a.blueprints, encoding="utf-8")):
        for t in proj.get("theorems", []):
            for d in re.split(r"[,\s]+", t.get("lean_decl") or ""):
                if d:
                    bp.add(d.strip())
    guard = qr | bp
    st["guard_mathlibqr_targets"] = len(qr)
    st["guard_blueprint_eval_decls"] = len(bp)

    # ---- A1, kept unchanged
    a1 = {r["concept_id"]: r for r in load_jsonl(a.a1)}
    st["a1_rows"] = len(a1)

    idx, moddocs = all_declarations(a.mathlib, a.scripts)
    by_suffix = collections.defaultdict(list)
    for n in idx:
        by_suffix[n.split(".")[-1]].append(n)
    st["declarations_indexed"] = len(idx)

    # ---- Source D: definition docstrings
    defs = {}
    raw = [r for r in load_jsonl(os.path.join(a.extract, "mathlib_docstrings_v4.19.0.jsonl")) if r.get("kind") in KINDS_DEF]
    st["defs_raw"] = len(raw)
    for r in raw:
        doc, name, mod = norm(r["docstring"] or ""), r["name"], r["module"]
        sig = idx.get(name, (None, None, fix_sig(r["statement_source"], name)))[2]
        reason = None
        if not name: reason = "no name"
        elif r["is_private"]: reason = "private"
        elif any(mod == m or mod.startswith(m + ".") for m in SKIP_MODULES): reason = "tactic/meta/programming module"
        elif any("deprecated" in x for x in r["attrs"]): reason = "deprecated"
        elif len(doc) < 40: reason = "docstring under 40 chars"
        elif NOTE_START.match(doc): reason = "cross-reference/note/TODO"
        elif IMPL.search(doc): reason = "implementation/proof note"
        elif META_SIG.search(r["statement_source"]): reason = "metaprogramming signature"
        elif bad_sig(sig, name): reason = "malformed signature"
        elif name in guard: reason = "eval guard (MathlibQR/blueprint)"
        elif name in a1 or name in defs: reason = "duplicate concept_id"
        if reason:
            drops["defs"].append({"name": name, "reason": reason, "docstring": doc[:200]})
            continue
        defs[name] = {"concept_id": name,
                      "views": {"nl_informal": doc, "lean_signature": sig},
                      "hard_negatives": {"nl": [], "lean": []},
                      "metadata": {"kind": r["kind"], "module_name": mod, "source": "MathlibDocs2:def_docstring",
                                   "mathlib_tag": "v4.19.0", "mathlib_commit": "c44e0c8ee63ca166450922a373c7409c5d26b00b",
                                   "github_url": r["github_url"]}}
    st["defs_kept"] = len(defs)
    st["defs_dropped_by_reason"] = dict(collections.Counter(d["reason"] for d in drops["defs"]).most_common())

    # ---- Source S: Main results / definitions bullets
    raw_b = list(bullets(moddocs))
    st["bullets_raw"] = len(raw_b)
    summ = []
    seen = set()
    for module, ln, hdr, item in raw_b:
        m = BULLET_HEAD.match(item)
        reason, target, text = None, None, ""
        if not m:
            reason = "no leading backticked name"
        else:
            name = m.group(1).split()[0]
            text = m.group(2).strip().lstrip("/").strip().rstrip(";,").strip()
            text = LEADING_NAMES.sub("", text).strip()
            pre = item[: m.end(1) + 1]
            if re.search(r"`[^`]+`\s*(,|and|/|or)\s*`", item[: len(item) - len(m.group(2))]):
                reason = "names several declarations"
            elif len(text) < 25 or len(text.split()) < 4:
                reason = "description too short"
            elif NOTE_START.match(text) or re.search(r"\b(TODO|deprecated)\b", text, re.I):
                reason = "note/TODO"
            elif CONTEXT.search(text):
                reason = "needs context (refers to another bullet or result)"
            elif text.rstrip().endswith(":") or text.rstrip().endswith("such that."):
                reason = "truncated description"
            else:
                target = resolve(name, module, idx, by_suffix)
                if not target:
                    reason = "name not resolved (notation or ambiguous)"
                else:
                    kind, tmod, sig, priv = idx[target]
                    if priv: reason = "private target"
                    elif kind not in {"theorem"} | KINDS_DEF: reason = "not a theorem or definition"
                    elif any(tmod == x or tmod.startswith(x + ".") for x in SKIP_MODULES): reason = "tactic/meta/programming module"
                    elif target in guard: reason = "eval guard (MathlibQR/blueprint)"
                    elif bad_sig(sig, target): reason = "malformed target signature"
            if not reason and LEAD_FRAG.match(text):
                text = f"`{name}` {text}"                      # "is the ..." -> "`foo` is the ..."
            if not reason:
                text = text[0].upper() + text[1:] if text[0].islower() and not text.startswith("`") else text
                if not text.endswith((".", "!", "?")):
                    text += "."
                own = [a1[target]["views"]["nl_informal"]] if target in a1 else []
                own += [defs[target]["views"]["nl_informal"]] if target in defs else []
                if own and max(sim(text, norm(o)) for o in own) >= SIM_COPY:
                    reason = "near-copy of the target's own docstring"
                elif (target, text.lower()) in seen:
                    reason = "duplicate bullet"
        if reason:
            drops["summaries"].append({"module": module, "reason": reason, "item": item[:200], "target": target})
            continue
        seen.add((target, text.lower()))
        kind, tmod, sig, _ = idx[target]
        summ.append({"concept_id": target,
                     "views": {"nl_informal": text, "lean_signature": sig},
                     "hard_negatives": {"nl": [], "lean": []},
                     "metadata": {"kind": kind, "module_name": tmod, "source": "MathlibDocs2:main_results_bullet",
                                  "bullet_module": module, "bullet_section": hdr, "mathlib_tag": "v4.19.0",
                                  "mathlib_commit": "c44e0c8ee63ca166450922a373c7409c5d26b00b",
                                  "github_url": f"https://github.com/leanprover-community/mathlib4/blob/v4.19.0/{module.replace('.', '/')}.lean#L{ln}"}})
    st["bullets_kept"] = len(summ)
    st["bullets_dropped_by_reason"] = dict(collections.Counter(d["reason"] for d in drops["summaries"]).most_common())
    tk = collections.Counter("theorem" if s["metadata"]["kind"] == "theorem" else "definition" for s in summ)
    st["bullets_kept_by_target_kind"] = dict(tk)
    st["bullets_on_a1_theorems"] = sum(s["concept_id"] in a1 for s in summ)
    st["bullets_on_kept_defs"] = sum(s["concept_id"] in defs for s in summ)

    # ---- consolidate: one record per concept_id (the trainer keeps only the first record of a new id)
    def merged(include_defs):
        recs = {cid: json.loads(json.dumps(r)) for cid, r in a1.items()}
        if include_defs:
            for cid, r in defs.items():
                recs[cid] = json.loads(json.dumps(r))
        for s in summ:
            cid = s["concept_id"]
            if cid in recs:
                rr = recs[cid]
                rr["views"].setdefault("nl_rephrasings", []).append(s["views"]["nl_informal"])
                rr["metadata"].setdefault("extra_sources", []).append("MathlibDocs2:main_results_bullet")
            else:
                recs[cid] = json.loads(json.dumps(s))
        return recs

    def dump(name, rows):
        with open(os.path.join(a.out, name), "w", encoding="utf-8") as fh:
            for r in rows:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")

    dump("mathlibdocs2_defs_v4.19.0.jsonl", defs.values())
    dump("mathlibdocs2_summaries_v4.19.0.jsonl", summ)
    for k, v in drops.items():
        dump(f"dropped_{k}.jsonl", v)
    for name, inc in (("extra_arm1_a1_defs_summaries.jsonl", True), ("extra_arm2_a1_summaries.jsonl", False)):
        recs = merged(inc)
        dump(name, recs.values())
        st[name] = {"records": len(recs),
                    "a1_records": sum(1 for c in recs if c in a1),
                    "new_records_vs_a1": len(recs) - len(a1),
                    "english_views_total": sum(1 + len(r["views"].get("nl_rephrasings", [])) for r in recs.values()),
                    "english_views_added_vs_a1": sum(1 + len(r["views"].get("nl_rephrasings", [])) for r in recs.values()) - len(a1)}
    json.dump(st, open(os.path.join(a.out, "build_stats.json"), "w"), indent=2)
    print(json.dumps(st, indent=2))


if __name__ == "__main__":
    main()
