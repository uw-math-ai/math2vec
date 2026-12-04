# Experiment: which half of Mathlib's documentation teaches cross-dialect retrieval?

**Status:** both arms complete. Run 2026-12-03 on Tillicum (UW Hyak).
**Jobs:** `558955` (Arm 1), `558956` (Arm 2) — both `COMPLETED`, exit 0. Baseline
`486429` reused, not retrained.
**Headline:** Arm 1 raises MELD Recall@1 from **46.3 → 54.4** (+8.15 pts,
McNemar p = 0.0005, 95% CI [+3.70, +12.59]). Arm 2 moves it **−0.37 pts**
(p = 1.0000). The two arms differ by exactly the **25,459 definition
docstrings**, so those are the active ingredient; the 4,433 "Main results"
summary bullets contribute nothing to R@1. See §9.5 and §9.9.

---

## 1. The question

`experiments/MathLibDocstrings/README.md` established that Mathlib's
human-written theorem docstrings teach the model a *query register* the base
FrenzyMath data does not cover: +0.0769 Recall@1 on docstring-style queries, and
— measured later, on MELD — +7.0 points of Recall@1 (§9.4).

MathlibDocs2 asks the obvious follow-up:

> Mathlib ships two more kinds of its own documentation — docstrings on
> **definitions** (not theorems), and the bulleted **"Main results"** summaries
> at the top of each module. Do either of them help, and which one?

A single combined arm could only answer "yes" or "no". Two arms that differ by
one source answer *which*, which is the only answer that tells us what to build
next. That is the whole reason this experiment has two arms.

## 2. The data

`dataset/MathlibDocs2/README.md` is the dataset card; this is the short version.
Same Mathlib checkout as A1 (**v4.19.0**, commit `c44e0c8e`), same extractor,
same Apache 2.0 licence. **No LLM wrote or paired any row.**

| Source | What one row is | Kept |
|---|---|---|
| **Definition docstrings** | the `/-- … -/` comment above a `def`, `abbrev`, `structure`, `class`, `inductive` or `irreducible_def` | **25,459** |
| **"Main results" summaries** | one bullet from a module docstring's *Main results / statements / definitions* section, naming a declaration in backticks | **4,433** |

**29,892 new English descriptions.** 30,911 definition docstrings and 7,828
bullets were extracted; the rest were dropped by the two cleaning layers
(`dataset/MathlibDocs2/build_stats.json` has every drop reason and count, and
`dropped/` keeps the dropped rows for audit).

The definitions are **new concepts**: the base data holds theorems only. This
matters for how the results read — see §8.

## 3. The three models

| Model | RUN | EXTRA file | Trains on |
|---|---|---|---|
| **Baseline** | `mv3_qwen8b_a1_ep2` | `MathLibDocstrings_v4.19.0.jsonl` | FrenzyMath + A1 |
| **Arm 1** | `mv3_qwen8b_docs2_ep2` | `extra_arm1_a1_defs_summaries.jsonl` | FrenzyMath + A1 + **definitions** + summaries |
| **Arm 2** | `mv3_qwen8b_docs2sum_ep2` | `extra_arm2_a1_summaries.jsonl` | FrenzyMath + A1 + summaries |

All three start from stock `Qwen/Qwen3-Embedding-8B`, use the identical recipe
(2 epochs, `dev_frac 0.1`, seed 42, `--wrap_query`, no `--wrap_doc`), and share
a byte-identical dev set. **Arm 1 minus Arm 2 = the definition docstrings.**

The baseline is job `486429` from the A1 experiment, **reused rather than
retrained**: identical trainer, identical recipe, identical seed and identical
EXTRA file (sha256 `da823e14…`), so retraining it would have burned 7.12
GPU-hours to reproduce a checkpoint we already had on scratch.

## 4. What actually entered training

`--extra_train_jsonl` is applied **after** the module-level train/dev split, by
`add_extra_train_records`. Per record:

- `concept_id` is a dev target → dropped (dev-target leak)
- `module_name` is a dev module → dropped (module-level leak)
- `concept_id` already in train → its English views are appended to that concept
- otherwise → new **training-only** concept

So the dev set and the eval corpus are byte-identical across all three runs, and
nothing new is ever retrievable at eval time. The A1 records are carried over
unchanged in both arm files; 774 of them gain one summary bullet as an extra
English view in `views.nl_rephrasings`, a list the trainer already reads into
training views (and never into `views_by_name`, which is what eval uses).

