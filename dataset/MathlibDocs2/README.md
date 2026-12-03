# MathlibDocs2: Mathlib definition docstrings + "Main results" summaries

The second round of Mathlib's own human-written documentation for Math2Vec (Main Task 4, Stage 4).
It extends MathLibDocstrings (A1), which raised MELD Recall@1 by 7.0 points (39.3 → 46.3, p = 0.0034),
with two more sources from the **same Mathlib checkout** (v4.19.0, commit
`c44e0c8ee63ca166450922a373c7409c5d26b00b`), the same extractor and the same Apache 2.0 licence.
No LLM wrote or paired any row.

| Source | What a row is | Kept | Links to |
|---|---|---|---|
| **Definition docstrings** | the `/-- … -/` comment above a `def`, `abbrev`, `structure`, `class`, `inductive` or `irreducible_def` | **25,459** | that definition (new concepts: the base data holds theorems only) |
| **"Main results" summaries** | one bullet from a module docstring's *Main results / statements / definitions* section, naming a declaration in backticks | **4,433** | that declaration: 2,769 definitions, 1,664 theorems |

**New English descriptions: 29,892** (25,459 + 4,433).

## Which file to train on

The trainer (`train_qwen_mnrl_multiview_v3_tg.py`) takes one `EXTRA` file, and keeps only the **first**
record of a concept_id that is new to the base data. So each arm gets one consolidated file, with A1 included
and one record per concept_id:

| File | Arm | Records | vs A1 alone | English views |
|---|---|---|---|---|
| `extra_arm1_a1_defs_summaries.jsonl` | **Arm 1**: A1 + definitions + summaries | 45,267 | **+26,520 records** | 48,639 (+29,892) |
| `extra_arm2_a1_summaries.jsonl` | **Arm 2**: A1 + summaries only | 22,381 | **+3,634 records** | 23,180 (+4,433) |
| `../MathLibDocstrings/MathLibDocstrings_v4.19.0.jsonl` | Baseline (A1, job 486429) | 18,747 | | 18,747 |

The 18,747 A1 records are carried over **unchanged**. In both arm files, 774 of them gain one summary bullet as an
extra English view, in `views.nl_rephrasings` (a list the trainer already reads). Arm 1's +26,520 new records are
25,459 definition records (2,594 of which also carry a summary bullet) plus 1,061 bullet-only records: 175 on
definitions without a kept docstring, and 886 on theorems that A1 does not cover. When those theorems are in the base
training set, the trainer appends the bullet to the base concept's English views, the same "second description"
path that 13,004 A1 rows took.

Both arm files pass the trainer's own `extract_record` (copied by AST in `finetune/MathlibDocs2/validate_extra.py`):
every row parses, has a Lean view and a dotted `Mathlib.*` module_name, and concept_ids are unique. The checksums are in
`SHA256SUMS`; A1's own checksum (`da823e14…`) is unchanged.

## Schema

```json
{"concept_id": "Dense",
 "views": {"nl_informal": "A set is dense in a topological space if every point belongs to its closure.",
           "lean_signature": "def Dense (s : Set X) : Prop",
           "nl_rephrasings": ["<a Main-results bullet, when one exists>"]},
 "hard_negatives": {"nl": [], "lean": []},
 "metadata": {"kind": "def", "module_name": "Mathlib.Topology.Defs.Basic",
              "source": "MathlibDocs2:def_docstring", "mathlib_tag": "v4.19.0",
              "mathlib_commit": "c44e0c8ee63ca166450922a373c7409c5d26b00b", "github_url": "…"}}
```

