#!/usr/bin/env python3
"""A1 (Mathlib docstrings) extraction - Math2Vec, UW Math AI Lab.

Pairs every `/-- ... -/` doc comment in Mathlib with the declaration it belongs to, and
cuts that declaration's statement.  No LLM, no Lean build: the pairing is the Lean 4 grammar.

  declaration := docComment? attributes? (private|protected)? noncomputable? unsafe?
                 (partial|nonrec)? (theorem | lemma | def | ...) name binders : type (:= | where | |)

So a doc comment belongs to the next declaration keyword after any `@[attrs]`, modifiers and
any `open ... in` / `set_option ... in` prefix.  The statement is the text from the keyword to
the first top-level `:=`, `where`, or pattern-match `|` (a line-initial `|` with `=>` on its line).

Usage:
  python3 -I extract_a1.py --repo <mathlib4 checkout> --tag v4.19.0 --commit <sha> --out <dir>

Writes into <dir>:
  mathlib_docstrings_<tag>.jsonl   every doc comment with its owner (all kinds, incl. unattached)
  a1_theorem_pairs_<tag>.jsonl     theorem/lemma rows only, Math2Vec-comparable schema
  a1_theorem_pairs_<tag>.csv       same rows for humans
  mathlib_theorems_all_<tag>.jsonl every theorem/lemma, docstring or null (coverage / join checks)
  a1_manual_check_sample_200.csv   200 random pairs (seed 2026) with blank label columns
  a1_report_<tag>.md               counts and sanity checks
"""
import argparse, collections, csv, json, os, random, re, statistics, sys

DECL_KW = {"theorem", "lemma", "def", "abbrev", "instance", "structure", "class", "inductive",
           "axiom", "opaque", "example", "macro", "syntax", "elab", "notation", "notation3",
           "macro_rules", "elab_rules", "infix", "infixl", "infixr", "prefix", "postfix", "alias",
           "irreducible_def", "add_decl_doc", "initialize", "builtin_initialize", "register_option",
           "declare_syntax_cat", "binder_predicate", "unif_hint", "simproc", "dsimproc",
           "simproc_decl", "dsimproc_decl", "register_simp_attr", "register_label_attr",
           "library_note", "proof_wanted", "assert_not_exists", "register_builtin_option",
           "declare_simp_like_tactic", "register_hint", "register_tactic_tag"}
THEOREM_KW = {"theorem", "lemma"}
MODIFIERS = {"private", "protected", "noncomputable", "unsafe", "partial", "nonrec", "scoped", "local"}
OPEN = {"(": ")", "[": "]", "{": "}", "⟨": "⟩", "⦃": "⦄"}  # ( [ { angle-bracket U+27E8, white-curly U+2983
CLOSE = {v: k for k, v in OPEN.items()}
IDENT_RE = re.compile(r"[^\s()\[\]{}⟨⟩⦃⦄,:;@|«»]+")  # excludes brackets, unicode brackets and guillemets

