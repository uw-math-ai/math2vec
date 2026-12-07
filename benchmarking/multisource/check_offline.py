"""Login node, after precache_datasets.py: load every source the way the offline job will.
Run with:  HF_HUB_OFFLINE=1 HF_DATASETS_OFFLINE=1 python check_offline.py"""
import os
assert os.environ.get("HF_HUB_OFFLINE") == "1", "run with HF_HUB_OFFLINE=1 HF_DATASETS_OFFLINE=1"
from datasets import load_dataset
from train_qwen_mnrl_multisource import load_hf_records

load_dataset("FrenzyMath/mathlib_informal_v4.19.0", "default")
print("OK  base FrenzyMath/mathlib_informal_v4.19.0")
for src in ["hf:FrenzyMath/Herald_statements", "hf:m-a-p/FineLeanCorpus",
            "hf:AI-MO/NuminaMath-LEAN", "hf:uw-math-ai/theorem-search-dataset"]:
    recs, total = load_hf_records(src, 20, 42)
    print(f"OK  {src}: {total} rows")
print("all sources load offline")
