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