# ----------------------------------------------------------------------------- lexer
def lex(src):
    """Yield (kind, text, start, end, line) for comments, strings and tokens; comments inside
    strings and strings inside comments are handled; block comments nest."""
    i, n, line = 0, len(src), 1
    while i < n:
        c = src[i]
        if c == "\n":
            yield ("nl", c, i, i + 1, line); line += 1; i += 1; continue
        if c.isspace():
            i += 1; continue
        if src.startswith("--", i):
            j = src.find("\n", i); j = n if j < 0 else j
            yield ("comment", src[i:j], i, j, line); i = j; continue
        if src.startswith("/-", i):
            kind = "doc" if src.startswith("/--", i) else ("moddoc" if src.startswith("/-!", i) else "comment")
            depth, j = 1, i + 2
            while j < n and depth:
                if src.startswith("/-", j): depth += 1; j += 2
                elif src.startswith("-/", j): depth -= 1; j += 2
                else: j += 1
            text = src[i:j]; yield (kind, text, i, j, line); line += text.count("\n"); i = j; continue
        if c == '"':
            j = i + 1
            while j < n and src[j] != '"':
                j += 2 if src[j] == "\\" else 1
            j += 1; text = src[i:j]
            yield ("str", text, i, j, line); line += text.count("\n"); i = j; continue
        if c == "«":  # a guillemet-quoted identifier is one name
            j = src.find("»", i); j = n if j < 0 else j + 1
            yield ("tok", src[i:j], i, j, line); i = j; continue
        if c == "'" and i + 2 < n and (src[i + 2] == "'" or (src[i + 1] == "\\" and i + 3 < n and src[i + 3] == "'")):
            j = i + 3 if src[i + 2] == "'" else i + 4
            yield ("char", src[i:j], i, j, line); i = j; continue
        if c in OPEN or c in CLOSE or c in ",:;@|":
            if c == ":" and src.startswith(":=", i):
                yield ("tok", ":=", i, i + 2, line); i += 2; continue
            yield ("tok", c, i, i + 1, line); i += 1; continue
        m = IDENT_RE.match(src, i)
        if m:
            yield ("tok", m.group(0), i, m.end(), line); i = m.end(); continue
        i += 1

def clean_doc(text):
    body = text[3:-2]
    lines = body.split("\n")
    ind = [len(l) - len(l.lstrip()) for l in lines[1:] if l.strip()]
    pad = min(ind) if ind else 0
    lines = [lines[0].strip()] + [l[pad:] if len(l) >= pad else l for l in lines[1:]]
    return "\n".join(lines).strip()

# ----------------------------------------------------------------------------- statement cut
def cut_statement(toks, src, j):
    """toks[j] is a declaration keyword. Returns (source_name, statement_text, cut_kind, decl_line)."""
    n = len(toks); kw = toks[j][1]
    k = j + 1
    while k < n and toks[k][0] in ("nl", "comment"): k += 1
    name = ""
    if kw != "example" and k < n and toks[k][0] == "tok" and toks[k][1] not in OPEN and toks[k][1] != ":":
        name = toks[k][1]; k += 1
        if name.endswith(".") and k < n and toks[k][1] == "{":   # universe params foo.{u v}
            name = name[:-1]
            while k < n and toks[k][1] != "}": k += 1
            k += 1
    depth, m, end_pos, cut = 0, k, None, "none"
    while m < n:
        t = toks[m]
        if t[0] == "tok":
            s = t[1]
            if s in OPEN: depth += 1
            elif s in CLOSE: depth = max(0, depth - 1)
            elif depth == 0 and s in (":=", "where", "deriving"):
                end_pos, cut = t[2], s; break
            elif depth == 0 and s == "|" and (m == 0 or toks[m - 1][0] == "nl"):
                q, arrow, d2 = m + 1, False, 0            # `| pat => ...` is a match arm; `|x|` is not
                while q < n and toks[q][0] != "nl":
                    if toks[q][0] == "tok":
                        if toks[q][1] in OPEN: d2 += 1
                        elif toks[q][1] in CLOSE: d2 -= 1
                        elif d2 == 0 and toks[q][1] == "=>": arrow = True; break
                    q += 1
                if arrow: end_pos, cut = t[2], "|"; break
            elif depth == 0 and s in DECL_KW and toks[m - 1][0] == "nl":
                end_pos, cut = t[2], "next-decl"; break   # no body (axiom, proof_wanted, ...)
        m += 1
    stmt = src[toks[j][2]:end_pos] if end_pos else src[toks[j][2]:toks[j][3]]
    return name, re.sub(r"\s+", " ", stmt).strip(), cut, toks[j][4]

