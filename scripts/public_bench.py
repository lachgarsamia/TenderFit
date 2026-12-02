"""Public benchmarks with local models only (spec Part B). No API calls, no labels of ours: each dataset brings its own gold.

    .venv/bin/python scripts/public_bench.py contractnli <dir with test.json>
    .venv/bin/python scripts/public_bench.py musique <musique_ans_v1.0_dev.jsonl> [--n 500]
    .venv/bin/python scripts/public_bench.py graphrag-bench <medical.json> <medical_questions.json>

The datasets are not committed (ContractNLI and MuSiQue are CC BY 4.0, GraphRAG-Bench MIT; we keep them out of git anyway and
commit the subset ids). Each command writes eval/reports/public-<name>.json with model names, the subset ids and the git SHA.

contractnli: for each (contract, hypothesis), MiniLM ranks the contract's annotated spans, the NLI cross-encoder scores the top
k against the hypothesis, and fixed rules (the serving thresholds, not tuned here) give Entailment, Contradiction or
NotMentioned. A second, oracle-span setting gives the NLI model the gold evidence spans and scores only the two labels that
have evidence, which isolates the NLI component.

musique: recall@2 and @5 of the gold supporting paragraphs among each question's 20, for dense MiniLM ranking and for dense
fused by RRF with Personalized PageRank over a string-matched title graph (TenderFit's personalized_pagerank, d from settings,
not tuned on this data). This graph is not TenderFit's LLM-extracted KG; it is the cheapest local stand-in.

graphrag-bench: retrieval only. The corpus is cut into fixed chunks. Its evidence sentences are paraphrases (about 0.5% occur
verbatim), so each one is located lexically: its gold chunk is the chunk containing the largest share of its words (ties to
the earliest chunk). This uses no embedding, so the gold does not come from the model under test. recall@5 is the share of a
question's evidence sentences whose gold chunk is in the top five. Generation metrics need a model judge and are not run."""
import argparse
import ast
import hashlib
import json
import random
import re
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
from scipy import sparse

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tenderfit.config import settings  # noqa: E402
from tenderfit.eval.metrics import paired_bootstrap  # noqa: E402
from tenderfit.retrieval.ppr import personalized_pagerank  # noqa: E402

REPORTS = ROOT / "eval" / "reports"
IDS = ROOT / "eval" / "public"
SEED = 20261202
K_NLI = 3
RRF_K = 60


def sha() -> str:
    return subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()


def norm(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", " ", s.lower())).strip()


def write(name: str, out: dict) -> None:
    REPORTS.mkdir(parents=True, exist_ok=True)
    out = {"benchmark": name, "git_sha": sha(), "created": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), **out}
    (REPORTS / f"public-{name}.json").write_text(json.dumps(out, indent=1) + "\n")
    print(json.dumps({k: v for k, v in out.items() if k not in ("ids", "per_item")}, indent=1))


def embedder():
    from tenderfit.retrieval.search import MiniLM
    return MiniLM(settings.embedding_model)


def f1_scores(gold: list[str], pred: list[str], labels: list[str]) -> dict:
    per = {}
    for label in labels:
        tp = sum(g == p == label for g, p in zip(gold, pred))
        fp = sum(p == label and g != label for g, p in zip(gold, pred))
        fn = sum(g == label and p != label for g, p in zip(gold, pred))
        prec = tp / (tp + fp) if tp + fp else 0.0
        rec = tp / (tp + fn) if tp + fn else 0.0
        per[label] = {"precision": round(prec, 4), "recall": round(rec, 4), "f1": round(2 * prec * rec / (prec + rec), 4) if prec + rec else 0.0,
                      "support": sum(g == label for g in gold)}
    return {"accuracy": round(sum(g == p for g, p in zip(gold, pred)) / len(gold), 4),
            "macro_f1": round(sum(v["f1"] for v in per.values()) / len(per), 4), "per_label": per, "n": len(gold)}


