"""Login node: download every HF dataset the master run uses, with the same arguments the
trainer passes, so the offline compute job finds them in $HF_HOME."""
from datasets import load_dataset

jobs = [
    ("FrenzyMath/mathlib_informal_v4.19.0", None, {}),
    ("FrenzyMath/Herald_statements", None, {}),
    ("m-a-p/FineLeanCorpus", None, {"data_files": "FineleanCorpus_v1.parquet"}),
    ("AI-MO/NuminaMath-LEAN", None, {}),
    ("uw-math-ai/theorem-search-dataset", "theorem_slogan", {}),
    ("uw-math-ai/theorem-search-dataset", "theorem", {}),
    ("uw-math-ai/theorem-search-dataset", "theorem-test", {}),
]
from huggingface_hub import hf_hub_download

for repo, cfg, kw in jobs:
    if "data_files" in kw:
        # The trainer reads pinned files through the Hub cache (works offline).
        print(f"OK  {repo} {kw['data_files']} -> {hf_hub_download(repo, kw['data_files'], repo_type='dataset')}")
        continue
    ds = load_dataset(repo, cfg, **kw)
    print(f"OK  {repo} {cfg or ''}  {ds}")