## 5. Why the comparison is valid

- **One dataset apart.** Arm 1 and Arm 2 differ only in the EXTRA file. Nothing
  else — not the model, recipe, seed, split, epochs or eval — differs.
- **Identical dev set, verified not assumed.** §9.2.
- **Paired statistics.** Every MELD comparison is McNemar exact (two-sided) on
  the discordant queries plus a paired bootstrap CI (10,000 reps, seed 42) on
  the same 270 queries, so query difficulty cancels.
- **Deterministic eval.** All three models report the same stock-model baseline
  (0.7517 R@1) on the main benchmark, and re-scoring A1 on MELD two days after
  its first scoring reproduced **all 270 per-query ranks bit-exactly**.

## 6. What we verified before spending GPU time

`finetune/MathlibDocs2/preflight.py`, on a login node, CPU only:

**(a) Register.** The new English is a genuinely different dialect from the base
NL, which is the whole premise:

| | n | LaTeX | "i.e." | median words |
|---|---|---|---|---|
| base `nl_informal` | 133,621 | 99.1% | 30.6% | 46 |
| Arm 1 new rows | 29,118 | 0.6% | 1.2% | 16 |
| Arm 2 new rows | 3,659 | 0.8% | 1.5% | 14 |

**(b) Overlap.** Of the 29,118 new English strings, **0 (0.00%)** are identical
(after normalisation) to any base English string anywhere. On the 696 concepts
that do overlap the base data, `overlap_text.py` finds 0 byte-identical and 0
near-duplicates; median best-match similarity **0.134**. The new text is not a
reworded copy of text the model already has.

**(c) Both arm files pass the trainer's own parser.** `validate_extra.py` lifts
`extract_record` out of the trainer by AST (so no torch needed) and confirms
every row parses, carries a Lean view and a dotted `Mathlib.*` module name, with
unique `concept_id`s. Checksums in `dataset/MathlibDocs2/SHA256SUMS` all match.

**(d) MIRB is not a held-out benchmark for any Math2Vec model — report, do not
filter.** The experiment brief assumed `hcju/leansearch_bench` was a held-out
query set to filter the arms against. It is not: it is a 126,208-row corpus over
all of Mathlib. **57.4% of the base FrenzyMath training concepts are already in
it**, as are 56.3% of A1's. Filtering the arms would have dropped ~487 rows from
one side of a controlled comparison while leaving 10,550 equivalent rows in the
baseline — and would not have made MIRB clean anyway. `preflight.py` therefore
reports this and does **not** filter (`--filter_mirb` is an explicit opt-in).

> **Action for the team, wider than this experiment:** MIRB numbers should not be
> quoted as held-out for the released Math2Vec model either. This is a property
> of the base training data, not of MathlibDocs2.

## 7. How the models are evaluated

| Eval | What it asks | Register |
|---|---|---|
| **MELD** (`uw-math-ai/MELD-dataset`) | given one subfield's phrasing of a fact, retrieve another subfield's phrasing of the same fact | cross-subfield prose — **matches what the new data adds** |
| **Main benchmark** (in-trainer) | NL → Lean signature on the 15,287 dev concepts | base verbose LaTeX |
| **Docstring eval** | docstring-style queries on the 1,497 A1 records whose theorems landed in dev | A1 docstrings |

MELD is 270 hand-curated positive pairs (9 domains × 30) plus 541 adversarial
distractors = an 811-candidate corpus. Query = `entry_1.statement`, gold = that
pair's own `entry_2`. Eight configs are scored (wrap × corpus × direction); the
primary is **`wrap=instruct|corpus=full|direction=fwd`**, which matches how the
models were trained.

## 8. How to interpret the result

- **The main benchmark cannot see the definitions at all.** They are new
  concepts, absent from the dev corpus. A small drop there is the cost of the
  trade, not a failure — the same blind spot that made A1 look like a −0.8
  regression while it was worth +7.0 on MELD.
- **The docstring eval cannot see them either.** It uses A1's docstrings, which
  both arms inherit unchanged.
- **MELD carries the verdict.** It is the only eval here whose register matches
  what was added.
