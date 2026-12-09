"""Load the help articles, ask the 21 test questions and check every answer.

    python3 test/run_demo.py [n8n_base_url]        default http://127.0.0.1:5678

While it runs, a listener on 127.0.0.1:8788 stands in for the Slack webhook, so
hand-off alerts are recorded too. Writes out/results.csv and out/alerts.json.
"""
import csv
import json
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5678").rstrip("/")
alerts = []


class AlertCatcher(BaseHTTPRequestHandler):
    def do_POST(self):
        alerts.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"ok")

    def log_message(self, *args):
        pass


def post(path, body):
    req = urllib.request.Request(BASE + path, json.dumps(body).encode(), {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=300) as resp:
        return json.loads(resp.read())


def check(case, got):
    """Return a list of problems; empty means the answer passed."""
    answer = got.get("output", "").lower()
    problems = []
    expect_docs = case["kind"] == "answer"
    expect_human = case["kind"] == "handoff"
    if case["kind"] != "handoff" and got.get("answered_from_docs") is not expect_docs:
        problems.append(f"answered_from_docs should be {expect_docs}")
    if got.get("needs_human") is not expect_human:
        problems.append(f"needs_human should be {expect_human}")
    for group in case.get("must", []):
        if not any(term.lower() in answer for term in group):
            problems.append(f"missing one of {group}")
    for term in case.get("must_not", []):
        if term.lower() in answer:
            problems.append(f"contains '{term}'")
    if case.get("source") and case["source"] not in got.get("sources", ""):
        problems.append(f"source should include '{case['source']}'")
    return problems


def main():
    server = HTTPServer(("127.0.0.1", 8788), AlertCatcher)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    docs = []
    for path in sorted((ROOT / "kb").glob("*.md")):
        text = path.read_text()
        docs.append({"title": text.splitlines()[0].lstrip("# ").strip(), "source": path.name, "text": text})
    print("knowledge base:", post("/webhook/kb-load", {"docs": docs}))

    rows = []
    for case in json.loads((ROOT / "test" / "questions.json").read_text()):
        start = time.time()
        got = post("/webhook/fernhill-support/chat",
                   {"action": "sendMessage", "sessionId": f"test-{case['id']}", "chatInput": case["question"]})
        problems = check(case, got)
        rows.append({"id": case["id"], "kind": case["kind"], "question": case["question"],
                     "passed": not problems, "answered_from_docs": got.get("answered_from_docs"),
                     "needs_human": got.get("needs_human"), "sources": got.get("sources", ""),
                     "seconds": round(time.time() - start, 1), "answer": got.get("output", ""),
                     "problems": "; ".join(problems)})
        print(f"{case['id']}  {case['kind']:<8} {'pass' if not problems else 'FAIL'}  {'; '.join(problems)}")

    time.sleep(3)  # hand-off alerts are sent just before the reply; give the last one a moment
    server.shutdown()

    out = ROOT / "out"
    out.mkdir(exist_ok=True)
    with open(out / "results.csv", "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    (out / "alerts.json").write_text(json.dumps(alerts, indent=2, ensure_ascii=False) + "\n")

    passed = sum(r["passed"] for r in rows)
    by_kind = {}
    for r in rows:
        ok, total = by_kind.get(r["kind"], (0, 0))
        by_kind[r["kind"]] = (ok + r["passed"], total + 1)
    handoffs = sum(r["needs_human"] is True for r in rows)
    print(f"\npassed {passed}/{len(rows)} · " + " · ".join(f"{k} {ok}/{n}" for k, (ok, n) in by_kind.items())
          + f" · hand-off alerts: {len(alerts)} (hand-offs: {handoffs})")
    sys.exit(0 if passed == len(rows) and len(alerts) == handoffs else 1)


if __name__ == "__main__":
    main()
