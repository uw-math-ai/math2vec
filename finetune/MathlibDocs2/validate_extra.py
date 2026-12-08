"""Validate an EXTRA file with the trainer's own record parser (extract_record), copied out of
finetune/train_qwen_mnrl_multiview_v3_tg.py by AST so torch is not needed.
Usage: python3 -I validate_extra.py <trainer.py> <extra.jsonl> [...]"""
import ast, collections, dataclasses, hashlib, json, re, sys
from typing import Dict, List, Optional
src = open(sys.argv[1], encoding="utf-8").read()
tree = ast.parse(src)
want = {"safe_str", "join_if_list", "extract_record", "ConceptRecord"}
ns = {"Optional": Optional, "List": List, "Dict": Dict, "dataclass": dataclasses.dataclass,
      "field": dataclasses.field, "dataclasses": dataclasses, "re": re}
for node in tree.body:
    if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and node.name in want:
        exec(compile(ast.Module([node], []), "trainer", "exec"), ns)
missing = want - set(ns)
assert not missing, f"trainer functions not found: {missing}"
for path in sys.argv[2:]:
    bad = collections.Counter(); ids = collections.Counter(); n = 0; nl_views = 0
    for line in open(path, encoding="utf-8"):
        row = json.loads(line); n += 1
        ids[row.get("concept_id")] += 1
        rec = ns["extract_record"](row)
        if rec is None: bad["extract_record returned None"] += 1; continue
        nl_views += len(rec.nl_views)
        if not rec.lean_views: bad["no Lean view"] += 1
        if not re.fullmatch(r"Mathlib(\.[^.\s]+)+", rec.module_name or ""): bad["module_name not dotted Mathlib"] += 1
    dup = sum(1 for v in ids.values() if v > 1)
    sha = hashlib.sha256(open(path, "rb").read()).hexdigest()
    print(f"{path}: rows {n}, parsed {n - sum(bad.values())}, English views seen by trainer {nl_views}, "
          f"duplicate concept_ids {dup}, problems {dict(bad) or 'none'}\n  sha256 {sha}")
    print("  RESULT:", "PASS" if not bad and not dup else "FAIL")