- **Arm 1 vs Arm 2 is the informative contrast**, not either arm vs the baseline.

## 9. Results

Both arms completed with exit code 0, no OOM, no errors. Generated with
`finetune/MathlibDocs2/collect_all.sh`.

### 9.1 Run details

| | Baseline (reused) | Arm 1 | Arm 2 |
|---|---|---|---|
| Slurm job | 486429 | 558955 | 558956 |
| Wall time | 07:06:59 | 07:49:48 | 07:15:44 |
| GPU-hours | 7.12 *(not re-spent)* | 7.83 | 7.26 |
| Base train concepts | 118,334 | 118,334 | 118,334 |
| Dev concepts | 15,287 | 15,287 | 15,287 |

The arms ran concurrently, both starting 03:09:06, so the pair took 7.8 h of
wall clock. Arm 1's pre-registered estimate was 8.5 GPU-hours; the actual 7.83
is 8% under.

**Deviation from the runbook:** the smoke test (step 4) was **skipped** to get
both arms into the overnight queue. The risk it covers — a malformed EXTRA file
that the trainer rejects after the model loads — had already been closed by
`validate_extra.py`, which runs the trainer's own `extract_record` over every
row of both files (§6c). The `[extra]` counts in §9.3 confirm after the fact
that both files were read exactly as expected.

### 9.2 Dev-set identity check — PASSED

| Run | concepts_total | train | dev | n_dev_used | corpus_size |
|---|---|---|---|---|---|
| Baseline | 133,621 | 118,334 | 15,287 | 15,287 | 133,621 |
| Arm 1 | 133,621 | 118,334 | 15,287 | 15,287 | 133,621 |
| Arm 2 | 133,621 | 118,334 | 15,287 | 15,287 | 133,621 |

Identical on every column, so the three models are comparable. This is the one
result worth checking before believing any delta below.

### 9.3 How much of each EXTRA file was actually used

| Count | Baseline | Arm 1 | Arm 2 |
|---|---|---|---|
| Read from the EXTRA file | 18,747 | 45,267 | 22,381 |
| Dropped — concept is a dev target | 1,497 | 1,593 | 1,593 |
| Dropped — module is a dev module | 399 | 2,921 | 751 |
| Merged into an existing train concept | 13,004 | 13,604 | 13,604 |
| &nbsp;&nbsp;English views appended by those merges | 13,004 | 14,166 | 14,166 |
| Added as new training-only concepts | 3,847 | 27,149 | 6,433 |
| **Kept** | 16,851 (89.9%) | **40,753 (90.0%)** | **20,037 (89.5%)** |

Arm 1 trains on **20,716 more concepts than Arm 2** (27,149 − 6,433), which is
the definition docstrings minus those lost to the dev-module filter. Arm 1 loses
more to that filter (2,921 vs 751) because definitions cluster in the same
modules as the theorems about them.

### 9.4 PRIMARY RESULT — MELD, `wrap=instruct|corpus=full|direction=fwd`

R@k in percent, n = 270. Higher R@k/MRR is better; **lower** mean rank is better.

| Model | R@1 | R@5 | R@10 | MRR | mean rank |
|---|---|---|---|---|---|
| Stock Qwen3-Embedding-8B (control) | 24.4 | 55.9 | 74.8 | 0.4000 | 10.30 |
| FT: FrenzyMath only | 39.3 | 77.0 | 89.6 | 0.5630 | 5.54 |
| FT: FrenzyMath + A1 (**baseline**) | 46.3 | 84.1 | 91.1 | 0.6227 | 4.34 |
| **FT: + MathlibDocs2 Arm 1** | **54.4** | **84.8** | **92.2** | **0.6774** | 3.85 |
| FT: + MathlibDocs2 Arm 2 | 45.9 | 83.7 | 91.5 | 0.6289 | **3.75** |

Cumulative R@1 across the project: **24.4 → 39.3 → 46.3 → 54.4**. Fine-tuning
has now more than doubled stock MELD R@1, and Mathlib's own documentation
accounts for 15.1 of those 30.0 points.

> These are also the first MELD numbers recorded in this repository, including
> A1's. The A1 write-up predates the MELD evaluation and does not contain them.

### 9.5 THE DECISIVE RESULT — paired tests on the same 270 queries

