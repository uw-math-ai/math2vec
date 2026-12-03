# Certified labels

Rows: perturbation (structural class). Columns: what Lean automation proved
about each applied variant against its anchor.

| perturbation | structural | equivalent | entailed | stronger | contradictory | unverified | n |
|---|---|---:|---:|---:|---:|---:|---:|
| negate | contradictory | 0 | 0 | 8 | 5534 | 1159 | 6701 |
| specialize_type | entailed | 166 | 2593 | 11 | 0 | 478 | 3248 |
| tc_strengthen_hyp | entailed | 133 | 3118 | 0 | 0 | 59 | 3310 |
| tc_weaken_conc | entailed | 1 | 2 | 0 | 0 | 20 | 23 |
| contrapose | equivalent | 2047 | 241 | 20 | 0 | 248 | 2556 |
| curry | equivalent | 9 | 5 | 0 | 0 | 9 | 23 |
| de_morgan_rewrite | equivalent | 2158 | 272 | 21 | 0 | 288 | 2739 |
| definitional_unfold | equivalent | 193 | 93 | 1 | 0 | 27 | 314 |
| implicit_explicit_toggle | equivalent | 4223 | 2199 | 0 | 0 | 84 | 6506 |
| premise_permute | equivalent | 903 | 53 | 2 | 0 | 22 | 980 |
| uncurry | equivalent | 1072 | 114 | 23 | 0 | 174 | 1383 |
| arith_op_swap | graded | 5 | 19 | 34 | 4 | 795 | 857 |
| bound_tighter | graded | 1 | 26 | 7 | 2 | 55 | 91 |
| connective_swap | graded | 1 | 38 | 26 | 2 | 258 | 325 |
| const_to_zero_one | graded | 7 | 123 | 71 | 51 | 917 | 1169 |
| converse | graded | 15 | 119 | 135 | 14 | 2276 | 2559 |
| drop_hypothesis | graded | 3 | 6 | 2197 | 21 | 383 | 2610 |
| eq_to_le | graded | 110 | 1230 | 62 | 7 | 287 | 1696 |
| exists_to_forall | graded | 0 | 0 | 1 | 0 | 0 | 1 |
| flip_bound | graded | 2 | 38 | 14 | 11 | 1123 | 1188 |
| forall_to_exists | graded | 20 | 294 | 1 | 0 | 17 | 332 |
| inverse | graded | 18 | 110 | 24 | 14 | 2393 | 2559 |
| quantifier_swap | graded | 0 | 0 | 1 | 0 | 1 | 2 |
| strictness_swap | graded | 31 | 188 | 261 | 15 | 673 | 1168 |
| tc_sibling_swap | graded | 61 | 1273 | 244 | 0 | 210 | 1788 |
| tc_strengthen_conc | graded | 7 | 31 | 0 | 0 | 36 | 74 |
| tc_weaken_hyp | graded | 12 | 49 | 664 | 0 | 174 | 899 |

Final labels used by the eval: contradictory 6834, entailed 9814, equivalent 11198, graded 13359, unverified 3896
