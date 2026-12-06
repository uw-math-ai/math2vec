# Certified labels

Rows: perturbation (structural class). Columns: what Lean automation proved
about each applied variant against its anchor.

| perturbation | structural | equivalent | entailed | stronger | contradictory | unverified | n |
|---|---|---:|---:|---:|---:|---:|---:|
| negate | contradictory | 0 | 0 | 26 | 14876 | 3081 | 17983 |
| specialize_type | entailed | 482 | 6867 | 37 | 0 | 1262 | 8648 |
| tc_strengthen_hyp | entailed | 348 | 8184 | 1 | 0 | 164 | 8697 |
| tc_weaken_conc | entailed | 1 | 5 | 0 | 0 | 61 | 67 |
| contrapose | equivalent | 5400 | 663 | 55 | 0 | 600 | 6718 |
| curry | equivalent | 20 | 11 | 0 | 0 | 20 | 51 |
| de_morgan_rewrite | equivalent | 5681 | 735 | 58 | 0 | 761 | 7235 |
| definitional_unfold | equivalent | 530 | 251 | 1 | 0 | 60 | 842 |
| implicit_explicit_toggle | equivalent | 11279 | 5966 | 0 | 1 | 224 | 17470 |
| premise_permute | equivalent | 2354 | 138 | 2 | 0 | 66 | 2560 |
| uncurry | equivalent | 2779 | 295 | 67 | 0 | 428 | 3569 |
| arith_op_swap | graded | 6 | 26 | 51 | 5 | 2186 | 2274 |
| bound_tighter | graded | 4 | 63 | 19 | 9 | 142 | 237 |
| connective_swap | graded | 3 | 94 | 63 | 8 | 664 | 832 |
| const_to_zero_one | graded | 24 | 306 | 181 | 161 | 2464 | 3136 |
| converse | graded | 22 | 160 | 186 | 17 | 6337 | 6722 |
| drop_hypothesis | graded | 9 | 16 | 5799 | 46 | 1007 | 6877 |
| eq_to_le | graded | 322 | 3444 | 159 | 11 | 825 | 4761 |
| exists_to_forall | graded | 0 | 0 | 1 | 0 | 0 | 1 |
| flip_bound | graded | 5 | 45 | 19 | 12 | 3110 | 3191 |
| forall_to_exists | graded | 74 | 886 | 6 | 0 | 59 | 1025 |
| inverse | graded | 25 | 147 | 39 | 17 | 6494 | 6722 |
| quantifier_swap | graded | 0 | 0 | 9 | 0 | 5 | 14 |
| strictness_swap | graded | 91 | 487 | 725 | 54 | 1749 | 3106 |
| tc_sibling_swap | graded | 158 | 3358 | 662 | 0 | 581 | 4759 |
| tc_strengthen_conc | graded | 21 | 84 | 0 | 0 | 93 | 198 |
| tc_weaken_hyp | graded | 20 | 121 | 1752 | 0 | 437 | 2330 |

Final labels used by the eval: contradictory 18298, entailed 25780, equivalent 29658, graded 35888, unverified 10401

Not sent to Lean (--skip), counted as unverified above: arith_op_swap 1133, converse 3361, flip_bound 1598, inverse 3361, tc_weaken_conc 37