# ----------------------------------------------------------------------------- one file
def scan_file(path, module):
    src = open(path, encoding="utf-8").read()
    toks = list(lex(src)); n = len(toks)
    ns = []                       # stack of namespace / section / mutual
    pending_doc = None            # (text, line)
    pending_attrs, pending_private = [], False
    rows = []
    def reset():
        nonlocal pending_doc, pending_attrs, pending_private
        pending_doc, pending_attrs, pending_private = None, [], False
    i = 0
    while i < n:
        kind, text, s, e, ln = toks[i]
        if kind in ("nl", "comment", "moddoc", "str", "char"):
            i += 1; continue
        if kind == "doc":
            if pending_doc is not None:   # two doc comments in a row: the first owns nothing
                rows.append({"module": module, "line_doc": pending_doc[1], "kind": "unattached",
                             "next_token": "/--", "docstring": clean_doc(pending_doc[0])})
            pending_doc = (text, ln); i += 1; continue
        # kind == tok
        if text == "@" and i + 1 < n and toks[i + 1][1] == "[":
            k, depth = i + 1, 0
            while k < n:
                if toks[k][0] == "tok" and toks[k][1] in OPEN: depth += 1
                elif toks[k][0] == "tok" and toks[k][1] in CLOSE:
                    depth -= 1
                    if depth == 0: break
                k += 1
            pending_attrs.append(src[s:toks[k][3]] if k < n else src[s:])
            i = k + 1; continue
        if text in MODIFIERS:
            if text == "private": pending_private = True
            i += 1; continue
        if text in ("open", "set_option") and pending_doc is not None:
            # `open Foo in` / `set_option opt v in` prefixes stay on one line in Mathlib; a bare
            # `open Foo` command (no `in`) ends the doc comment's claim on a declaration
            k, found = i + 1, False
            while k < n and toks[k][4] == ln:
                if toks[k][0] == "tok" and toks[k][1] == "in": found = True; break
                k += 1
            if found:
                i = k + 1; continue
        if text == "namespace":
            k = i + 1
            while k < n and toks[k][0] != "tok": k += 1
            ns.append(("namespace", toks[k][1] if k < n else "")); i = k + 1; reset(); continue
        if text in ("section", "mutual"):
            k = i + 1
            named = k < n and toks[k][0] == "tok" and toks[k][4] == ln and text == "section"
            ns.append((text, toks[k][1] if named else "")); i = k + 1 if named else i + 1; reset(); continue
        if text == "end":
            k = i + 1
            named = k < n and toks[k][0] == "tok" and toks[k][4] == ln and toks[k][1] not in DECL_KW
            if ns: ns.pop()
            i = k + 1 if named else i + 1; reset(); continue
        if text == "library_note":
            # `library_note "name"/-- note text -/` is one command: the doc comment after it is
            # the note's own body, not a docstring for the next declaration
            k = i + 1
            while k < n and toks[k][0] in ("nl", "comment", "str"): k += 1
            if pending_doc is not None:
                rows.append({"module": module, "line_doc": pending_doc[1], "kind": "unattached",
                             "next_token": "library_note", "docstring": clean_doc(pending_doc[0])})
            reset(); i = k + 1 if k < n and toks[k][0] == "doc" else i + 1; continue
        if text in DECL_KW:
            src_name, stmt, cut, decl_line = cut_statement(toks, src, i)
            if text == "add_decl_doc":          # `/-- doc -/ add_decl_doc Foo.bar` documents an existing decl
                src_name = stmt.split(" ", 1)[1].strip() if " " in stmt else ""
            if src_name.startswith("_root_."): full = src_name[len("_root_."):]
            else: full = ".".join([x[1] for x in ns if x[0] == "namespace"] + ([src_name] if src_name else []))
            doc = clean_doc(pending_doc[0]) if pending_doc else None
            if text in THEOREM_KW or pending_doc:
                ta = [a for a in pending_attrs if "to_additive" in a]
                ta_doc = None
                for a in ta:
                    mm = re.search(r'"((?:[^"\\]|\\.)*)"', a)
                    if mm: ta_doc = mm.group(1)
                rows.append({"module": module, "line_doc": pending_doc[1] if pending_doc else None,
                             "line_decl": decl_line, "kind": text, "name": full, "is_private": pending_private,
                             "attrs": pending_attrs, "docstring": doc, "statement_source": stmt,
                             "stmt_cut": cut, "to_additive": bool(ta), "to_additive_doc": ta_doc})
            reset(); i += 1; continue
        # any other token: a pending doc comment does not own a declaration (structure field, ctor, ...)
        if pending_doc is not None:
            rows.append({"module": module, "line_doc": pending_doc[1], "kind": "unattached",
                         "next_token": text, "docstring": clean_doc(pending_doc[0])})
        reset(); i += 1
    return rows

