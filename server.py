#!/usr/bin/env python3
"""Model Council — three models answer independently, one judge adjudicates.

Zero dependencies: Python 3.10+ standard library only.

Modes:
  mock  (default when no API key): deterministic demo answers, full flow works offline.
  live  : calls any OpenAI-compatible /chat/completions endpoint (e.g. Nebius AI Studio).

Configuration via environment variables — see README.md / .env.example.
Never hard-code a real API key in this file.
"""
import hashlib
import json
import os
import re
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
STATIC = ROOT / "static"

PORT = int(os.environ.get("PORT", "8765"))
BASE_URL = os.environ.get("LLM_BASE_URL", "https://api.studio.nebius.com/v1").rstrip("/")
API_KEY = os.environ.get("LLM_API_KEY", "").strip()
MODELS = [m.strip() for m in os.environ.get(
    "LLM_MODELS",
    "meta-llama/Meta-Llama-3.1-70B-Instruct,Qwen/Qwen2.5-72B-Instruct,deepseek-ai/DeepSeek-V3",
).split(",") if m.strip()]
JUDGE_MODEL = os.environ.get("LLM_JUDGE_MODEL", MODELS[0] if MODELS else "")
TIMEOUT = float(os.environ.get("LLM_TIMEOUT", "60"))
MOCK = os.environ.get("LLM_MOCK", "").strip().lower() in ("1", "true", "yes") or not API_KEY

PERSONAS = [
    {"name": "The Pragmatist", "lens": "shipping, cost, and what breaks first in production"},
    {"name": "The Skeptic", "lens": "hidden assumptions, failure modes, and what the question leaves out"},
    {"name": "The Systems Thinker", "lens": "second-order effects, incentives, and long-term structure"},
]

PANEL_SYSTEM = (
    "You are one member of a model council. Answer the user's hard question independently. "
    "Be concrete and decisive. Structure your answer as:\n"
    "STANCE: <one short sentence with your bottom line>\n"
    "REASONING: <3-5 sentences of key reasoning>\n"
    "RISK: <the biggest risk or unknown in your own answer>\n"
    "CONFIDENCE: <integer 0-100>"
)

JUDGE_SYSTEM = (
    "You are the judge of a model council. Several models answered the same question "
    "independently. Do not just average them. Identify where they genuinely disagree, "
    "decide which reasoning is strongest, and give one adjudicated verdict. Structure:\n"
    "VERDICT: <one or two sentences, the decision>\n"
    "WHY: <3-5 sentences explaining the adjudication>\n"
    "DISAGREEMENT: <the single most important point of disagreement and how you resolved it>\n"
    "CONFIDENCE: <integer 0-100>"
)


# ---------------------------------------------------------------- live calls

def call_model(model: str, system: str, user: str) -> str:
    payload = json.dumps({
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "temperature": 0.4,
    }).encode()
    req = urllib.request.Request(
        f"{BASE_URL}/chat/completions",
        data=payload,
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {API_KEY}"},
    )
    with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
        data = json.load(resp)
    return data["choices"][0]["message"]["content"].strip()


# ---------------------------------------------------------------- mock mode

def _seed(text: str, salt: str) -> int:
    return int(hashlib.sha256((salt + "|" + text).encode()).hexdigest()[:8], 16)


