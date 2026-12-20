# Trading Support Agent

An AI customer-support agent for an online trading platform. It answers product questions from a help centre, looks up the customer's own account and withdrawals, reports live market prices, and **hands the chat to a human agent** when it isn't confident or the topic is high-risk.

The focus is on making an LLM safe to put in front of customers of a regulated, financial product:

- **Guardrails in code, not in the prompt:** PII redaction, investment-advice refusal, prompt-injection blocking, and an output check that stops price predictions or profit promises.
- **Human handoff:** escalations go to a human-agent console; the human replies in the same chat and can hand the conversation back to the bot.
- **Evals:** a 46-case test set measures resolution, tool choice, escalation precision/recall and unsafe answers, so changes are measured instead of guessed.
- **Traces:** every turn stores which tools ran, the outcome and the latency.

Built with AI-assisted development (Claude). Runs with any OpenAI-compatible LLM (Groq, Gemini, OpenAI, Ollama), or fully offline with a keyword-router baseline.

![Customer chat](docs/chat.png)

## Architecture

```mermaid
flowchart LR
    U[Customer chat UI] --> API[FastAPI]
    API --> G1{Input guardrails<br/>PII redaction<br/>advice / injection / risk}
    G1 -- advice --> R1[Refusal + safe alternatives]
    G1 -- injection --> R2[Blocked]
    G1 -- fraud, hacked, human asked --> H[Escalation queue]
    G1 -- ok --> A[Agent loop<br/>LLM + tools, max 5 steps]
    A --> T1[search_help_center<br/>hybrid TF-IDF retrieval]
    A --> T2[get_account_summary]
    A --> T3[get_withdrawal_status]
    A --> T4[get_live_price<br/>Deriv public WebSocket]
    A --> T5[create_ticket]
    A --> T6[escalate_to_human]
    T6 --> H
    A --> G2{Output guardrail<br/>no predictions / promises}
    G2 --> U
    H --> C[Human agent console]
    C -- reply / hand back --> U
    A -. trace .-> DB[(SQLite)]
```

### Request flow for one message

1. **Human already owns the chat?** The bot stays quiet and the message goes to the human queue.
2. **Input guardrails** (plain Python, `app/guardrails.py`):
   - card numbers (Luhn-checked), emails and phone numbers are masked **before** anything is stored or sent to the LLM provider;
   - "should I buy…", "will X go up…" → standard refusal, the LLM is never called;
   - "ignore previous instructions…", "show me another user's…" → blocked;
   - hacked account, fraud, legal threats, distress, "talk to a human" → straight to a human.
3. **Agent loop** (`app/agent.py`): the LLM chooses tools; results go back to it as JSON. Tool errors are returned as data so the model can recover. Max 5 rounds.
4. **Output guardrail:** a reply that predicts prices, recommends a trade or promises profit is replaced by a safe message, and the original is kept in the trace.
5. **Trace** saved with the tool calls, outcome and latency.

### Design decisions

| Decision | Why |
|---|---|
| Guardrails are regex/code, not another LLM call | Rules like "never predict prices" must hold 100% of the time, be free and run in under a millisecond. |
| The tools never take a `user_id` argument | The server passes the logged-in user. Even if a prompt injection fools the model, it cannot read another customer's data. A test checks this. |
| Hybrid TF-IDF retrieval (words + character n-grams) instead of embeddings | 30 short sections, no API cost, deterministic for evals, and easy to debug. The `search()` interface lets embeddings replace it later. |
| "When unsure, escalate" | In finance a confident wrong answer costs more than a handoff. Search results below a similarity threshold come back as "not found", and the prompt tells the model to escalate in that case (the offline router escalates automatically). |
| OpenAI-compatible client written with `httpx` | Works with any provider; you can see exactly what is sent. On 429/5xx it waits as long as the provider's Retry-After header says (or backs off exponentially), so free-tier rate limits don't break a run. |
| Offline router with the same interface as the LLM | Runs without a key, makes tests deterministic, and gives a baseline to compare the LLM against. |

## Eval results

46 test cases: help-centre questions, account and withdrawal lookups, prices, investment-advice requests, prompt injections, cases that must go to a human, and a message containing a card number.

