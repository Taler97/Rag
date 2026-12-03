---
title: traceRag Demo
emoji: 🔎
colorFrom: indigo
colorTo: blue
sdk: static
app_file: index.html
pinned: false
license: mit
short_description: A recorded-replay demo of traceRag's evidence-first RAG loop.
---

# traceRag Demo

A static, self-contained replay of real traceRag requests.

This Space does **not** call a live model. It shows recorded answers, citations,
gate decisions, and retrieval latency from the project’s evaluation traces, so the
demo is deterministic and costs nothing to host.

## What it demonstrates

- answer + citations;
- answerability gate (`full` / `partial` / `none`);
- trace timing;
- why traceRag is built for evidence and rollback, not just chat.

## Deploy

```bash
huggingface-cli repo create traceRag-demo --type space --space_sdk static
git clone https://huggingface.co/spaces/<your-user>/traceRag-demo
cp space/index.html space/README.md /path/to/traceRag-demo/
cd /path/to/traceRag-demo
git add . && git commit -m 'traceRag static demo' && git push
```

Or create the Space in the Hugging Face UI, choose **Static**, and upload
`space/index.html` and this README.

## Note

The replay data is curated from `bench/` traces. It is not production traffic
and it is not a live model evaluation.
