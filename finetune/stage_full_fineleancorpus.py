"""Stage local inputs for the full FineLeanCorpus Tillicum job."""
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from datasets import load_dataset
from huggingface_hub import hf_hub_download, snapshot_download
from format_docstrings import docstring_text, format_docstring, strip_docstrings

data = Path(__file__).resolve().parent / "data"
data.mkdir(exist_ok=True)
hf_hub_download("uw-math-ai/Math2Vec-embedding-dataset", "MathlibViews.jsonl",
                repo_type="dataset", local_dir=data)
snapshot_download("Qwen/Qwen3-Embedding-8B")
rows = load_dataset("m-a-p/FineLeanCorpus", split="train").select_columns(["statement", "lean_code"])
written = 0
with NamedTemporaryFile(mode="w", dir=data, encoding="utf-8", delete=False) as out:
    try:
        for i, row in enumerate(rows):
            doc = format_docstring(row["statement"] or "")
            lean = strip_docstrings(row["lean_code"] or "")
            if doc and lean:
                record = {"concept_id": f"FineLeanCorpus:{i}", "metadata": {"module_name": "FineLeanCorpus"},
                          "views": {"nl_informal": docstring_text(doc), "lean_signature": lean}}
                out.write(json.dumps(record, ensure_ascii=False) + "\n")
                written += 1
        if not written:
            raise ValueError("FineLeanCorpus yielded no usable pairs")
    except BaseException:
        os.unlink(out.name)
        raise
os.replace(out.name, data / "FineLeanCorpus.v3.jsonl")
print(f"Staged {written}/{len(rows)} pairs ({len(rows)-written} missing text).")
