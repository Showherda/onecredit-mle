# Design

> **Draft.** We will further refine this document before submitting. The consumer, service and tests are written. Run instructions and the model comparison are still to come.

## Overview

```
Registry feed → RabbitMQ (company-events) → consumer → Postgres + pgvector ← service ← portal
```

The consumer writes in the background. The service only reads stored data and vectors, so a page load never waits for the embedding model.

## What the feed contains

2,518 messages describing 2,000 companies.

- 37 messages are unusable: 5 invalid JavaScript Object Notation (JSON), 6 not an object, 10 without a valid registration number, 7 without `updatedAt`, 9 where `data` is not an object. Rejecting them loses no company.
- Registration numbers vary in case and spacing. Timestamps come in four formats. State names vary in case.
- 68 lines are exact duplicates, and 66 companies have messages that arrive out of time order.
- 39 companies have no business description in any usable message.
- Descriptions mix English and Malay. There are only 177 distinct ones.

## Decisions

| Area | Decision | Reason |
|---|---|---|
| Storage | One `companies` table keyed by normalised registration number | One current record per company |
| Ordering and duplicates | A write applies only if its `updatedAt` is at least as new as what is stored. Company details and struck-off status each keep their own time | Handles duplicates and late messages in one atomic statement. With one shared time, a strike-off arriving first would discard an older upsert, leaving a company with no details |
| Bad messages | Save to a `rejected_messages` table with the reason, once per `message_id`, then acknowledge | Nothing is silently dropped or retried forever. The queue cannot take dead-letter arguments |
| Temporary failures | Wait 5 seconds, then return the message to the queue | A database outage must not turn good messages into rejects. Limitation: a bug that fails on one particular message would retry it, and hold up the queue, until fixed. It is logged each time |
| Consumer throughput | One message at a time. Each distinct text is embedded once per run | Simple, and most messages need no new embedding because descriptions repeat |
| Struck-off companies | Keep the row, exclude from other companies' recommendations, still return their own similar companies | A closed company is not a useful lead, but it stays visible on the portal. A late, older upsert cannot revive it |
| Missing description | Embed name and industry instead | No company is lost from recommendations |
| Search | Exact cosine search in pgvector, with no vector index. Ties broken by registration number | At 2,000 companies, comparing against every one is cheap and never misses a match, even after filtering. An approximate index can miss matches, especially with many identical vectors. Many companies share a description, so ties are likely |
| Service | FastAPI, `asyncpg` and plain Structured Query Language (SQL) | Small surface, one main table |

### Embedding model

We will build with `intfloat/multilingual-e5-small`: it lists Malay, produces 384 dimensions, runs on a laptop central processing unit and is MIT (Massachusetts Institute of Technology) licensed. As its authors advise for comparing similar texts, every input gets the `query: ` prefix, and vectors are normalised.

Planned comparison before the final choice: `multilingual-e5-small`, `multilingual-e5-base` and `BAAI/bge-m3`. Each model has its own vector column, so all three can be stored at once and the service can switch between them without re-embedding. By default only the serving model is computed. Results to be added here.

Considered and rejected: `google/embeddinggemma-300m`, because the download is gated and its license is Google's Gemma terms.

## Service responses

`GET /companies/{registration_number}/similar?limit=10` returns each similar company's registration number, name, industry, state and similarity score, most similar first. `limit` is 1 to 50. The service starts even if the database is down, and gives up on a database connection or query after 3 seconds.

| Case | Response |
|---|---|
| Badly formed registration number or limit | 422 |
| Unknown company | 404 |
| Struck-off company | 200 with its similar companies |
| Known company with no embedding | 200 with an empty list |
| Database unavailable | 503 |

## Assumptions

- A timestamp without a timezone is Malaysian time (+08:00). In this feed, such messages sit within 10 minutes of their neighbours under that reading.
- A message without `updatedAt` cannot be ordered, so it is rejected. All such messages in this feed are placeholders named "Unknown".
- "Latest information" means the newest `updatedAt`, not the latest arrival. For equal timestamps, the later arrival wins.
- An upsert newer than a struck-off event restores the company.
- Industry and state are optional and used for display only.
- Descriptions are short. A repeated phrase is reduced to one copy, and anything over 1,000 characters is cut, as a safeguard against unvalidated input. Name, state and industry are cut at 200 characters for the same reason.

## Testing

`just test` runs the automated tests. Database tests use a separate `companies_test` database, a stand-in for the embedding model, and no queue.

- **Parsing:** each kind of unusable or messy message, and the whole feed.
- **Consumer:** every arrival order of a few messages, duplicates, retry on a database failure, and the whole feed loaded, replayed and loaded backwards with identical results.
- **Service:** ranking, ties, exclusions, the result limit and each error.

Checked by hand with the real model: consuming the whole feed from the queue (about 15 seconds with the model already downloaded), service responses of 15 to 25 milliseconds on a laptop, and recovery after a database restart.

Not tested: the queue connection dropping, and stopping the consumer partway through. Recommendation quality has no automated test.

## At 10 times the volume

- Run several consumers. The guarded upsert keeps concurrent writes safe.
- Embed and write in batches, and reuse vectors for identical text.
- Measure query latency. If exact search becomes too slow, add an approximate vector index (Hierarchical Navigable Small World), then check how many true matches it misses and that filtering still returns enough results.
- Add read replicas, or a short-lived cache of results if reads become the limit.
- Monitor queue depth, consumer errors and the rate of rejected messages.

## What's left

- Run instructions.
- Model comparison.
- Final revision of this document.
- Future improvement, not planned for this version: categorise companies across several columns (such as industry, sub-industry and business activity) and use them to narrow the search space before semantic search. This needs reliable categories first, because `industry` is sometimes missing or wrong in the feed, and a strict filter would hide good matches.
- Future improvement, not planned for this version: if descriptions become longer, summarise them with a large language model (LLM) application programming interface (API) call before embedding, instead of cutting them off. The consumer would do this once per distinct text, never during a page load. It adds cost, delay and a dependency that can fail, and the summaries would need checking for accuracy. This assignment excludes paid APIs, so it stays a design idea.

## Artificial intelligence (AI) tools

Claude Code was used to read the brief, profile the feed, review the provided code, research embedding models, troubleshoot local setup, and draft the plan and this document. It also wrote code and tests: the configuration, message parser, database schema, consumer, service and tests, and ran checks against the local setup. This list will be updated as work continues.