Each row is *first model* vs *second model*. "1st only" counts queries the first
model alone gets at rank 1; "2nd only" the reverse. ΔR@1 is first minus second.

| Comparison (1st vs 2nd) | both @1 | 1st only | 2nd only | neither | McNemar p | ΔR@1 | 95% CI |
|---|---|---|---|---|---|---|---|
| **Arm 1 vs baseline** | 117 | **30** | 8 | 115 | **0.0005** | **+8.15** | [+3.70, +12.59] |
| **Arm 2 vs baseline** | 107 | 17 | 18 | 128 | **1.0000** | −0.37 | [−4.44, +4.07] |
| **Arm 1 vs Arm 2** | 115 | **32** | 9 | 114 | **0.0004** | **+8.52** | [+4.07, +12.96] |
| *(A1 vs FrenzyMath-only, for reference)* | 96 | 29 | 10 | 135 | 0.0034 | +7.04 | [+2.59, +11.48] |

CIs are 10,000 paired bootstrap reps, seed 42. `meld_compare.py` prints the Arm
1 vs Arm 2 row with the arms in the opposite order (−8.52, CI [−12.96, −4.07]);
it is the same test, signed the other way.

**Arm 2 is a coin flip: 17 gained, 18 lost, p = 1.0000.** Arm 1 beats it by
+8.52 points at p = 0.0004. Since the arms differ only by the definition
docstrings, the conclusion is forced: **the 25,459 definition docstrings carry
the entire effect, and the 4,433 summary bullets carry none of it.**

Mean rank is a weaker story and should not be the headline. Arm 1 vs baseline:
−0.49, CI [−1.04, −0.00] — it only just excludes zero. Arm 2 vs baseline:
−0.59, CI [−1.13, −0.15], which *does* exclude zero. So the bullets do sharpen
ranking slightly while moving no queries into rank 1.

### 9.6 The effect survives the unwrapped protocol

`wrap=plain|corpus=full|direction=fwd` — no instruction prefix on the query, the
config that comes closest to MELD's published stock numbers:

| Model | R@1 | R@5 | MRR | mean rank |
|---|---|---|---|---|
| Stock Qwen3-Embedding-8B | 18.1 | 53.3 | 0.3540 | 12.01 |
| FT: FrenzyMath only | 36.3 | 71.9 | 0.5282 | 6.73 |
| FT: + A1 (baseline) | 42.6 | 78.9 | 0.5830 | 5.29 |
| **FT: + Arm 1** | **49.6** | **83.7** | **0.6449** | 4.44 |
| FT: + Arm 2 | 44.8 | 80.4 | 0.6045 | **4.38** |

Arm 1 is **+7.0** over the baseline here. The finding is not an artefact of
query wrapping.

None of the eight configs reproduces MELD's published stock numbers (R@1 17.0,
mean rank 16.10); the closest, `plain|full|fwd`, is 1.1 points off on R@1 and
4.1 off on mean rank. The published protocol differs from all eight in corpus,
instruction or model revision. This does not affect any comparison above — all
six models were scored identically.

### 9.7 Main benchmark — NL → Lean signature (15,287 dev concepts)

Fine-tuned R@1, against the shared stock baseline of 0.7517:

| Model | R@1 | R@5 | R@10 | MRR@10 | vs baseline R@1 |
|---|---|---|---|---|---|
| Baseline (+A1) | 0.8511 | 0.9813 | 0.9920 | 0.9099 | — |
| Arm 1 | 0.8438 | 0.9840 | 0.9933 | 0.9064 | **−0.0073** |
| Arm 2 | **0.8614** | **0.9870** | **0.9952** | **0.9180** | **+0.0103** |

Arm 1 trades **0.73 points of in-register R@1 for 8.15 points of cross-dialect
R@1** — about 11:1, the same shape of trade A1 made (−0.80 for +7.04).

**Arm 2 is the best main-benchmark model the project has produced**, beating
both the baseline and the FrenzyMath-only arm. The bullets read like base-register
prose, so they sharpen in-register retrieval while doing nothing cross-dialect.
If the main benchmark were the target, Arm 2 is the model to ship.

### 9.8 Docstring eval (1,497 held-out A1 records)

| Model | docstring R@1 | base-NL R@1 |
|---|---|---|
| Baseline (+A1) | 0.6587 | 0.8490 |
| Arm 1 | 0.6627 | 0.8490 |
| Arm 2 | **0.6840** | **0.8570** |

