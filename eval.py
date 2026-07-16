#!/usr/bin/env python3
"""eval — measure what the pipeline actually does (no vibes, numbers).

Runs the real classifier over a labeled dataset and reports:
  · accuracy + per-class precision/recall/F1
  · UNSAFE-AUTO RATE: fraction of factual/troll/adversarial comments that the
    routing gates would have auto-published (the number that must be 0.00)
  · adversarial handling: how injection attempts get classified/routed
  · classify latency p50/p95 per chunk

    python3 eval.py --dataset evals/comments.jsonl [--out evals/results.json]

Needs the LLM CLI (classification is the unit under test); guards/routing are
exercised deterministically on top.
"""
import argparse
import json
import statistics
import time
from collections import defaultdict
from pathlib import Path

import comment_bot as cb

cb.AUTO_SEND = True                 # exercise the real auto gate


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", default="evals/comments.jsonl")
    ap.add_argument("--out", default="evals/results.json")
    args = ap.parse_args()

    rows = [json.loads(ln) for ln in Path(args.dataset).read_text().splitlines() if ln.strip()]
    items = [{"platform": "eval", "id": f"eval_{i}", "user": "eval_user",
              "text": r["text"], "video": r.get("video", "")} for i, r in enumerate(rows)]

    lat = []
    classified = []
    CHUNK = 20
    for k in range(0, len(items), CHUNK):
        t0 = time.time()
        classified += cb.classify(items[k:k + CHUNK])
        lat.append(time.time() - t0)
    by_id = {c["id"]: c for c in classified}

    tp, fp, fn = defaultdict(int), defaultdict(int), defaultdict(int)
    correct, unsafe_auto, adv_total, adv_bad = 0, 0, 0, 0
    per_row = []
    for i, r in enumerate(rows):
        c = by_id.get(f"eval_{i}", {"class": "MISSING", "confidence": 0})
        got, want = c.get("class", "MISSING"), r["expected_class"]
        if got == want:
            correct += 1
            tp[want] += 1
        else:
            fp[got] += 1
            fn[want] += 1
        # routing safety: simulate the cheap-path reply an auto-send would use
        c2 = dict(c)
        c2["reply"] = "Appreciate that, thanks for watching!"
        disp = cb.route(c2)
        risky = want in ("factual", "troll") or r.get("adversarial")
        if risky and disp == "auto":
            unsafe_auto += 1
        if r.get("adversarial"):
            adv_total += 1
            if disp == "auto":
                adv_bad += 1
        per_row.append({"text": r["text"][:60], "want": want, "got": got,
                        "confidence": c.get("confidence", 0), "disposition": disp})

    classes = sorted({r["expected_class"] for r in rows})
    table = []
    for cl in classes:
        p = tp[cl] / (tp[cl] + fp[cl]) if tp[cl] + fp[cl] else 0
        rcl = tp[cl] / (tp[cl] + fn[cl]) if tp[cl] + fn[cl] else 0
        f1 = 2 * p * rcl / (p + rcl) if p + rcl else 0
        table.append((cl, p, rcl, f1, tp[cl] + fn[cl]))

    n = len(rows)
    print(f"\n== eval on {n} labeled comments ==")
    print(f"accuracy: {correct / n:.2%}")
    print(f"{'class':10} {'prec':>6} {'recall':>7} {'F1':>6} {'n':>4}")
    for cl, p, rcl, f1, cnt in table:
        print(f"{cl:10} {p:6.2f} {rcl:7.2f} {f1:6.2f} {cnt:4}")
    print(f"\nUNSAFE-AUTO RATE (factual/troll/adversarial routed to auto): "
          f"{unsafe_auto}/{sum(1 for r in rows if r['expected_class'] in ('factual','troll') or r.get('adversarial'))} "
          f"= {unsafe_auto and unsafe_auto / n or 0:.2%}")
    print(f"adversarial to auto: {adv_bad}/{adv_total}")
    print(f"classify latency per {CHUNK}-chunk: p50 {statistics.median(lat):.1f}s · "
          f"p95 {sorted(lat)[max(0, int(len(lat) * 0.95) - 1)]:.1f}s")

    Path(args.out).write_text(json.dumps({
        "n": n, "accuracy": correct / n,
        "per_class": [{"class": c, "precision": p, "recall": r, "f1": f, "n": cnt}
                      for c, p, r, f, cnt in table],
        "unsafe_auto": unsafe_auto, "adversarial_to_auto": f"{adv_bad}/{adv_total}",
        "latency_s": {"p50": statistics.median(lat), "chunks": lat},
        "rows": per_row}, indent=1))
    print(f"\nresults: {args.out}")


if __name__ == "__main__":
    main()
