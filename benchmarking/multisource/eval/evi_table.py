"""Table of EVI results: python evi_table.py [results_dir]  (default results/evi)."""
import json,sys,glob,os
D = sys.argv[1] if len(sys.argv) > 1 else "results/evi"
for suffix in ("_evi.json","_evi_checked.json"):
    print(f"\n{suffix}  prefers_equivalent, all / held_out")
    print(f"{'model':28} {'ctx+equiv':>15} {'ctx+none':>15} {'bare+equiv':>15}")
    for f in sorted(glob.glob(f"{D}/*{suffix}")):
        s=json.load(open(f))["suites"]["evi"]
        g=lambda k:f"{s[k]['all']['prefers_equivalent']:.3f}/{s[k]['held_out']['prefers_equivalent']:.3f}"
        print(f"{os.path.basename(f)[:-len(suffix)]:28} {g('query=context prompt=equiv'):>15} {g('query=context prompt=none'):>15} {g('query=bare prompt=equiv'):>15}")
