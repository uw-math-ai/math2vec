"""
Tests for the blueprint run: anchor extraction, the strict anchor filter and
resume in ``run_benchmark_review.py``, and the MTEB reranking data builder.
No Lean and no embedding model needed.
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from unittest import mock

_PIPELINE = Path(__file__).resolve().parents[1] / "pipeline"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, _PIPELINE / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


prep = _load("prepare_blueprint_anchors")


class TestToTypeStr:
    def test_binders_become_forall(self) -> None:
        src = (
            "/-- Doc with := inside. -/\n@[simp]\ntheorem foo (x y : ℝ) (hx : 1 < x) :\n"
            "    Summable (fun n : ℕ => (n : ℝ) ^ (-x)) := by\n  sorry"
        )
        assert prep.to_type_str(src)[1:] == (
            "foo",
            "(x y : ℝ) (hx : 1 < x) : Summable (fun n : ℕ => (n : ℝ) ^ (-x))",
            "∀ (x y : ℝ) (hx : 1 < x), Summable (fun n : ℕ => (n : ℝ) ^ (-x))",
        )

    def test_no_binders_keeps_body(self) -> None:
        assert prep.to_type_str("lemma bar : 1 + 1 = 2 := rfl")[3] == "1 + 1 = 2"

    def test_modifiers_and_comments_stripped(self) -> None:
        src = "private theorem baz {n : ℕ} -- note: x\n : n = n := rfl"
        assert prep.to_type_str(src)[3] == "∀ {n : ℕ}, n = n"

    def test_colon_inside_binder_is_not_the_type_colon(self) -> None:
        src = "theorem q (f : ℕ → ℕ) (h : ∀ x : ℕ, f x = x) : f 0 = 0 := by simp [h]"
        assert prep.to_type_str(src)[3] == "∀ (f : ℕ → ℕ) (h : ∀ x : ℕ, f x = x), f 0 = 0"

    def test_named_argument_is_not_the_proof(self) -> None:
        src = "theorem r : foo (x := 1) = 1 := rfl"
        assert prep.to_type_str(src)[3] == "foo (x := 1) = 1"

    def test_definitions_are_rejected(self) -> None:
        assert prep.to_type_str("def f (n : ℕ) : ℕ := n") is None
        assert prep.to_type_str("instance : Inhabited ℕ := ⟨0⟩") is None


def test_build_anchors_dedupes_identical_statements() -> None:
    blueprints = [
        {"blueprint_url": "https://a.github.io/proj/blueprint/", "theorems": [
            {"id": "t1", "lean_decl": "A.x", "highlighted": "theorem x : 1 = 1 := rfl"},
            {"id": "t2", "lean_decl": "A.d", "highlighted": "def d : ℕ := 0"},
        ]},
        {"blueprint_url": "https://b.github.io/mirror/blueprint/", "theorems": [
            {"id": "t3", "lean_decl": "B.x", "highlighted": "theorem x : 1 = 1 := by rfl"},
        ]},
    ]
    anchors, stats = prep.build_anchors(blueprints)
    assert [a["declaration"] for a in anchors] == ["A.x"]
    assert anchors[0]["type_str"] == "1 = 1"
    assert anchors[0]["raw_signature"] == "theorem x : 1 = 1"
    assert stats["duplicate"] == 1


class TestStrictAnchorFilter:
    def test_check_disables_auto_implicit(self) -> None:
        review = _load("run_benchmark_review")
        with mock.patch("wiggle.lean_runner.run_lean", return_value="") as run:
            assert review.anchor_elaborates_closed("x = x") is True
        assert "set_option autoImplicit false in" in run.call_args[0][0]

    def test_noncompiling_anchor_skips_every_perturbation(self) -> None:
        review = _load("run_benchmark_review")
        anchor = {"id": "bp_1", "declaration": "d", "type_str": "projDef x = 1"}
        with mock.patch(
            "wiggle.lean_runner.run_lean",
            return_value="<stdin>:3:10: error: unknown identifier 'projDef'",
        ) as run:
            out = review.process_anchor(anchor, use_lean=True, skip_noncompiling=True)
        assert run.call_count == 1
        assert out["skipped"] is True and out["anchor_compiles"] is False
        assert out["results"] == []


def test_review_resume_only_processes_new_anchors(tmp_path: Path) -> None:
    anchors = tmp_path / "anchors.jsonl"
    anchors.write_text("".join(
        json.dumps({"id": f"bp_{i}", "declaration": f"d{i}", "module": "m",
                    "pair_ids": [], "csv_rows": [], "is_definition": False,
                    "raw_signature": f"theorem d{i} : P{i}", "type_str": f"P{i} ∧ Q{i}"}) + "\n"
        for i in range(3)
    ))
    out = tmp_path / "out"

    def run(limit: int, *extra: str) -> str:
        return subprocess.run(
            [sys.executable, str(_PIPELINE / "run_benchmark_review.py"),
             "--anchors-file", str(anchors), "--limit", str(limit), "--no-lean",
             "--num-workers", "1", "--out", str(out), *extra],
            check=True, capture_output=True, text=True,
        ).stdout

    run(2)
    first = (out / "anchors.jsonl").read_text().splitlines()
    assert len(first) == 2

    stdout = run(3, "--resume")
    assert "resuming: 2 anchors already done" in stdout
    assert stdout.count("[3/3]") == 1 and "[1/3]" not in stdout
    lines = (out / "anchors.jsonl").read_text().splitlines()
    assert lines[:2] == first and len(lines) == 3
    ids = {json.loads(l)["source_id"] for l in (out / "results.jsonl").read_text().splitlines()}
    assert ids == {"bp_0", "bp_1", "bp_2"}


def test_rerank_data_positives_are_equivalent_variants_only() -> None:
    mteb_eval = _load("mteb_perturbation_eval")

    def row(sid: str, pert: str, variant: str, status: str = "applied") -> dict:
        return {"source_id": sid, "original_type_str": f"anchor {sid}",
                "perturbation": pert, "variant": variant, "status": status}

    rows = [
        row("a", "premise_permute", "v_eq"),          # equivalent → positive
        row("a", "negate", "v_neg"),               # contradictory → negative
        row("a", "eq_to_le", "v_graded"),          # graded → negative
        row("a", "flip_bound", "v_x", "lean_rejected"),
        row("a", "curry", "v_amb"),                # same text as a graded one:
        row("a", "connective_swap", "v_amb"),      #   ambiguous, dropped
        row("a", "premise_permute", "anchor a"),   # identical to anchor, dropped
        row("b", "negate", "only_neg"),            # no positive → no query
        row("c", "curry", "only_pos"),             # no negative → no query
    ]
    data = mteb_eval.build_rerank_data(rows)
    assert list(data["queries"]) == ["a"]
    assert data["relevant_docs"]["a"] == {
        "a::premise_permute": 1, "a::negate": 0, "a::eq_to_le": 0,
    }
    assert sorted(data["top_ranked"]["a"]) == sorted(data["relevant_docs"]["a"])
    s = data["stats"]
    assert (s["ambiguous_variants"], s["skipped_no_positive"], s["skipped_no_negative"]) == (1, 1, 1)


def test_rerank_data_uses_certified_labels() -> None:
    mteb_eval = _load("mteb_perturbation_eval")

    def row(pert: str, variant: str, label: str) -> dict:
        return {"source_id": "a", "original_type_str": "anchor a", "perturbation": pert,
                "variant": variant, "status": "applied", "label_class": label}

    rows = [
        row("contrapose", "v_contra", "equivalent"),
        row("curry", "v_curry", "unverified"),        # positive Lean couldn't prove: dropped
        row("eq_to_le", "v_eq", "equivalent"),        # "graded" proved equivalent: positive
        row("negate", "v_neg", "contradictory"),
    ]
    data = mteb_eval.build_rerank_data(rows)
    assert data["relevant_docs"]["a"] == {
        "a::contrapose": 1, "a::eq_to_le": 1, "a::negate": 0,
    }
    assert data["doc_info"]["a::negate"]["class"] == "contradictory"


class TestCertifiedClass:
    certify = _load("certify_labels")

    def cert(self, **proved: bool) -> dict:
        base = dict.fromkeys(("contradiction", "forward", "backward",
                              "variant_alone", "anchor_alone"), False)
        return {**base, **proved}

    def test_reading_off_the_proofs(self) -> None:
        cls = self.certify.certified_class
        assert cls(self.cert(contradiction=True, forward=True)) == "contradictory"
        assert cls(self.cert(forward=True, backward=True)) == "equivalent"
        assert cls(self.cert(forward=True)) == "entailed"
        assert cls(self.cert(variant_alone=True)) == "entailed"
        assert cls(self.cert(backward=True)) == "stronger"
        assert cls(self.cert()) == "unverified"

    def test_positives_need_a_certificate_negatives_keep_theirs(self) -> None:
        label = self.certify.label_class
        assert label("equivalent", "equivalent") == "equivalent"
        assert label("equivalent", "unverified") == "unverified"
        assert label("equivalent", "entailed") == "unverified"
        assert label("equivalent", "contradictory") == "contradictory"
        assert label("graded", "unverified") == "graded"
        assert label("graded", "equivalent") == "equivalent"
        assert label("graded", "stronger") == "graded"
        assert label("contradictory", "unverified") == "contradictory"

    def test_universes_only_the_anchor_has_are_grounded(self) -> None:
        ground = self.certify._ground_universes
        assert ground("∀ {α : Type u_1} {β : Type u_2}, P", "∀ {β : Type u_2}, Q") == \
            "∀ {α : Type 0} {β : Type u_2}, P"
        assert ground("∀ {α : Type u_1}, P", "∀ {α : Type u_1}, Q") == "∀ {α : Type u_1}, P"

    def test_easy_anchor_cannot_certify_backward(self) -> None:
        calls = []

        def fake_proves(statement, intro, heartbeats, timeout):
            calls.append(statement)
            return True

        with mock.patch.object(self.certify, "_proves", fake_proves):
            # contradiction proves first, so nothing else is tried
            assert self.certify.certificate("A", "V", True, 1, 1)["contradiction"]
        assert len(calls) == 1

        with mock.patch.object(self.certify, "_proves",
                               lambda s, *a: "¬" not in s):
            cert = self.certify.certificate("A", "V", True, 1, 1)
        assert cert["forward"] and not cert["backward"]

    def test_skipped_perturbations_never_reach_lean(self) -> None:
        def row(pert: str, variant: str) -> dict:
            return {"source_id": "a", "original_type_str": "ANCHOR", "perturbation": pert,
                    "status": "applied", "variant": variant}

        calls = []

        def fake_proves(statement, intro, heartbeats, timeout):
            calls.append(statement)
            return False

        rows = [row("converse", "SKIPME"), row("negate", "KEEPME")]
        with mock.patch.object(self.certify, "_proves", fake_proves):
            out = self.certify.certify_anchor(rows, 1, 1, frozenset({"converse"}))
        assert calls and not any("SKIPME" in s for s in calls)
        assert out[0]["certify_skipped"] and out[0]["certified_class"] == "unverified"
        assert out[0]["label_class"] == "graded"  # keeps its structural class
        assert "certify_skipped" not in out[1]

        calls.clear()
        with mock.patch.object(self.certify, "_proves", fake_proves):
            self.certify.certify_anchor([row("converse", "SKIPME")], 1, 1, frozenset({"converse"}))
        assert calls == []  # nothing to prove, so not even the anchor is checked

    def test_low_yield_skips_no_positive(self) -> None:
        from wiggle.registry import SEMANTIC_CLASSES
        assert all(SEMANTIC_CLASSES[p] != "equivalent" for p in self.certify.LOW_YIELD)


def test_pairwise_counts_equivalent_beating_each_negative_class() -> None:
    mteb_eval = _load("mteb_perturbation_eval")
    data = {
        "relevant_docs": {"a": {"a::premise_permute": 1, "a::negate": 0, "a::eq_to_le": 0}},
        "doc_info": {"a::negate": {"class": "contradictory"}, "a::eq_to_le": {"class": "graded"}},
    }
    cos = [
        {"source_id": "a", "perturbation": "premise_permute", "cosine": 0.9},
        {"source_id": "a", "perturbation": "negate", "cosine": 0.8},
        {"source_id": "a", "perturbation": "eq_to_le", "cosine": 0.95},
    ]
    table = {r["negative_class"]: r["equivalent_ranked_higher"]
             for r in mteb_eval.pairwise_by_negative(cos, data)}
    assert table == {"contradictory": 1.0, "graded": 0.0, "all": 0.5}


def test_plot_eval_writes_figures_from_a_run_dir(tmp_path: Path) -> None:
    run = tmp_path / "run"
    model_dir = run / "mteb" / "org__model"
    model_dir.mkdir(parents=True)
    (run / "blueprint_anchors.stats.json").write_text(json.dumps({"declarations": 10, "anchors": 6}))
    (run / "anchors.jsonl").write_text(
        json.dumps({"id": "a", "skipped": False}) + "\n" + json.dumps({"id": "b", "skipped": True}) + "\n")
    (run / "results.jsonl").write_text("".join(json.dumps(r) + "\n" for r in [
        {"source_id": "a", "perturbation": "negate", "status": "applied"},
        {"source_id": "a", "perturbation": "curry", "status": "tactic_failed"},
    ]))
    (run / "mteb" / "task_stats.json").write_text(json.dumps({"queries": 1, "positives": 1, "negatives": 1}))
    (model_dir / "mteb_scores.json").write_text(json.dumps(
        {"model": "org/model", "scores": {"test": [{"ndcg_at_10": 0.5, "map_at_1000": 0.4}]}}))
    (model_dir / "variant_cosines.csv").write_text(
        "source_id,perturbation,class,cosine\na,negate,contradictory,0.9\na,premise_permute,equivalent,0.95\n")
    (model_dir / "similarity_by_perturbation.csv").write_text(
        "perturbation,class,n,mean_cosine,min_cosine\nnegate,contradictory,1,0.9,0.9\n")
    (model_dir / "pairwise_by_negative.csv").write_text(
        "negative_class,pairs,equivalent_ranked_higher\ncontradictory,1,1.0\nall,1,1.0\n")

    subprocess.run([sys.executable, str(_PIPELINE / "plot_eval.py"), "--run", str(run)],
                   check=True, capture_output=True, text=True)
    figs = run / "figures"
    assert {p.name for p in figs.glob("*.png")} == {
        "funnel.png", "perturbation_outcomes.png", "mteb_scores.png",
        "pairwise_by_negative.png", "cosine_by_class.png", "cosine_by_perturbation.png",
    }
    assert "| org/model | 0.5000 | 0.4000 |" in (figs / "summary.md").read_text()


def test_full_mathlib_anchors_keep_theorems_and_stable_ids(tmp_path: Path) -> None:
    prep = _load("prepare_mathlib_full_anchors")
    rows = [
        {"index": 7, "kind": "theorem", "name": ["Nat", "add_comm"],
         "module_name": ["Mathlib", "Algebra", "Group"], "type": "∀ (n m : Nat), n + m = m + n"},
        {"index": 8, "kind": "def", "name": "Nat.zero", "module_name": "Mathlib", "type": "Nat"},
        {"index": 9, "kind": "lemma", "name": "sorryLemma", "module_name": "Mathlib", "type": "sorry = sorry"},
        {"index": 10, "kind": "lemma", "name": "_private", "module_name": "Mathlib", "type": "True"},
    ]
    src = tmp_path / "data.jsonl"
    src.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    out = tmp_path / "anchors.jsonl"
    assert prep.write_anchors(prep.iter_jsonl(src), out, limit=None) == 1
    anchor = json.loads(out.read_text(encoding="utf-8"))
    assert anchor["id"] == prep.anchor_id("Nat.add_comm")
    assert anchor["id"].startswith("mathlib_") and anchor["id"] != "mathlib_7"
    assert anchor["declaration"] == "Nat.add_comm"
    assert anchor["module"] == "Mathlib.Algebra.Group"
    assert anchor["type_str"].startswith("∀")
    assert anchor["pair_ids"] == ["mathlib:7"]


def test_full_mathlib_ids_unique_when_dataset_index_repeats(tmp_path: Path) -> None:
    prep = _load("prepare_mathlib_full_anchors")
    rows = [
        {"index": 6, "kind": "theorem", "name": "A.one", "module_name": "M", "type": "True"},
        {"index": 6, "kind": "theorem", "name": "B.two", "module_name": "M", "type": "False → True"},
        {"index": 6, "kind": "theorem", "name": "A.one", "module_name": "M", "type": "True"},
    ]
    src = tmp_path / "data.jsonl"
    src.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    out = tmp_path / "anchors.jsonl"
    assert prep.write_anchors(prep.iter_jsonl(src), out, limit=None) == 2
    ids = [json.loads(line)["id"] for line in out.read_text(encoding="utf-8").splitlines()]
    assert len(set(ids)) == 2


class TestUniverseDeclarations:
    def test_universe_names(self) -> None:
        review = _load("run_benchmark_review")
        assert review.universe_names("∀ {G : Type u_3} (x : G), x = x") == ["u_3"]
        assert review.universe_names("∀ {α : Sort (max u v)} {β : Type (u + 1)}, True") == ["u", "v"]
        assert review.universe_names("ULift.{u, w} α = β") == ["u", "w"]
        assert review.universe_names("∀ {C : Type u₁}, True") == ["u₁"]
        assert review.universe_names("∀ (n : Nat), n = n") == []

    def test_closed_check_declares_universes(self) -> None:
        review = _load("run_benchmark_review")
        with mock.patch("wiggle.lean_runner.run_lean", return_value="") as run:
            assert review.anchor_elaborates_closed("∀ {α : Type u_1} (a : α), a = a")
        code = run.call_args[0][0]
        assert "universe u_1\n" in code
        assert code.index("universe u_1") < code.index("set_option autoImplicit false in")


def test_rekey_mathlib_run(tmp_path: Path) -> None:
    rekey = _load("rekey_mathlib_run")
    prep = _load("prepare_mathlib_full_anchors")
    run = tmp_path / "run"
    run.mkdir()
    anchors = [
        {"id": "mathlib_6", "declaration": "A.ok", "type_str": "True", "skipped": None, "results": []},
        {"id": "mathlib_6", "declaration": "B.uni", "type_str": "∀ {α : Type u_1}, True",
         "skipped": True, "results": []},
        {"id": "mathlib_6", "declaration": "C.bad", "type_str": "q.cast = 0", "skipped": True, "results": []},
    ]
    (run / "anchors.jsonl").write_text("".join(json.dumps(a) + "\n" for a in anchors), encoding="utf-8")
    results = [{"source_id": "mathlib_6", "declaration": d, "variant": "x"} for d in ("A.ok", "B.uni")]
    (run / "results.jsonl").write_text("".join(json.dumps(r) + "\n" for r in results), encoding="utf-8")

    with mock.patch("sys.argv", ["rekey", "--run", str(run)]):
        assert rekey.main() == 0
    kept = [json.loads(line) for line in (run / "anchors.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [a["declaration"] for a in kept] == ["A.ok", "C.bad"]
    assert kept[0]["id"] == prep.anchor_id("A.ok")
    rows = [json.loads(line) for line in (run / "results.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [r["source_id"] for r in rows] == [prep.anchor_id("A.ok")]

    # Second call is a no-op: a still-skipped universe anchor is not dropped again.
    (run / "anchors.jsonl").write_text(json.dumps(anchors[1]) + "\n", encoding="utf-8")
    with mock.patch("sys.argv", ["rekey", "--run", str(run)]):
        assert rekey.main() == 0
    assert "B.uni" in (run / "anchors.jsonl").read_text(encoding="utf-8")


class TestHoldout:
    export = _load("export_training_data")

    def record(self, sid: str, pos: list[str], neg: list[str]) -> dict:
        return {"source_id": sid, "module": "M", "anchor": "A",
                "positives": [{"text": f"{sid}-{p}", "perturbation": p} for p in pos],
                "negatives": [{"text": f"{sid}-{n}", "perturbation": n, "class": "graded"}
                              for n in neg]}

    def test_held_out_variants_leave_train(self) -> None:
        records = [
            self.record("a", ["contrapose", "premise_permute"], ["negate", "drop_hypothesis"]),
            self.record("b", ["contrapose"], ["negate"]),          # loses its only positive
            self.record("c", ["uncurry"], ["drop_hypothesis"]),    # loses its only negative
        ]
        kept, dropped = self.export.apply_holdout(records, {"contrapose", "drop_hypothesis"})
        assert dropped == 2 and [r["source_id"] for r in kept] == ["a"]
        assert [p["perturbation"] for p in kept[0]["positives"]] == ["premise_permute"]
        assert [n["perturbation"] for n in kept[0]["negatives"]] == ["negate"]
        assert len(records[0]["positives"]) == 2  # input untouched

    def test_no_holdout_is_a_no_op(self) -> None:
        records = [self.record("a", ["contrapose"], ["negate"])]
        assert self.export.apply_holdout(records, set()) == (records, 0)
