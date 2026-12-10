# bench_mv3 — benchmark the mv3_full_finelean checkpoint against other models

Runs, for every model in `models.tsv` (one GPU job each):

| Benchmark | What it asks | Code |
|---|---|---|
| MELD | same fact, two subfields' phrasing: does the model match them? 270 pairs + 541 distractors | `meld-eval-a1-arms` branch, `meld_eval.py` |
| FrenzyMath | informal ↔ Lean `type` / `signature` retrieval, test queries vs train+val+test corpus | `benchmarking_MTEB_on_frenzy_math` branch |
| MIRB | out-of-distribution math retrieval (Mathlib, LeanPremise, MODup by default) | `/gpfs/projects/mathai/math2vec/mirb` |
| Gemma-judged | hook only — set `GEMMA_CMD` in `config.sh` once the script is known | — |

The in-domain dev eval (15,287 held-out concepts) already ran inside training
and is read from each checkpoint's `metrics.json`.

## Steps (from `/gpfs/scrubbed/$USER/math2vec`)

```bash
bash bench_mv3/01_setup_login.sh     # login node: code, models, dataset, overlap check, Gemma search
bash bench_mv3/02_submit.sh          # one GPU job per model (~2-6 h each on an H200)
bash bench_mv3/03_collect.sh         # after all jobs finish -> bench_mv3/results_all.json
```

Or all of it as one job (re-submit if it hits the time limit; finished models are skipped):

```bash
sbatch bench_mv3/run_all.slurm
# interactive instead:
salloc --account=mathai --partition=gpu-h200 --gpus=1 --cpus-per-task=8 --mem=128G --time=24:00:00
bash bench_mv3/run_all.slurm
```

Then copy `results_all.json` back to the laptop.

Per-model logs: `bench_mv3/results/<label>/*.log`; Slurm logs: `bench_mv3/results/logs/`.
To re-run one benchmark, delete its folder under `results/<label>/` and resubmit.

## Continue-training on the easy negatives

Pull on the cluster, then from `/gpfs/scrubbed/$USER/math2vec`:

```bash
HF_HOME=/gpfs/scrubbed/$USER/hf_cache /gpfs/scrubbed/$USER/conda-envs/mathlib-ft/bin/python finetune/build_easy_negative_mix.py   # login node
sbatch bench_mv3/train_easy_negatives.slurm     # array of 2: MathLeap-Qwen-8B, MathLeap-Octen-8B
```

The mix is 500 easy-negative anchors plus 4500 FineLeanCorpus positives with the same difficulty distribution
(levels 3-6), shuffled. Only the mix is trained on: 1000 steps (2 epochs).
Models are saved to `finetune/checkpoints/<model>_easyneg_<jobid>`.

## Continue-training the MathLeap models on FineLeanCorpus

```bash
bash bench_mv3/submit_mathleap_finelean.sh          # 2 training jobs (~18 h each), each followed by a benchmark job
```

Same recipe as `mv3_full_finelean` (MathlibViews train split + FineLeanCorpus.v3, 2 epochs, seed-42 dev split),
starting from `uw-math-ai/MathLeap-Qwen-8B` and `uw-math-ai/MathLeap-Octen-8B`. Each benchmark job starts only if
its training job succeeds, runs every benchmark, and rewrites `results_all.json`.

## Docs+Defs on the intermediate negatives

Docs+Defs is MathlibDocs2 Arm 1 (run `mv3_qwen8b_docs2_ep2`, PR #25), the best MELD model so far
(54.4 R@1; it beats every other model head-to-head). Its weights are not on GitHub or Hugging Face,
only on Tillicum scratch (`mathlib-ft/checkpoints/mv3_qwen8b_docs2_ep2` under whoever trained it).

From `/gpfs/scrubbed/$USER/math2vec`, on a login node:

```bash
DRY=1 bash bench_mv3/submit_docsdefs_intmix.sh                     # scan only: table of every checkpoint found
bash bench_mv3/submit_docsdefs_intmix.sh                           # scan /gpfs/scrubbed/math-ai, then submit training
bash bench_mv3/submit_docsdefs_intmix.sh --roots /gpfs/scrubbed/math-ai /gpfs/scrubbed/<user>   # other places
bash bench_mv3/submit_docsdefs_intmix.sh --pick /path/to/mv3_qwen8b_docs2_ep2                    # skip the search
REBUILD=1 bash bench_mv3/submit_docsdefs_intmix.sh                 # not found: retrain Docs+Defs first (~8 GPU-h), then intmix
```

- `find_best_model.py` (stdlib only) lists every finished SentenceTransformer directory under the roots
  with its weight completeness, dev R@1 from `metrics.json`, and MELD R@1 from any `meld_eval.py`
  result it finds. It picks the newest complete directory named exactly `mv3_qwen8b_docs2_ep2` (else its `_rebuild`; never an `_intmix` output)
  (`--prefer ''` or `--fallback_meld` rank by MELD R@1 instead) and writes it to `bench_mv3/best_model.txt`.
- `train_intermediate_docsdefs.slurm` continue-trains that checkpoint on
  `finetune/data/intermediate_mix_1500_15000.v3.jsonl` with the same recipe as the MathLeap intmix runs
  (1260 steps, 2 epochs), saves to `finetune/checkpoints/<name>_intmix_<jobid>`, then runs `quick_bench`.
- `rebuild_docsdefs.slurm` is the fallback: PR #25's recipe from stock Qwen3-Embedding-8B with
  `extra_arm1_a1_defs_summaries.jsonl` (copied out of the `mathlibdocs2-experiment` branch and sha256-checked).
  This trainer casts to bfloat16, so MELD-score the rebuild before treating it as Docs+Defs.

The intmix run is only better than Docs+Defs if MELD says so: score both with `meld_eval.py` /
`meld_compare.py` (MELD harness on `mathlibdocs2-experiment`), e.g.
`--models docsdefs=<Docs+Defs path> docsdefs_intmix=$(cat bench_mv3/docsdefs_intmix_model.txt)`.