def contractnli(directory: Path) -> None:
    from tenderfit.agents.verifier import nli
    from tenderfit.kg.verify import ENTAILMENT_THRESHOLD
    data = json.loads((directory / "test.json").read_text())
    hyps = {k: v["hypothesis"] for k, v in data["labels"].items()}
    emb, model = embedder(), nli()
    hyp_vec = dict(zip(hyps, np.array(emb.encode(list(hyps.values())))))
    gold, pred, oracle_gold, oracle_pred, ids = [], [], [], [], []
    contradiction = settings.verifier_contradiction
    for doc in data["documents"]:
        spans = [doc["text"][a:b] for a, b in doc["spans"]]
        span_vec = np.array(emb.encode(spans))
        for key, ann in doc["annotation_sets"][0]["annotations"].items():
            ids.append(f"{doc['id']}:{key}")
            top = np.argsort(-(span_vec @ hyp_vec[key]))[:K_NLI]
            probs = model.predict([(spans[i], hyps[key]) for i in top])
            ent, con = max(p[0] for p in probs), max(p[2] for p in probs)
            label = "Entailment" if ent >= ENTAILMENT_THRESHOLD and ent >= con else ("Contradiction" if con >= contradiction else "NotMentioned")
            gold.append(ann["choice"])
            pred.append(label)
            if ann["choice"] != "NotMentioned" and ann["spans"]:
                premise = " ".join(spans[i] for i in ann["spans"])
                e, _, c = model.predict([(premise, hyps[key])])[0]
                oracle_gold.append(ann["choice"])
                oracle_pred.append("Entailment" if e >= c else "Contradiction")
    labels = ["Entailment", "Contradiction", "NotMentioned"]
    write("contractnli", {"split": "test", "documents": len(data["documents"]), "models": {"embedding": settings.embedding_model, "nli": settings.nli_model},
                          "settings": {"top_k_spans": K_NLI, "entailment_threshold": ENTAILMENT_THRESHOLD, "contradiction_threshold": contradiction},
                          "retrieved_spans": f1_scores(gold, pred, labels),
                          "oracle_spans_two_way": f1_scores(oracle_gold, oracle_pred, labels[:2]),
                          "majority_baseline_accuracy": round(max(gold.count(x) for x in labels) / len(gold), 4),
                          "ids_sha256": hashlib.sha256("\n".join(ids).encode()).hexdigest()})


def rrf(*rankings: list[int]) -> list[int]:
    score: dict[int, float] = {}
    for r in rankings:
        for pos, i in enumerate(r):
            score[i] = score.get(i, 0.0) + 1.0 / (RRF_K + pos + 1)
    return sorted(score, key=lambda i: (-score[i], i))


def title_graph(paragraphs: list[dict], question: str) -> tuple[sparse.csr_matrix, dict[int, float], int]:
    """Passages 0..n-1 and one entity node per distinct title. A passage links to its own title (1.0) and to every other
    title its text names (0.5). Seeds: titles the question names; none named means no PPR ranking."""
    titles = sorted({p["title"] for p in paragraphs})
    n = len(paragraphs)
    t_index = {t: n + i for i, t in enumerate(titles)}
    rows, cols, vals = [], [], []

    def link(a: int, b: int, w: float) -> None:
        rows.extend([a, b])
        cols.extend([b, a])
        vals.extend([w, w])
    for i, p in enumerate(paragraphs):
        link(i, t_index[p["title"]], 1.0)
        text = norm(p["paragraph_text"])
        for t in titles:
            if t != p["title"] and len(norm(t)) >= 4 and f" {norm(t)} " in f" {text} ":
                link(i, t_index[t], 0.5)
    size = n + len(titles)
    w = sparse.csr_matrix((vals, (rows, cols)), shape=(size, size), dtype=np.float64)
    q = f" {norm(question)} "
    seeds = {t_index[t]: 1.0 for t in titles if len(norm(t)) >= 4 and f" {norm(t)} " in q}
    return w, seeds, n


def recall_at(ranked: list[int], gold: set[int], k: int) -> float:
    return len(set(ranked[:k]) & gold) / len(gold)


