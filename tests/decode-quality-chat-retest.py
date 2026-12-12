#!/usr/bin/env python3
"""Rerun the two failing decode-quality cases with the Qwen4 chat template.

The raw-text prompts in decode-quality-test.py make the model continue
unconditioned text (continuation) or ramble (repetition-stress). Wrapping
them in the official chat template (reasoning effort off) conditions the
model to answer as an assistant, which is how the engine is used in
production.

Usage:
  python decode-quality-chat-retest.py --config qwen4-35b-a3b-v100-prod-q4lite.json \
      --out q4lite-results-chat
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


# Qwen4 chat template, reasoning effort off (from chat_template.jinja):
#   <|im_start|>system\nReasoning effort is set to off.<|im_end|>\n
#   <|im_start|>user\n{content}<|im_end|>\n
#   <|im_start|>assistant + think block + optional closing

def wrap_chat(user_text: str) -> str:
    return (
        "<|im_start|>system\nReasoning effort is set to off.<|im_end|>\n"
        "<|im_start|>user\n" + user_text + "<|im_end|>\n"
        "<|im_start|>assistant\n<think></think>"
    )


def repetition_score(text: str) -> tuple[bool, str]:
    if len(text) < 100:
        return False, ""
    for i in range(0, min(len(text) - 20, 2000), 5):
        w = text[i:i + 20]
        if text.count(w) >= 5:
            return True, w
    return False, ""


PROMPTS = [
    ("continuation",
     "The history of computing began long before the invention of the modern electronic computer. "
     "In the 19th century, Charles Babbage designed the Analytical Engine, a mechanical general-purpose "
     "computer. His collaborator Ada Lovelace",
     128, ["Babbage", "program"]),
    ("repetition-stress",
     "Write a short product description for a stainless steel water bottle. "
     "Mention temperature retention and durability. Keep it under 100 words.",
     160, ["bottle"]),
]


def run_one(proc, q, err_buf, tok: Tokenizer,
            label: str, prompt_text: str, max_new: int, expect: list[str],
            out_dir: Path) -> dict:
    ids = tok.encode(prompt_text)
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

    text = tok.decode(gen_ids) if gen_ids else ""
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
        print(f"    text[:400]={text[:400]!r}", flush=True)
    else:
        print(f"    text[:200]={text[:200]!r}", flush=True)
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
        wrapped = wrap_chat(prompt)
        print(f"\n=== {label} (max_new={max_new}, chat template) ===", flush=True)
        print(f"    prompt tokens: {len(tok.encode(wrapped))}", flush=True)
        row = run_one(proc, q, err_buf, tok, label, wrapped, max_new, expect, out_dir)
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
        "rows": [{k: v for k, v in r.items() if k != "output_ids"} for r in results],
    }
    (out_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n==== {summary['pass']}/{summary['total']} passed ====", flush=True)
    for r in results:
        print(f"  {r['label']}: {'PASS' if r['ok'] else 'FAIL'}  gen={r['generated']}  "
              f"decode={r['decode_tps']}  rep={r['repetition']}  found={r['expect_found']}", flush=True)


if __name__ == "__main__":
    main()
