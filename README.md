# Model Council

**Three models debate. One verdict.**

A single AI model can be confidently wrong. Model Council asks three models the
same hard question **independently** — no model sees another's answer — shows
where they disagree, and a judge model adjudicates one verdict with reasons.

Built for indie developers and solo builders facing decisions that are expensive
to reverse: rewrites, pricing, architecture, killing a feature.

Created for [Merry Shipmas](https://merryshipmas.com) — Open Build main track
with the Nebius power-up.

## How it works

```
question ──► ┌─ Model A (The Pragmatist)     ─┐
             ├─ Model B (The Skeptic)         ├─► divergence analysis ─► Judge ─► verdict
             └─ Model C (The Systems Thinker) ─┘
                    (parallel, isolated)
```

1. The question is sent to three panel models **in parallel**, each with a
   different lens (pragmatism, skepticism, systems thinking). They never see
   each other's answers, so agreement means something.
2. Each answer is structured: stance, reasoning, biggest risk, confidence.
3. The backend computes divergence signals — confidence spread, shared terms,
   and each model's signature terms (highlighted in the UI).
4. A judge model receives the finished answers, identifies the real
   disagreement, and rules. It is instructed not to average.
5. If one panel model fails or times out, the council continues with the rest.

## Run it locally

Zero dependencies — Python 3.10+ standard library only.

```bash
git clone <this-repo>
cd model-council
python3 server.py
# open http://127.0.0.1:8765
```

With no API key configured, the server runs in **mock mode**: deterministic
demo answers so the full flow (parallel panel → divergence → verdict) works
offline for demos and UI development. The UI labels mock mode clearly.

## Go live with Nebius

The backend speaks the OpenAI-compatible `/chat/completions` API, so Nebius
AI Studio works out of the box:

```bash
export LLM_API_KEY="<your Nebius AI Studio key>"
export LLM_BASE_URL="https://api.studio.nebius.com/v1"
export LLM_MODELS="meta-llama/Meta-Llama-3.1-70B-Instruct,Qwen/Qwen2.5-72B-Instruct,deepseek-ai/DeepSeek-V3"
export LLM_JUDGE_MODEL="meta-llama/Meta-Llama-3.1-70B-Instruct"
python3 server.py
```

Any other OpenAI-compatible endpoint works the same way — just change
`LLM_BASE_URL` and the model names.

### Configuration

| Variable          | Default                                            | Meaning                                  |
| ----------------- | -------------------------------------------------- | ---------------------------------------- |
| `PORT`            | `8765`                                             | HTTP port                                |
| `LLM_API_KEY`     | _(empty → mock mode)_                              | API key for the inference endpoint       |
| `LLM_BASE_URL`    | `https://api.studio.nebius.com/v1`                 | OpenAI-compatible base URL               |
| `LLM_MODELS`      | Llama-3.1-70B, Qwen2.5-72B, DeepSeek-V3            | Comma-separated panel models (first 3)   |
| `LLM_JUDGE_MODEL` | First panel model                                  | Model that adjudicates                   |
| `LLM_TIMEOUT`     | `60`                                               | Per-call timeout in seconds              |
| `LLM_MOCK`        | _(unset)_                                          | Set to `1` to force mock mode            |

See `.env.example`. Never commit a real key — `.env` is git-ignored.

## API

```bash
curl -s localhost:8765/api/health
curl -s localhost:8765/api/council -H 'Content-Type: application/json' \
  -d '{"question":"Should we rewrite the monolith in Rust?"}'
```

Response: `answers[]` (stance / reasoning / risk / confidence / latency /
key terms, or an isolated per-model error), `divergence`
(confidence spread, shared and signature terms), and `verdict`
(decision, why, key disagreement, judge confidence).

## Project layout

```
server.py            # stdlib HTTP server, panel orchestration, judge, mock mode
static/index.html    # single-page UI, no build step
.env.example         # configuration template (no secrets)
```

## Deploying a public demo

Any host that runs Python works: a small VPS, Fly.io, Render, Railway, or a
container. Set the environment variables above, run `python3 server.py`, and
put it behind HTTPS. The server is stateless; questions are not stored.

## Roadmap

- Streaming answers per councillor
- Bring-your-own panel (pick models and lenses)
- Shareable verdict pages
- Cost/latency budget per council session

## License

MIT