A bullet row's `source` is `MathlibDocs2:main_results_bullet`, its `module_name` is the **target declaration's**
module (so the trainer's dev-module filter applies to the right file), and `bullet_module` records where the bullet
was written.

## Cleaning (two layers, as for A1)

**Rules** (counts from `build_stats.json`; every dropped row and its reason is in `dropped/`):

| Definitions: 30,911 found → 25,459 kept | Dropped |
|---|---|
| Docstring under 40 characters (A1's floor) | 2,090 |
| In a tactic / metaprogramming / programming module (`Mathlib.Tactic`, `Lean`, `Util`, `Control`, …) | 2,076 |
| Implementation or proof note ("auxiliary", "(Impl)", "used in the proof", "allows writing", "to fix definitional equalities", …) | 789 |
| Private | 188 |
| Eval guard: a MathlibQR target or a declaration in the paper's blueprint eval | 144 |
| Deprecated | 79 |
| Metaprogramming signature (`MetaM`, `Expr`, `Syntax`, …) | 41 |
| Cross-reference / note / TODO (A1's list) | 23 |
| Malformed signature (after repairing run-on `structure`/`class` heads) | 18 |
| Duplicate concept_id | 4 |

| Summary bullets: 7,828 found → 4,433 kept | Dropped |
|---|---|
| Name not resolved: notation, ambiguous, or a bare name with no match in its own file | 990 |
| **Near-copy of the target's own docstring** (≥ 0.8 similarity): adds nothing new | 891 |
| Description under 25 characters or 4 words | 638 |
| No leading backticked name | 486 |
| Needs context ("The same, as…", "In the settings of the previous theorem", "both definitions coincide") | 121 |
| Eval guard (MathlibQR / blueprint eval) | 85 |
| Truncated (ends in ":" or "such that.") | 75 |
| Note / TODO / deprecated | 68 |
| Tactic / metaprogramming module | 23 |
| Duplicate bullet | 13 |
| Names several declarations | 3 |
| Malformed target signature | 2 |

Fragment bullets that read as a continuation ("is the …", "states that …") get the declaration's name put in front;
leading `` `OtherName`: `` prefixes from multi-name bullets are removed.

**Audit (A1's a/b/c/d/e scale, labelled by Claude, not yet by a Lean expert).** A1's rule: if c + d + e is above ~15%,
tighten the filters and resample.

| Pass | Sample | a full | b partial | c impl/context | d cross-ref | e wrong | Usable (a+b) |
|---|---|---|---|---|---|---|---|
| 1 (before the last rules) | 100 definitions | 84 | 9 | 6 | 1 | 0 | 93% |
| 1 | 100 bullets | 73 | 15 | 8 | 1 | 3 | 88% |
| 2 (after: impl-note, context, bare-name and signature fixes) | 50 + 50, new seed | 90 | 7 | 3 | 0 | 0 | **97%** |

The three "wrong" bullets in pass 1 all came from a bare name (`map`, `Ring`, `map_mul`) matched to an unrelated
declaration elsewhere; bare names now resolve only inside the bullet's own file. Pass 2's three c rows led to the final
context rule. `manual_check_sample_200.csv` (100 definitions + 100 bullets, seed 2026, blank labels) is for a
Lean-expert spot check.

## Guards

- MathlibQR's 200 targets (LeanSearch-v2 `benchmark/MathlibQR.json`) and the 3,701 Lean names in the paper's
  blueprint eval (`dataset/blueprints.json`) are excluded.
- Dev leakage is handled by the trainer as for A1: records whose concept or module is in dev are dropped after the
  split, so the dev set and eval corpus are byte-identical to the baseline's.
- MIRB's mathlib-retrieval queries (`hcju/leansearch_bench`) could not be checked from the build workspace
  (Hugging Face unreachable): check on Tillicum before training.

## Known gaps

- **No LLM pass over every row.** A1's second step ran an LLM over all 21,100 pairs; here the cleaning is rules plus
  a 300-row audit. The audit says the rules catch most bad rows (97% usable), but a full LLM pass would catch more.
- Labels are Claude's; a Lean expert should check the 200-row sheet.
- Not de-duplicated against the base data's LLM English (the base file was not reachable). Run `overlap_text.py`
  in setup, as the playbook says; definitions have no base counterpart, so this matters only for bullets.
- Definitions are new concepts: the main benchmark cannot see them. MELD, MathlibQR and the docstring eval carry the
  verdict.
- Name resolution for bullets matches full names or unique suffixes; about 1% may still point at a sibling
  declaration.

## Rebuild

```bash
git clone --depth 1 --branch v4.19.0 https://github.com/leanprover-community/mathlib4.git mathlib4
git clone --depth 1 https://github.com/frenzymath/LeanSearch-v2.git lsv2
F=finetune/MathlibDocs2
python3 -I $F/extract_a1.py --repo mathlib4 --tag v4.19.0 --commit c44e0c8ee63ca166450922a373c7409c5d26b00b --out a1out
python3 -I $F/build_mathlibdocs2.py --mathlib mathlib4 --extract a1out \
   --a1 dataset/MathLibDocstrings/MathLibDocstrings_v4.19.0.jsonl --mathlibqr lsv2/benchmark/MathlibQR.json \
   --blueprints dataset/blueprints.json --scripts $F --out dataset/MathlibDocs2
python3 -I $F/validate_extra.py finetune/train_qwen_mnrl_multiview_v3_tg.py dataset/MathlibDocs2/extra_arm*.jsonl
```

The build is deterministic: the same inputs reproduce the checksums in `SHA256SUMS`.
