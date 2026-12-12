#!/usr/bin/env python3
"""Fork engine decode quality acceptance.

Speaks the engine's GEN serve protocol directly with natural-text prompts
(harness prompts are synthetic token streams; quality needs real text).

Checks per prompt:
  - generation is non-empty and finishes
  - detokenized text is valid UTF-8 without replacement chars
  - no degenerate repetition (any 20-char window repeated 5+ times)
  - for the needle test: the hidden fact appears in the output
  - decode tok/s recorded for reference

Usage:
  python decode-quality-test.py --config qwen4-fork-ud-q4ks-ple.json \
      --out fork-results/decode-ple
"""
from __future__ import annotations
import argparse, json, os, re, subprocess, sys, time, threading, queue
from pathlib import Path

REPO = Path(r"E:/Strata-data/Strata-V100-main")
sys.path.insert(0, str(REPO / "tools"))
from strata_tokenizer import Tokenizer  # noqa: E402


def load_tokenizer(directory: Path) -> Tokenizer:
    vocab = json.loads((directory / "vocab.json").read_text(encoding="utf-8"))
    tokens = [None] * len(vocab)
    for token, number in vocab.items():
        tokens[number] = token
    merges = (directory / "merges.txt").read_text(encoding="utf-8").splitlines()
    types = json.loads((directory / "token_type.json").read_text(encoding="utf-8"))
    return Tokenizer(tokens, merges, types)

NEEDLE_FACT = "The hidden vault code is 7391-ALPHA."
NEEDLE_FILLER = (
    "The quarterly operations review covers warehouse throughput, fleet maintenance, "
    "and regional staffing. Warehouse throughput remained steady across all depots this quarter. "
    "Fleet maintenance scheduled routine inspections for every vehicle over 80,000 kilometers. "
    "Regional staffing plans focus on cross-training for peak season flexibility. "
)
# ~8K filler tokens around the needle at ~50% position
FILLER_REPEAT = 300

PROMPTS = [
    ("qa-basic",
     "Question: What is the capital of France?\nAnswer:",
     64, ["Paris"]),
    ("qa-math",
     "Question: A rectangle has width 7 cm and height 12 cm. What is its area in square centimeters?\nAnswer:",
     64, ["84"]),
    ("continuation",
     "The history of computing began long before the invention of the modern electronic computer. "
     "In the 19th century, Charles Babbage designed the Analytical Engine, a mechanical general-purpose "
     "computer. His collaborator Ada Lovelace",
     128, ["Babbage", "program"]),
    ("instruction",
     "Rewrite the following sentence in the passive voice: \"The engineer repaired the server yesterday.\"\nRewritten:",
     64, ["server", "repaired"]),
    ("needle-8k",
     None,  # built dynamically
     128, ["7391-ALPHA"]),
    ("repetition-stress",
     "Write a short product description for a stainless steel water bottle. "
     "Mention temperature retention and durability. Keep it under 100 words.",
     160, ["bottle"]),
]


def build_needle_prompt() -> str:
    half = (NEEDLE_FILLER * FILLER_REPEAT)
    mid = len(half) // 2
    # cut at word boundary
    cut = half.rfind(" ", 0, mid)
    return (half[:cut] + " " + NEEDLE_FACT + " " + half[cut:] +
            "\n\nQuestion: What is the hidden vault code mentioned in the text above?\nAnswer:")


def detok(tok: Tokenizer, ids: list[int]) -> str:
    return tok.decode(ids)


def repetition_score(text: str) -> tuple[bool, str]:
    """True if degenerate: any 20-char window appears 5+ times."""
    if len(text) < 100:
        return False, ""
    for i in range(0, min(len(text) - 20, 2000), 5):
        w = text[i:i + 20]
        if text.count(w) >= 5:
            return True, w
    return False, ""


