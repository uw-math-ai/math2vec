# Shared settings for every step. Edit here, nowhere else.
# Sourced by 01_setup_login.sh, 02_bench.slurm, 03_collect.sh.

USER_SCR=/gpfs/scrubbed/${USER:-$(whoami)}
REPO=$USER_SCR/math2vec                       # repo root the mv3 training ran from
BENCH=$REPO/bench_mv3                         # this folder, once copied up
PROJ=/gpfs/projects/mathai/math2vec           # shared lab folder

ENV_FT=$USER_SCR/conda-envs/mathlib-ft        # env used for training (MELD, FrenzyMath)
ENV_MIRB=$PROJ/envs/math2vec                  # env with Leo's MIRB/mteb fork installed
HF_HOME_DIR=$USER_SCR/hf_cache                # same cache the training job used

TRAINER=$REPO/finetune/train_qwen_mnrl_multiview_v3_tg.py
MELD_PAIRS=$PROJ/adversarial_theorem_pairs_2.json
MELD_DISTRACTORS=$PROJ/distractors_all.json
MIRB_DIR=$PROJ/mirb
# The three tasks that already have stored results for other models.
# Add more (comma-separated) from mirb/MIRB_tasks.md if you want the full suite.
MIRB_TASKS=MathlibRetrieval,LeanPremiseRetrieval,MODupRetrieval

TRAIN_JSONLS="$REPO/finetune/data/MathlibViews.jsonl $REPO/finetune/data/FineLeanCorpus.v3.jsonl"

OUT=$BENCH/results
SRC=$BENCH/_src
SETUP_OUT=$BENCH/setup_out

SLURM_ACCOUNT=mathai
SLURM_PARTITION=gpu-h200

# Gemma-judged retrieval: vjasti3's gemma-4-31B faithfulness scores (0-3) on Mathlib
# theorem pairs. lib/gemma_eval.py scores each model on the >=1 / >=2 / =3 slices.
GEMMA_DIR=/gpfs/projects/mathai/vjasti3/tillicum_bundle
GEMMA_SOURCE=$GEMMA_DIR/theorems_prefiltered.jsonl
GEMMA_JUDGED=$GEMMA_DIR/out/judged_gemma-4-31B-it_theorems_prefiltered.jsonl
# Optional override: any command, with {MODEL} and {OUT} substituted.
GEMMA_CMD=""