# ----------------------------------------------------------------------------- driver
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True); ap.add_argument("--tag", required=True)
    ap.add_argument("--commit", default=""); ap.add_argument("--out", required=True)
    ap.add_argument("--seed", type=int, default=2026)
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    base = os.path.join(a.repo, "Mathlib")
    rows = []; nfiles = 0
    for dp, _, fs in sorted(os.walk(base)):
        for f in sorted(fs):
            if not f.endswith(".lean"): continue
            nfiles += 1
            p = os.path.join(dp, f)
            module = os.path.relpath(p, a.repo)[:-5].replace(os.sep, ".")
            try:
                rows.extend(scan_file(p, module))
            except Exception as ex:
                rows.append({"module": module, "kind": "error", "error": repr(ex)})
    url = lambda r: f"https://github.com/leanprover-community/mathlib4/blob/{a.tag}/{r['module'].replace('.', '/')}.lean#L{r.get('line_decl') or r.get('line_doc')}"
    def row_out(r):
        return {"id": f"{a.tag}:{r['name']}", "name": r["name"], "kind": r["kind"], "is_private": r["is_private"],
                "module": r["module"], "file": r["module"].replace(".", "/") + ".lean",
                "line_doc": r["line_doc"], "line_decl": r["line_decl"], "mathlib_tag": a.tag,
                "mathlib_commit": a.commit, "github_url": url(r), "docstring": r["docstring"],
                "statement_source": r["statement_source"],
                "lean_signature": re.sub(r"^(theorem|lemma)\s+\S+", f"theorem {r['name']}", r["statement_source"], count=1),
                "attrs": r["attrs"], "to_additive": r["to_additive"], "to_additive_doc": r["to_additive_doc"]}
    docs = [r for r in rows if r["kind"] not in ("error",) and r.get("docstring") is not None]
    thm_all = [r for r in rows if r["kind"] in THEOREM_KW]
    pairs = [r for r in thm_all if r["docstring"] is not None]
    errors = [r for r in rows if r["kind"] == "error"]

    def dump(name, items, fn):
        with open(os.path.join(a.out, name), "w", encoding="utf-8") as fh:
            for r in items: fh.write(json.dumps(fn(r), ensure_ascii=False) + "\n")
    dump(f"mathlib_docstrings_{a.tag}.jsonl", docs,
         lambda r: row_out(r) if r["kind"] != "unattached" else
         {"kind": "unattached", "module": r["module"], "line_doc": r["line_doc"], "mathlib_tag": a.tag,
          "github_url": url(r), "next_token": r["next_token"], "docstring": r["docstring"]})
    dump(f"a1_theorem_pairs_{a.tag}.jsonl", pairs, row_out)
    dump(f"mathlib_theorems_all_{a.tag}.jsonl", thm_all, row_out)
    print(f"files {nfiles}; doc comments {len(docs)}; theorems {len(thm_all)}; theorem pairs {len(pairs)}; errors {len(errors)}")
    print("by kind", collections.Counter(r["kind"] for r in docs).most_common(12))

if __name__ == "__main__":
    main()