def run_one(proc, q, err_buf, tok: Tokenizer,
            label: str, prompt_text: str, max_new: int, expect: list[str],
            out_dir: Path) -> dict:
    ids = tok.encode(prompt_text)
    # GEN <max_new> [key=val ...] <ids>. Official Qwen4 profile sampling;
    # greedy (temperature=0) is what makes local models loop (DETAILS.md #2685).
    keys = "temperature=1.0 top_p=0.95 top_k=20 min_p=0.0 seed=42"
    proc.stdin.write(f"GEN {max_new} {keys} " + ",".join(map(str, ids)) + "\n")
    proc.stdin.flush()

    gen_ids: list[int] = []
    pp_line = None
    done_line = None
    t_deadline = time.time() + 600
    while time.time() < t_deadline:
        try:
            line = q.get(timeout=30)
        except queue.Empty:
            continue
        if line is None:
            break
        if line.startswith("T "):
            gen_ids.append(int(line[2:]))
        elif line.startswith("PP "):
            pp_line = line
        elif line.startswith("DONE"):
            done_line = line
            break
        elif line.startswith("ERR"):
            err_buf.append(line)
            break

    # engine stays alive for the next prompt (one serve session for all tests)

    text = detok(tok, gen_ids) if gen_ids else ""
    rep, rep_win = repetition_score(text)
    found = [e for e in expect if e.lower() in text.lower()]
    bad_utf = "�" in text

    done_parts = done_line.split() if done_line else []
    decode_ms = None
    if done_line and len(done_parts) >= 5:
        try:
            decode_ms = float(done_parts[4])
        except ValueError:
            pass
    decode_tps = round(1000.0 * len(gen_ids) / decode_ms, 2) if decode_ms else None

    ok = bool(gen_ids) and not rep and not bad_utf and len(found) > 0
    row = {
        "label": label,
        "prompt_tokens": len(ids),
        "generated": len(gen_ids),
        "decode_tps": decode_tps,
        "repetition": rep,
        "repetition_window": rep_win if rep else "",
        "bad_utf8": bad_utf,
        "expect_found": found,
        "expect_total": expect,
        "ok": ok,
        "output_text": text,
        "output_ids": gen_ids,
        "pp": pp_line,
        "done": done_line,
    }
    (out_dir / f"{label}.json").write_text(json.dumps(row, ensure_ascii=False, indent=2), encoding="utf-8")
    status = "PASS" if ok else "FAIL"
    print(f"[{status}] {label}: gen={len(gen_ids)} tok  decode={decode_tps} tok/s  "
          f"rep={rep}  found={found}", flush=True)
    if not ok:
        print(f"    text[:300]={text[:300]!r}", flush=True)
    return row


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    cfg = json.loads(Path(args.config).read_text(encoding="utf-8"))
    exe = cfg["exe"]
    engine_args = cfg["args"]
    env = cfg.get("env", {})
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    tok = load_tokenizer(Path(cfg["tokenizer"]))
    needle = build_needle_prompt()
    print(f"needle prompt: {len(tok.encode(needle))} tokens", flush=True)

    # one serve session for all prompts
    # harness runtime.argv leads with --serve; without it the engine
    # runs one-shot generation, ignores stdin GEN protocol, prints help
    full_env = {**os.environ, **env}
    proc = subprocess.Popen(
        [exe, "--serve"] + engine_args,
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, encoding="utf-8", errors="replace", env=full_env,
        cwd=str(Path(exe).parent),
    )
    q: queue.Queue = queue.Queue()
    def reader():
        for line in proc.stdout:
            q.put(line.rstrip("\n"))
        q.put(None)
    threading.Thread(target=reader, daemon=True).start()
    err_buf: list[str] = []
    def ereader():
        for line in proc.stderr:
            err_buf.append(line.rstrip("\n"))
    threading.Thread(target=ereader, daemon=True).start()

    ready = False
    t_deadline = time.time() + 300
    while time.time() < t_deadline:
        try:
            line = q.get(timeout=10)
        except queue.Empty:
            continue
        if line is None:
            break
        if line.startswith("READY"):
            ready = True
            print(f"engine READY: {line}", flush=True)
            break
        if line.startswith("ERR"):
            err_buf.append(line)
            break
    if not ready:
        proc.kill()
        print("engine failed to become READY; stderr tail:", flush=True)
        for l in err_buf[-30:]:
            print("   ", l, flush=True)
        sys.exit(1)

    results = []
    for label, prompt, max_new, expect in PROMPTS:
        if label == "needle-8k":
            prompt = needle
        print(f"\n=== {label} (max_new={max_new}) ===", flush=True)
        row = run_one(proc, q, err_buf, tok, label, prompt, max_new, expect, out_dir)
        results.append(row)

    proc.stdin.write("QUIT\n")
    try:
        proc.stdin.flush()
    except Exception:
        pass
    time.sleep(0.5)
    proc.kill()

    summary = {
        "config": args.config,
        "pass": sum(1 for r in results if r.get("ok")),
        "total": len(results),
        "rows": [{k: r[k] for k in ("label", "ok", "generated", "decode_tps", "repetition", "expect_found")} for r in results],
    }
    (out_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n==== {summary['pass']}/{summary['total']} passed ====", flush=True)
    for r in summary["rows"]:
        print(f"  {r['label']}: {'PASS' if r['ok'] else 'FAIL'}  gen={r['generated']}  "
              f"decode={r['decode_tps']}  rep={r['repetition']}  found={r['expect_found']}")
    if err_buf:
        print("\nengine stderr tail:", flush=True)
        for l in err_buf[-15:]:
            print("   ", l, flush=True)


if __name__ == "__main__":
    main()