As predicted in §8, this eval cannot see the new definitions — both arms
inherit A1's docstrings unchanged — so the movement is small and Arm 2's edge
here is the same in-register sharpening as §9.7. No paired test was run on this
eval; do not read these three rows as significant.

### 9.9 Conclusion — what MathlibDocs2 is actually for

1. **Definition docstrings are the best MELD lever found so far.** +8.15 points
   from 25,459 rows of documentation Mathlib already ships, at a cost of 7.83
   GPU-hours and 0.73 main-benchmark points.
2. **"Main results" bullets do not move R@1.** p = 1.0000, 17 gained / 18 lost.
   They are cheap and harmless, and they slightly help the main benchmark, but
   they are not the thing to scale.
3. **Why the asymmetry is plausible.** A definition docstring names *what a
   concept is* in prose, across every subfield that uses it — which is exactly
   the capability MELD tests. A "Main results" bullet restates a theorem the
   base data already states, in the base data's own register.
4. **The next dataset should chase concept-level prose, not theorem summaries.**
   §12 lists candidates.

## 10. Caveats and open questions

- **One seed, one run per arm.** The paired tests control for query difficulty,
  not for run-to-run variance. No replicates were run. The +8.52 Arm 1 vs Arm 2
  gap is large enough that seed noise is an unlikely explanation; the −0.37 Arm 2
  result is not a demonstration that bullets are useless, only that this run
  found no effect.
- **Per-domain MELD numbers are noise.** 30 queries per domain, so one R@1 point
  is 0.3 queries. Arm 1's "+33.3 in algebra" is 10 queries. `collect_all.sh`
  prints them; do not quote them.
- **Mean rank is borderline for Arm 1.** CI [−1.04, −0.00]. Lean on R@1.
- **MELD is 270 queries.** One R@1 point is 2.7 queries. The CI and the McNemar
  p are the result; the headline delta is a summary of them.
- **MIRB is contaminated for the whole project** (§6d), not just for these arms.
- **Truncation is not a factor**: 1 of 1,081 MELD texts (0.09%) exceeded the
  128-token eval length.
- **The definitions are unmeasured outside MELD.** No eval in this repo retrieves
  definitions by their own docstrings. Building one is next step 1 in §12.

## 11. Reproducing this run

Full step-by-step is `finetune/MathlibDocs2/RUNBOOK.md`. In brief, from a
Tillicum login node:

```bash
mkdir -p /gpfs/scrubbed/$USER/mathlib-ft && cd /gpfs/scrubbed/$USER/mathlib-ft
git -C repo fetch origin && git -C repo checkout mathlibdocs2-experiment
cp repo/dataset/MathlibDocs2/extra_arm*.jsonl data/
cp repo/dataset/MathLibDocstrings/MathLibDocstrings_v4.19.0.jsonl data/
sha256sum -c repo/dataset/MathlibDocs2/SHA256SUMS

python3 -I repo/finetune/MathlibDocs2/validate_extra.py \
  train_qwen_mnrl_multiview_v3_tg.py data/extra_arm1_a1_defs_summaries.jsonl \
  data/extra_arm2_a1_summaries.jsonl           # both must say PASS
python repo/finetune/MathlibDocs2/preflight.py 2>&1 | tee logs/preflight.log

# run.slurm is shared with the A1 experiment and fails if conda is active in the
# submitting shell -- clear it first (see finetune/MathlibDocs2/README.md).
unset CONDA_PREFIX CONDA_DEFAULT_ENV CONDA_SHLVL CONDA_PROMPT_MODIFIER \
      CONDA_EXE CONDA_PYTHON_EXE _CE_CONDA _CE_M

# Arm 1 gets a longer wall clock than run.slurm's own 12 h default, because its
# estimate (8.5 h) left too little headroom. Arm 2 takes the default.
sbatch --time=14:00:00 --export=ALL,RUN=mv3_qwen8b_docs2_ep2,EXTRA=data/extra_arm1_a1_defs_summaries.jsonl run.slurm
sbatch --export=ALL,RUN=mv3_qwen8b_docs2sum_ep2,EXTRA=data/extra_arm2_a1_summaries.jsonl run.slurm
```

Then, once both show `COMPLETED`:

