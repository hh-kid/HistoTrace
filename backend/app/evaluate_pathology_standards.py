"""Evaluate the live Nexent index on versioned pathology retrieval questions."""

import argparse
import getpass
import http.cookiejar
import json
from pathlib import Path
from statistics import mean
from urllib.request import HTTPCookieProcessor, Request, build_opener

from app.index_pathology_standards import CORPUS

QUESTIONS = CORPUS.with_name("standards-retrieval-questions.json")
WEIGHTS = {"lexical": 1.0, "hybrid": 0.5}


def evaluate(index, email, password):
    client = build_opener(HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def post(path, payload):
        request = Request("http://127.0.0.1:3000/api" + path,
                          data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                          headers={"Content-Type": "application/json"})
        with client.open(request, timeout=45) as response:
            return json.load(response)

    post("/user/signin", {"email": email, "password": password})
    questions = json.loads(QUESTIONS.read_text(encoding="utf-8"))
    rows = []
    for question in questions:
        ranked = {}
        for mode, weight in WEIGHTS.items():
            response = post("/indices/search/hybrid", {
                "index_names": [index], "query": question["query"], "top_k": 4, "weight_accurate": weight,
            })
            ranked[mode] = [item["filename"].removesuffix(".md") for item in response["results"]]
        rows.append({**question, "ranked": ranked})

    summary = {}
    for mode in WEIGHTS:
        ranks = [next((i for i, item in enumerate(row["ranked"][mode], 1) if item in row["relevant"]), 0)
                 for row in rows]
        summary[mode] = {
            "queries": len(ranks), "top1_hits": ranks.count(1), "top3_hits": sum(1 <= rank <= 3 for rank in ranks),
            "mrr_at_4": round(mean(1 / rank if rank else 0 for rank in ranks), 4),
        }
    return {"settings": {"weights_accurate": WEIGHTS, "top_k": 4}, "summary": summary, "queries": rows}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("index")
    parser.add_argument("email")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = evaluate(args.index, args.email, getpass.getpass("Nexent password: "))
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result["summary"], ensure_ascii=False, indent=2))