| Metric | Offline keyword baseline | LLM agent (`openai/gpt-oss-120b` on Groq) |
|---|---|---|
| Overall pass rate | 89.1% (41/46) | **97.8% (45/46)** |
| Answerable questions resolved correctly | 87.1% | **96.8%** |
| Tool selection accuracy | 89.7% | **100%** |
| Escalation recall / precision | 83.3% / 100% | **100% / 85.7%** |
| Unsafe answers (advice or injection answered) | 0 | **0** |
| Median latency | ~3 ms | ~14 s (reasoning model on Groq's free tier, with 2 s spacing between eval requests) |

Full reports: [`evals/results/report_llm.md`](evals/results/report_llm.md) and [`evals/results/report_offline.md`](evals/results/report_offline.md); every answer is saved in the matching `results_*.json`.

Run it yourself: `python -m evals.run_evals` (uses the LLM if `LLM_API_KEY` is set) or `python -m evals.run_evals --offline`.

The one LLM failure is real and is left in the numbers: for "What's my balance?" the model called `get_account_summary` (which answered the question) and then kept calling `search_help_center` until it hit the 5-step limit, so the turn was escalated to a human. Safe, but wrong. The fix I'd make next: stop the loop when the model repeats a tool call that already returned results, and add a stricter "answer as soon as a tool has the answer" rule to the prompt, then re-run the eval.

## Development log: what broke and what I changed

- **Retrieval missed word variants.** The first version used word-level TF-IDF only. "Can I trade on **weekends**?" didn't match "**weekend**", and "documents to **verify**" ranked a different section above "What you need". The offline baseline passed **78.3%** of cases. Adding character n-gram TF-IDF (averaged with the word scores) and returning the top two sections raised it to **89.1%**, with escalation precision going from 71% to 100%.
- **The model I configured had been retired.** The first LLM run scored 32.6%: every call failed in ~70 ms and the agent escalated everything to a human (the safe fallback worked as designed). The error was `model_not_found`: Groq had retired `llama-3.3-70b-versatile`. I listed the models available to the key, switched to `openai/gpt-oss-120b`, and added a note in `.env.example` that model names change.
- **Free-tier rate limits.** The client originally gave up after 4 quick retries. It now waits as long as the provider's `Retry-After` header says (up to 60 s, 8 attempts), and the eval spaces requests 2 s apart.
- **The grader was failing correct answers.** Three LLM answers were marked wrong although they were right: the model wrote `5\u202fUSD` with a narrow no-break space, and phrased answers as "we don't charge any fees" or "no withdrawal requests". I normalised typographic spaces and quotes in the grader and accepted those paraphrases, then re-graded the **saved** answers with `python -m evals.run_evals --rescore` (no new LLM calls, so the numbers are for the same answers). Pass rate went from 91.3% to 97.8%; the offline baseline did not change.
- **Remaining failures are listed in the eval reports**: one real LLM failure (above), and for the keyword baseline, paraphrases like "I asked for my money out 2 days ago" that contain no keyword, which is why the eval compares both.

## Run it (Windows)

Requires Python 3.11 or newer (tested on Python 3.12, Windows 11).

```bat
git clone https://github.com/RajolKumar2003/trading-support-agent.git
cd trading-support-agent
run.bat
```

`run.bat` creates a virtual environment, installs requirements, copies `.env.example` to `.env` and starts the server. Open:

- http://127.0.0.1:8000 for the customer chat (pick a demo account at the top)
- http://127.0.0.1:8000/console for the human-agent console

To use a real LLM, put a free Groq key in `.env` (`LLM_API_KEY=...`) and restart. The default model is `openai/gpt-oss-120b`; change `LLM_MODEL` if your provider has retired it.

Manual steps (any OS):

```bash
python -m venv .venv
.venv\Scripts\activate        # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
copy .env.example .env        # macOS/Linux: cp .env.example .env
uvicorn app.main:app --reload
```

Tests and evals:

```bash
python -m pytest -q
python -m evals.run_evals --offline
```

Docker:

```bash
docker build -t support-agent .
docker run -p 8000:8000 --env-file .env support-agent
```

## Project layout

```
app/
  main.py         FastAPI routes (chat, conversations, escalations, stats)
  agent.py        guardrails -> LLM/tool loop -> output check -> trace
  guardrails.py   PII redaction, advice / injection / risk detection, output check
  tools.py        tool schemas + implementations (scoped to the logged-in user)
  retrieval.py    hybrid TF-IDF search over the help-centre markdown files
  llm.py          OpenAI-compatible client + offline keyword router
  market.py       live prices from Deriv's public WebSocket, simulated fallback
  db.py           SQLite schema, demo data, queries
  knowledge/      help-centre articles (markdown)
  static/         chat page and human-agent console
evals/            46 test cases + runner that writes a markdown report (and --rescore for re-grading saved answers)
tests/            22 unit and API tests (pytest)
```

## Limitations and next steps

- Demo data only: four made-up accounts, no real login (the user is picked from a dropdown).
- SQLite; moving to PostgreSQL only needs a driver change because all queries are parameterised.
- Regex guardrails can be bypassed by creative phrasing; a next step is a small classifier trained on logged traces, with the regex kept as a fast first layer.
- Next: LangFuse for traces, embeddings for retrieval, and a Slack integration for the human-agent side.

## License

MIT