def mock_answer(question: str, idx: int) -> str:
    """Deterministic, persona-flavoured demo answer. Clearly labelled as mock in the UI."""
    p = PERSONAS[idx % len(PERSONAS)]
    conf = 55 + _seed(question, p["name"]) % 40
    topic = question.strip().rstrip("?").strip()
    if len(topic) > 90:
        topic = topic[:90] + "…"
    templates = [
        (
            f"STANCE: Start with the smallest version that answers \"{topic}\" in production, "
            "measure for two weeks, then decide with data instead of debate.\n"
            "REASONING: The expensive part is rarely the first implementation, it is operating "
            "the wrong abstraction for a year. A thin slice keeps the blast radius small, gives "
            "real usage numbers, and preserves the option to reverse. Most teams overestimate "
            "switching cost and underestimate the cost of waiting.\n"
            "RISK: A thin slice can look successful while hiding the scaling problem that "
            "actually matters.\n"
            f"CONFIDENCE: {conf}"
        ),
        (
            f"STANCE: Do not commit yet — \"{topic}\" hides an assumption that will decide the "
            "outcome, and nobody has tested it.\n"
            "REASONING: The question frames a choice between options, but the real variable is "
            "usually an unmeasured constraint: workload shape, failure tolerance, or who "
            "maintains this at 3 a.m. Until that is named, every option looks reasonable and "
            "the decision is theatre. Spend one day falsifying the load-bearing assumption.\n"
            "RISK: Analysis paralysis. A cheap test must have a deadline or it becomes delay.\n"
            f"CONFIDENCE: {conf}"
        ),
        (
            f"STANCE: Optimise for the system you will have in two years, not the one in "
            f"\"{topic}\" today.\n"
            "REASONING: Decisions compound through incentives: whatever you make easy will be "
            "done more, whatever you make observable will be managed. The locally optimal "
            "answer often creates a coupling that taxes every future change. Prefer the option "
            "that keeps boundaries clean and failure domains separate, even at higher upfront cost.\n"
            "RISK: Over-engineering for a future that may never arrive.\n"
            f"CONFIDENCE: {conf}"
        ),
    ]
    return templates[idx % len(templates)]


def mock_verdict(question: str, answers: list[dict]) -> str:
    confs = [a["confidence"] for a in answers if a.get("confidence") is not None]
    avg = round(sum(confs) / len(confs)) if confs else 60
    return (
        "VERDICT: Run the smallest production test that can falsify the load-bearing "
        "assumption, with a two-week deadline and a pre-agreed decision rule.\n"
        "WHY: The Pragmatist is right that waiting is expensive, and the Skeptic is right "
        "that the untested assumption decides everything. A time-boxed experiment satisfies "
        "both: it ships something real while directly measuring the constraint the Systems "
        "Thinker worries will compound. Decide the reversal criteria before you start, not after.\n"
        "DISAGREEMENT: Speed versus certainty. Resolved by making the test itself the "
        "shipping step, so speed produces the missing evidence instead of competing with it.\n"
        f"CONFIDENCE: {min(avg + 8, 95)}"
    )


# ---------------------------------------------------------------- parsing

def parse_sections(text: str, keys: list[str]) -> dict:
    out = {}
    pattern = re.compile(r"^(" + "|".join(keys) + r")\s*:\s*", re.MULTILINE)
    parts = pattern.split(text)
    # parts: [prefix, KEY, body, KEY, body, ...]
    for i in range(1, len(parts) - 1, 2):
        out[parts[i].lower()] = parts[i + 1].strip()
    if not out:
        out[keys[0].lower()] = text.strip()
    conf = out.pop("confidence", None)
    m = re.search(r"\d{1,3}", conf or "")
    out["confidence"] = max(0, min(100, int(m.group()))) if m else None
    return out


STOP = set("the a an and or of to in is are be for on with that this it as at by from "
           "stance reasoning risk confidence verdict why disagreement".split())


def key_terms(text: str, n: int = 6) -> list[str]:
    words = re.findall(r"[a-z][a-z\-]{3,}", text.lower())
    freq = {}
    for w in words:
        if w not in STOP:
            freq[w] = freq.get(w, 0) + 1
    return [w for w, _ in sorted(freq.items(), key=lambda kv: -kv[1])[:n]]


def divergence(answers: list[dict]) -> dict:
    ok = [a for a in answers if a["status"] == "ok"]
    confs = [a["confidence"] for a in ok if a.get("confidence") is not None]
    term_sets = [set(a["key_terms"]) for a in ok]
    shared = set.intersection(*term_sets) if len(term_sets) > 1 else set()
    unique = []
    for i, ts in enumerate(term_sets):
        others = set.union(*[t for j, t in enumerate(term_sets) if j != i]) if len(term_sets) > 1 else set()
        unique.append(sorted(ts - others)[:4])
    return {
        "confidence_spread": (max(confs) - min(confs)) if len(confs) > 1 else 0,
        "shared_terms": sorted(shared)[:6],
        "unique_terms": unique,
    }


# ---------------------------------------------------------------- council

