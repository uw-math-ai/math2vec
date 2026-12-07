import Mathlib

set_option maxHeartbeats 100000 in
example : (∀ {α : Type u_1} {G : Type u_5} [inst : NormedAddCommGroup G] [inst_1 : NormedSpace ℝ G] {m : MeasurableSpace α} {μ : MeasureTheory.Measure α} {f g : α → G}, MeasureTheory.Integrable f μ → MeasureTheory.Integrable g μ → ∫ (a : α), f a + g a ∂μ = ∫ (a : α), f a ∂μ + ∫ (a : α), g a ∂μ) → (∀ {α : Type u_1} {G : Type u_5} [inst : NormedAddCommGroup G] [inst_1 : NormedSpace ℝ G] {m : MeasurableSpace α} {μ : MeasureTheory.Measure α} {f g : α → G}, ∫ (a : α), f a + g a ∂μ = ∫ (a : α), f a ∂μ + ∫ (a : α), g a ∂μ → MeasureTheory.Integrable f μ ∧ MeasureTheory.Integrable g μ) := by
  intro h
  first
    | exact @h
    | (intros; apply h <;> assumption)
    | (simp only [not_and_or, not_or, not_forall, not_exists, not_not, not_le, not_lt, ne_eq, imp_iff_not_or, and_imp, or_assoc, and_assoc, or_comm, or_left_comm, and_comm, and_left_comm, forall_or_left, forall_or_right] at h ⊢; exact @h)
    | (simpa using h)
    | (intros; simp_all)
    | grind
    | aesop
    | tauto