```bash
sbatch --export=ALL,MODELS="stock_qwen8b=Qwen/Qwen3-Embedding-8B paper=checkpoints/mv3_qwen8b_paper_ep2 a1=checkpoints/mv3_qwen8b_a1_ep2 docs2_arm1=checkpoints/mv3_qwen8b_docs2_ep2 docs2_arm2=checkpoints/mv3_qwen8b_docs2sum_ep2" \
  meld_eval.slurm
sbatch docs2_docstring_eval.slurm
bash repo/finetune/MathlibDocs2/collect_all.sh 2>&1 | tee logs/collect_all.log
```

**Cost.** GPU-hours at ~$0.90 each:

| Step | GPU-h | Cost |
|---|---|---|
| Arm 1 training (558955) | 7.83 | ~$7.05 |
| Arm 2 training (558956) | 7.26 | ~$6.53 |
| MELD, 6 models (560243) | 0.03 | ~$0.03 |
| Docstring eval, 3 models (560244) | 2.91 | ~$2.62 |
| **Total** | **18.03** | **~$16.23** |

Against a pre-registered estimate of 17.8 GPU-hours / ~$16. Reusing the baseline
saved a further 7.12 GPU-hours (~$6.41). The docstring eval cost roughly double
its 1.5-hour estimate — three 8B models over a ~133k-document corpus.
(`collect_all.sh` reports 18.06 for its `sacct` window, which also picks up the
two A1-era MELD jobs, 547228 and the failed 544761.)

Scratch (`/gpfs/scrubbed`) is **not backed up** and is purged after 60 days.
Weights are not archived — `checkpoints/` is 1.5 TB — so metrics, logs and
results are copied to the project folder by step 9 of the runbook. If the arms
are needed again after a purge they must be retrained (~15 GPU-h, ~$14).

## 12. Suggested next steps

1. **Build a definition-retrieval eval.** Nothing here measures what Arm 1
   improved most directly. Hold out ~1,500 definition docstrings the way the A1
   docstring eval holds out theorem docstrings.
2. **Scale concept-level prose, not summaries.** Candidates in Mathlib: the
   prose bodies of module docstrings (not just the bullet lists), `/-! … -/`
   section comments, and `Mathlib/Docs`-style overview files.
3. **Confirm with a second seed.** One run per arm is the weakest part of this
   result. A replicate of Arm 1 at a different seed would cost ~7.8 GPU-h.
4. **Decide what to ship.** Arm 1 for cross-dialect retrieval, Arm 2 for the
   main benchmark. These are different models and the choice is a product
   decision, not an experimental one.
5. **Tell the team about MIRB** (§6d) before it appears in a paper.

## 13. Files

| File | Purpose |
|---|---|
| `experiments/MathlibDocs2/README.md` | this document |
| `dataset/MathlibDocs2/README.md` | dataset card: sources, schema, cleaning, guards |
| `dataset/MathlibDocs2/SHA256SUMS`, `build_stats.json` | checksums; every count and drop reason |
| `dataset/MathlibDocs2/dropped/` | the dropped rows, kept for audit |
| `dataset/MathlibDocs2/manual_check_sample_200.csv` | 200-row sample for human spot-checking |
| `finetune/MathlibDocs2/README.md` | operational how-to |
| `finetune/MathlibDocs2/RUNBOOK.md` | 9-step copy-paste runbook |
| `finetune/MathlibDocs2/build_mathlibdocs2.py`, `extract_a1.py` | the extractor and the A1 re-extraction |
| `finetune/MathlibDocs2/validate_extra.py` | runs the trainer's own `extract_record` over an EXTRA file |
| `finetune/MathlibDocs2/preflight.py` | register, overlap and MIRB checks (§6) |
| `finetune/MathlibDocs2/smoke.slurm` | debug-QOS sanity check, `EXTRA` parameterised |
| `finetune/MathlibDocs2/docs2_docstring_eval.slurm` | docstring eval over all three models in one job |
| `finetune/MathlibDocs2/collect_all.sh` | assembles every table in §9 in one command |
| `finetune/MathLibDocstrings/run.slurm` | the trainer job, shared with the A1 experiment |
| `finetune/MathLibDocstrings/meld_eval.slurm`, `meld_eval.py`, `meld_compare.py` | MELD scoring and the paired tests |