def musique(path: Path, n: int) -> None:
    rows = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    rows = [r for r in rows if r.get("answerable", True)]
    rng = random.Random(SEED)
    subset = sorted(rng.sample(rows, min(n, len(rows))), key=lambda r: r["id"])
    IDS.mkdir(parents=True, exist_ok=True)
    (IDS / "musique_dev_subset_ids.txt").write_text("\n".join(r["id"] for r in subset) + "\n")
    emb = embedder()
    d = settings.ppr_damping
    totals = {f"{arm}@{k}": 0.0 for arm in ("dense", "dense+ppr") for k in (2, 5)}
    per_item: list[dict] = []
    seeded = 0
    for r in subset:
        paras = r["paragraphs"]
        gold = {i for i, p in enumerate(paras) if p["is_supporting"]}
        vec = np.array(emb.encode([f"{p['title']}. {p['paragraph_text']}" for p in paras]))
        q = np.array(emb.encode([r["question"]]))[0]
        dense = [int(i) for i in np.argsort(-(vec @ q), kind="stable")]
        w, seeds, npass = title_graph(paras, r["question"])
        if seeds:
            seeded += 1
            pi, _ = personalized_pagerank(w, seeds, d=d)
            graph = [i for i in np.argsort(-pi[:npass], kind="stable") if pi[i] > 0]
            fused = rrf(dense, [int(i) for i in graph])
        else:
            fused = dense
        item: dict = {"id": r["id"], "seeded": bool(seeds)}
        for k in (2, 5):
            item[f"dense@{k}"], item[f"dense+ppr@{k}"] = recall_at(dense, gold, k), recall_at(fused, gold, k)
            totals[f"dense@{k}"] += item[f"dense@{k}"]
            totals[f"dense+ppr@{k}"] += item[f"dense+ppr@{k}"]
        per_item.append(item)
    # Paired bootstrap by question (the unit of sampling): both rankings are scored on the same resampled questions.
    mean = lambda xs: sum(xs) / len(xs)  # noqa: E731
    paired = {}
    for k in (2, 5):
        b = paired_bootstrap(per_item, mean, lambda u, k=k: u[f"dense@{k}"], lambda u, k=k: u[f"dense+ppr@{k}"], n=10000, seed=SEED)
        paired[f"recall@{k}"] = {"diff": round(b["diff"], 4), "ci95": [round(b["lo"], 4), round(b["hi"], 4)], "resamples": b["n"]}
    write("musique", {"split": "dev (answerable)", "n": len(subset), "seed": SEED, "ids_file": "eval/public/musique_dev_subset_ids.txt",
                      "models": {"embedding": settings.embedding_model}, "ppr_damping": d,
                      "questions_with_a_title_seed": seeded,
                      "recall": {k: round(v / len(subset), 4) for k, v in totals.items()},
                      "paired_bootstrap_dense_plus_ppr_minus_dense": paired, "per_item": per_item})


def graphrag_bench(corpus: Path, questions: Path, chunk: int = 1200, overlap: int = 200, k: int = 5) -> None:
    text = json.loads(corpus.read_text())[0]["context"]
    chunks = [text[i:i + chunk] for i in range(0, len(text), chunk - overlap)]
    emb = embedder()
    cvec = np.array(emb.encode(chunks))
    qs = json.loads(questions.read_text())
    words = [set(norm(c).split()) for c in chunks]
    by_type: dict[str, list[float]] = {}
    qvec = np.array(emb.encode([q["question"] for q in qs]))
    scored, verbatim, total = 0, 0, 0
    whole = norm(text)

    def gold_chunk(e: str) -> int:
        toks = set(e.split())
        return max(range(len(chunks)), key=lambda i: (len(toks & words[i]) / len(toks), -i))
    for q, v in zip(qs, qvec):
        try:
            evidence = ast.literal_eval(q["evidence"]) if isinstance(q["evidence"], str) else q["evidence"]
        except (ValueError, SyntaxError):
            evidence = [q["evidence"]]
        evidence = [norm(e) for e in evidence if norm(e)]
        if not evidence:
            continue
        scored += 1
        total += len(evidence)
        verbatim += sum(e in whole for e in evidence)
        top = set(int(i) for i in np.argsort(-(cvec @ v), kind="stable")[:k])
        found = sum(gold_chunk(e) in top for e in evidence)
        by_type.setdefault(q["question_type"], []).append(found / len(evidence))
    every = [x for xs in by_type.values() for x in xs]
    write("graphrag-bench", {"subset": "Medical", "questions": scored, "models": {"embedding": settings.embedding_model},
                             "chunking": {"chars": chunk, "overlap": overlap, "chunks": len(chunks)},
                             "gold": "lexical: chunk with the largest share of the evidence sentence's words",
                             "evidence_sentences": total, "evidence_verbatim_in_corpus": verbatim,
                             "evidence_recall_at_5": round(sum(every) / len(every), 4),
                             "by_question_type": {t: {"n": len(xs), "evidence_recall_at_5": round(sum(xs) / len(xs), 4)} for t, xs in sorted(by_type.items())},
                             "not_run": "generation metrics (answer accuracy, faithfulness) need a model judge; graph retrieval needs KG extraction"})


def main() -> None:
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("contractnli").add_argument("dir", type=Path)
    m = sub.add_parser("musique")
    m.add_argument("path", type=Path)
    m.add_argument("--n", type=int, default=500)
    g = sub.add_parser("graphrag-bench")
    g.add_argument("corpus", type=Path)
    g.add_argument("questions", type=Path)
    a = p.parse_args()
    if a.cmd == "contractnli":
        contractnli(a.dir)
    elif a.cmd == "musique":
        musique(a.path, a.n)
    else:
        graphrag_bench(a.corpus, a.questions)


if __name__ == "__main__":
    main()
