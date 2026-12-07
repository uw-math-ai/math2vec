#!/usr/bin/env python3
"""Loss curve from a HF/sentence-transformers run.

The trainer logs {'loss', 'grad_norm', 'learning_rate', 'epoch'} every --logging_steps (50)
into trainer_state.json, which every checkpoint carries and --resume restores, so the
newest checkpoint holds the whole history across chained jobs.

  python plot_loss.py checkpoints/ckpt_cached_mnrl_multisource_qwen8b_r200k_ep2
  python plot_loss.py <ckpt_dir> --out loss.png --smooth 200 --steps_per_epoch 152146

Writes <out>.png (if matplotlib is installed) and <out>.csv, and prints a text summary.
"""
import argparse, csv, glob, json, os, re


def latest_state(path):
    if path.endswith(".json"):
        return path
    for cand in (os.path.join(path, "trainer_state.json"),):
        if os.path.isfile(cand):
            return cand
    ckpts = glob.glob(os.path.join(path, "checkpoint-*", "trainer_state.json"))
    if not ckpts:
        raise SystemExit(f"no trainer_state.json under {path}")
    return max(ckpts, key=lambda p: int(re.search(r"checkpoint-(\d+)", p).group(1)))


def ema(xs, span):
    if span <= 1:
        return list(xs)
    a, out, m = 2.0 / (span + 1), [], None
    for x in xs:
        m = x if m is None else a * x + (1 - a) * m
        out.append(m)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("path", help="checkpoint dir, run dir or trainer_state.json")
    ap.add_argument("--out", default="loss_curve")
    ap.add_argument("--smooth", type=int, default=100, help="EMA span in log points (x50 steps)")
    ap.add_argument("--steps_per_epoch", type=int, default=0, help="draw epoch boundaries")
    a = ap.parse_args()

    sp = latest_state(a.path)
    state = json.load(open(sp))
    rows = [h for h in state["log_history"] if "loss" in h]
    if not rows:
        raise SystemExit(f"{sp}: no loss entries")
    out = a.out[:-4] if a.out.endswith(".png") else a.out
    steps = [h["step"] for h in rows]
    loss = [h["loss"] for h in rows]
    lr = [h.get("learning_rate", float("nan")) for h in rows]
    gn = [h.get("grad_norm", float("nan")) for h in rows]
    sm = ema(loss, a.smooth)

    with open(out + ".csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["step", "loss", "loss_ema", "learning_rate", "grad_norm"])
        w.writerows(zip(steps, loss, sm, lr, gn))

    print(f"source: {sp}  ({len(rows)} points, step {steps[0]}..{steps[-1]} of {state.get('max_steps')})")
    n = len(rows)
    for i in sorted({0, n // 10, n // 4, n // 2, 3 * n // 4, n - 1}):
        print(f"  step {steps[i]:>7}  loss {loss[i]:.4f}  ema {sm[i]:.4f}  lr {lr[i]:.2e}")

    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        print(f"wrote {out}.csv (matplotlib not installed; plot the CSV locally)")
        return
    fig, (ax, ax2) = plt.subplots(2, 1, figsize=(10, 6), sharex=True,
                                  gridspec_kw={"height_ratios": [3, 1]})
    ax.plot(steps, loss, color="#9db8d9", lw=0.6, label="loss (every log)")
    ax.plot(steps, sm, color="#1f4e8c", lw=1.6, label=f"EMA {a.smooth}")
    ax.set_ylabel("CachedMNRL loss")
    ax.grid(alpha=0.3)
    ax.legend(loc="upper right")
    ax2.plot(steps, lr, color="#555")
    ax2.set_ylabel("lr")
    ax2.set_xlabel("step")
    ax2.grid(alpha=0.3)
    if a.steps_per_epoch:
        for e in range(1, steps[-1] // a.steps_per_epoch + 1):
            for x in (ax, ax2):
                x.axvline(e * a.steps_per_epoch, color="#c44", ls="--", lw=0.8)
    ax.set_title(os.path.basename(os.path.dirname(os.path.dirname(sp))) or sp)
    fig.tight_layout()
    fig.savefig(out + ".png", dpi=130)
    print(f"wrote {out}.png and {out}.csv")


if __name__ == "__main__":
    main()
