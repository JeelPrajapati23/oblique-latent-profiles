"""Export cached runs + profiles into demo/data.json for the interactive demo page (extension step 5).

No new retrieval or LLM calls: everything comes from the masked run files in runs/<task>/ and the profile cache.
Checks that RRF over the four saved component runs reproduces the saved E4 run before exporting it.

Math: all 151 queries. Writing: 40 queries (the 20 where E4 beats BM25-t most, 20 where it loses most), because
Writing snippets are long and the page has to stay small.
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from obliq.data import ROOT, load_task
from obliq.fusion import rrf
from obliq.npeval import _ranked, ndcg
from obliq.profiles import VLLMBackend, load_profiles, strip_math_query, variant_name
from obliq.runs import load_run

LLM = "Qwen/Qwen2.5-7B-Instruct-AWQ"
COMPONENTS = {
    "math": ["bm25_text_word", "qwen3-0.6b_text_none", "bm25_profile_word", "qwen3-0.6b_profile_query"],
    "writing": ["bm25_text_split", "qwen3-0.6b_text_none", "bm25_profile_word", "qwen3-0.6b_profile_query"],
}
LABELS = ["BM25 · text", "Dense · text", "BM25 · profile", "Dense · profile"]
TOP, TEXT_CHARS, N_WRITING = 10, {"math": 900, "writing": 700}, 20


def export(name: str) -> dict:
    task = load_task(name)
    comps = [load_run(name, c) for c in COMPONENTS[name]]
    e4 = load_run(name, "E4_RRF_all_4_k_60")
    fused = rrf(comps)
    for q in list(e4)[:20]:
        assert _ranked(fused[q])[:TOP] == _ranked(e4[q])[:TOP], f"RRF does not reproduce saved E4 for {q}"
    ranked = {"c": [{q: _ranked(r.get(q, {})) for q in task.queries} for r in comps],
              "e4": {q: _ranked(e4.get(q, {})) for q in task.queries}}
    dv = qv = variant_name(name, LLM, VLLMBackend.decoding)
    dprof, qprof = load_profiles(name, dv, "doc"), load_profiles(name, qv, "query")
    dev = set(json.loads((ROOT / "splits" / f"{name}.json").read_text())["dev"])

    def score(lst, q, qrels):
        return round(ndcg(lst, qrels[q], 10), 4) if qrels and q in qrels else None

    qids = sorted(task.qrels)
    if name == "writing":  # E4 vs BM25-t, the strongest single Writing baseline
        delta = {q: ndcg(ranked["e4"][q], task.qrels[q]) - ndcg(ranked["c"][0][q], task.qrels[q]) for q in qids}
        order = sorted(qids, key=lambda q: -delta[q])
        qids = sorted(set(order[:N_WRITING] + order[-N_WRITING:]))

    docs_needed, queries = set(), []
    for q in qids:
        gold = task.qrels[q]
        pool = (task.qrels_pool or {}).get(q, {})
        lists = [r[q] for r in ranked["c"]] + [ranked["e4"][q]]
        for lst in lists:
            docs_needed.update(lst[:TOP])
        docs_needed.update(gold)
        pos = [{d: i + 1 for i, d in enumerate(lst)} for lst in lists]
        text = task.queries[q]
        queries.append({
            "id": q, "split": "dev" if q in dev else "test",
            "text": strip_math_query(text) if name == "math" else text,
            "profile": qprof[q],
            "lists": [lst[:TOP] for lst in lists],
            "ndcg": {"gold": [score(lst, q, task.qrels) for lst in lists],
                     "pool": [score(lst, q, task.qrels_pool) for lst in lists] if task.qrels_pool else None},
            "gold": sorted(gold),
            "pool": sorted(set(pool) - set(gold)),
            # rank of every gold doc in each list (None = beyond the 1,000 retrieved)
            "goldRanks": {d: [p.get(d) for p in pos] for d in sorted(gold)},
        })
    for qd in queries:
        docs_needed.update(qd["pool"])
    cut = TEXT_CHARS[name]
    docs = {d: {"t": task.corpus[d][:cut] + ("…" if len(task.corpus[d]) > cut else ""), "p": dprof[d]}
            for d in sorted(docs_needed)}
    # Only keep pooled ids that appear in some list on the page (the rest is never shown).
    shown = {d for qd in queries for lst in qd["lists"] for d in lst}
    for qd in queries:
        qd["pool"] = [d for d in qd["pool"] if d in shown]
    docs = {d: v for d, v in docs.items() if d in shown or any(d in qd["gold"] for qd in queries)}

    means = {}
    for lab in ("gold", "pool"):
        qr = task.qrels if lab == "gold" else task.qrels_pool
        if qr:
            means[lab] = [round(sum(ndcg(lst[q], qr[q]) for q in qr) / len(qr), 3)
                          for lst in ranked["c"] + [ranked["e4"]]]
    return {"labels": LABELS + ["E4 · RRF of all 4"], "components": COMPONENTS[name] + ["E4_RRF_all_4_k_60"],
            "nQueries": len(task.qrels), "nDocs": len(task.corpus), "means": means,
            "queries": queries, "docs": docs}


if __name__ == "__main__":
    out = {"math": export("math"), "writing": export("writing")}
    for t, d in out.items():
        print(t, len(d["queries"]), "queries", len(d["docs"]), "docs, means", d["means"])
    path = ROOT / "demo" / "data.json"
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(path, f"{path.stat().st_size / 1e6:.2f} MB")
    # Inline the data into the page so it is a single self-contained file.
    src = (ROOT / "demo" / "demo.src.html").read_text(encoding="utf-8")
    page = src.replace("__DATA__", path.read_text(encoding="utf-8").replace("</", "<\\/"))
    html = ROOT / "demo" / "profile_explorer.html"
    html.write_text(page, encoding="utf-8")
    print(html, f"{html.stat().st_size / 1e6:.2f} MB")
