# Docs-only — operational overview

Stock `Qwen/Qwen3-Embedding-8B`, fine-tuned on the MathlibDocs2 **Arm 1 file's
English only** (A1 + definition docstrings + "Main results" bullets), with **no
FrenzyMath English in training**. The split, dev set, eval corpus, EXTRA merge
and recipe are identical to Arm 1 (`mv3_qwen8b_docs2_ep2`). The question is
whether FrenzyMath dilutes the docstring signal on MELD, and what the main
benchmark loses without it.

- **How to run it:** `RUNBOOK.md`.
- **Results and write-up:** `experiments/DocsOnly/README.md` (written once the
  run is in).

No new data. The run reads `dataset/MathlibDocs2/extra_arm1_a1_defs_summaries.jsonl`
(sha256 `83fe5e35…`) and, for the optional A1-only run,
`dataset/MathLibDocstrings/MathLibDocstrings_v4.19.0.jsonl` (sha256 `da823e14…`,
from branch `trainingdata-mathlibdocstring`).

| File | What it is |
|---|---|
| `train_qwen_mnrl_multiview_v3_tg_docsonly.py` | copy of `finetune/train_qwen_mnrl_multiview_v3_tg.py` plus `--drop_base_train` and `--build_only`; the diff is `trainer.diff` (+64/−1) |
| `trainer.diff` | `git diff --no-index` of the original trainer vs the copy |
| `run_docsonly.slurm` | `finetune/MathLibDocstrings/run.slurm` with the trainer copy, `--drop_base_train` and a conda guard |
| `preflight.sh` | login-node checks: staged files, sha256, `validate_extra.py`, `--build_only` counts, disk |
| `meld_models.sh` | per model: rescore from the checkpoint or use the archived MELD JSON; `--submit` sends one MELD job |
| `docsonly_report.py` | identity, main benchmark, MELD tables, rescore-vs-archive rank check, paired tests labelled by model name, docstring eval |
| `collect_docsonly.sh` | prints everything the summary needs in one command |

| RUN | EXTRA | Trains on |
|---|---|---|
| `mv3_qwen8b_docsonly_ep2` | `extra_arm1_a1_defs_summaries.jsonl` | A1 + defs + summaries, no FrenzyMath English |
| `mv3_qwen8b_a1only_ep2` (optional) | `MathLibDocstrings_v4.19.0.jsonl` | A1 only, no FrenzyMath English |