def run_council(question: str) -> dict:
    started = time.time()
    panel = MODELS[:3] if MODELS else ["mock-a", "mock-b", "mock-c"]
    while len(panel) < 3:
        panel.append(panel[-1])

    def one(idx: int, model: str) -> dict:
        persona = PERSONAS[idx % len(PERSONAS)]
        t0 = time.time()
        try:
            if MOCK:
                time.sleep(0.35 + 0.25 * idx)  # let the UI show parallel progress
                raw = mock_answer(question, idx)
            else:
                raw = call_model(
                    model,
                    PANEL_SYSTEM + f"\nYour lens: {persona['lens']}.",
                    question,
                )
            parsed = parse_sections(raw, ["STANCE", "REASONING", "RISK", "CONFIDENCE"])
            return {
                "index": idx, "model": model, "persona": persona["name"],
                "status": "ok", "latency_ms": round((time.time() - t0) * 1000),
                "key_terms": key_terms(raw), **parsed,
            }
        except Exception as exc:  # one model failing must not sink the council
            return {
                "index": idx, "model": model, "persona": persona["name"],
                "status": "error", "error": f"{type(exc).__name__}: {exc}"[:300],
                "latency_ms": round((time.time() - t0) * 1000),
                "key_terms": [], "confidence": None,
            }

    answers: list[dict] = [None] * 3  # type: ignore[list-item]
    with ThreadPoolExecutor(max_workers=3) as pool:
        futures = {pool.submit(one, i, m): i for i, m in enumerate(panel)}
        for fut in as_completed(futures):
            answers[futures[fut]] = fut.result()

    ok = [a for a in answers if a["status"] == "ok"]
    verdict = None
    if ok:
        try:
            if MOCK:
                raw_v = mock_verdict(question, ok)
            else:
                transcript = "\n\n".join(
                    f"[{a['persona']} / {a['model']}]\nSTANCE: {a.get('stance','')}\n"
                    f"REASONING: {a.get('reasoning','')}\nRISK: {a.get('risk','')}\n"
                    f"CONFIDENCE: {a.get('confidence')}"
                    for a in ok
                )
                raw_v = call_model(
                    JUDGE_MODEL, JUDGE_SYSTEM,
                    f"Question: {question}\n\nIndependent answers:\n{transcript}",
                )
            verdict = {"model": "mock-judge" if MOCK else JUDGE_MODEL,
                       **parse_sections(raw_v, ["VERDICT", "WHY", "DISAGREEMENT", "CONFIDENCE"])}
        except Exception as exc:
            verdict = {"model": JUDGE_MODEL, "status": "error",
                       "error": f"{type(exc).__name__}: {exc}"[:300], "confidence": None}

    return {
        "question": question,
        "mode": "mock" if MOCK else "live",
        "answers": answers,
        "divergence": divergence(answers),
        "verdict": verdict,
        "elapsed_ms": round((time.time() - started) * 1000),
    }


# ---------------------------------------------------------------- HTTP

class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        print(f"{self.address_string()} {fmt % args}")

    def _json(self, code: int, obj: dict):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path in ("/", "/index.html"):
            page = (STATIC / "index.html").read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(page)))
            self.end_headers()
            self.wfile.write(page)
        elif self.path == "/api/health":
            self._json(200, {
                "ok": True,
                "mode": "mock" if MOCK else "live",
                "models": MODELS[:3],
                "judge_model": JUDGE_MODEL,
                "base_url": BASE_URL,
            })
        else:
            self._json(404, {"error": "not found"})

    def do_POST(self):
        if self.path != "/api/council":
            return self._json(404, {"error": "not found"})
        try:
            length = int(self.headers.get("Content-Length", "0"))
            data = json.loads(self.rfile.read(length) or b"{}")
            question = str(data.get("question", "")).strip()
        except (ValueError, json.JSONDecodeError):
            return self._json(400, {"error": "invalid JSON body"})
        if not question:
            return self._json(400, {"error": "question is required"})
        if len(question) > 4000:
            return self._json(400, {"error": "question too long (max 4000 chars)"})
        self._json(200, run_council(question))


if __name__ == "__main__":
    mode = "MOCK (no API key — demo answers)" if MOCK else f"LIVE via {BASE_URL}"
    print(f"Model Council on http://127.0.0.1:{PORT}  mode={mode}")
    print(f"Panel: {MODELS[:3]}  Judge: {JUDGE_MODEL}")
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
