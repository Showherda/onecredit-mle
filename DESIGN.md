# Design

> **Draft.** We will further refine this document before submitting.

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
| Search | Exact cosine search in pgvector, with no vector index | At 2,000 companies, comparing against every one is cheap and never misses a match, even after filtering. An approximate index can miss matches, especially with many identical vectors |
| Tied scores | Order tied companies by a hash of both registration numbers | Many companies share a description. Ordering ties by registration number left 915 of 1,992 active companies (46%) out of every other company's top 10. With the hash, none were left out on this feed, and each page stays the same between requests. A very large group of identical companies could still leave some out |
| Service | FastAPI, `asyncpg` and plain Structured Query Language (SQL) | Small surface, one main table |

### Embedding model

The service uses `intfloat/multilingual-e5-small`: it lists Malay, produces 384 dimensions, is MIT (Massachusetts Institute of Technology) licensed, and was the fastest of the three compared. As its authors advise for comparing similar texts, every input gets the `query: ` prefix, and vectors are normalised. `BAAI/bge-m3` takes no prefix.

`just compare` runs the comparison on a laptop central processing unit:

| Measure | `e5-small` | `e5-base` | `bge-m3` |
|---|---|---|---|
| Dimensions | 384 | 768 | 1024 |
| English and Malay translations ranked first, of 36 | 36 | 36 | 36 |
| Same industry in the top 5 | 79.0% | 79.7% | 76.3% |
| Same business elsewhere beats a different business in the same place, English | 99.9% | 100.0% | 79.0% |
| The same, Malay | 95.7% | 97.3% | 86.8% |
| Milliseconds to embed one text | 24 | 57 | 186 |

- **Translations:** 18 sentence pairs, searched in both directions. All three got every one right, so this test was too easy to separate them.
- **Industry:** each of 172 distinct feed descriptions against the others. Industry labels in the feed are imperfect.
- **Business against place:** made-up descriptions such as "Operating cafes and coffee shops in Ipoh", combining six businesses and six places per language. `bge-m3` was swayed by the place name noticeably more often.

**Choice: keep `e5-small`.** `e5-base` scored slightly higher, by margins too small to trust on test sets this size, and took more than twice as long with vectors twice the size. `bge-m3` was slower and scored lower on this data. These are small, hand-written tests, not a measure of recommendation quality against real user judgements.

Each model has its own vector column, so all three can be stored at once and the service can switch between them without re-embedding. By default only the serving model is computed.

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
- A time more than a day in the future is wrong, so the message is rejected. Otherwise one mistyped year would block every later change to that company.
- An upsert newer than a struck-off event restores the company.
- Industry and state are optional and used for display only.
- Descriptions are short. A repeated phrase is reduced to one copy, and anything over 1,000 characters is cut, as a safeguard against unvalidated input. Name, state and industry are cut at 200 characters for the same reason.

## Testing

`just test` runs the automated tests. Database tests use a separate `companies_test` database, a stand-in for the embedding model, and no queue.

- **Parsing:** each kind of unusable or messy message, and the whole feed.
- **Consumer:** every arrival order of a few messages, duplicates, retry on a database failure, and the whole feed loaded, replayed and loaded backwards with identical results.
- **Service:** ranking, ties (including that every company in a large tie is recommended somewhere), exclusions, the result limit and each error.

Checked by hand with the real model:

- Consuming the whole feed from the queue took about 15 seconds, with the model already downloaded.
- The consumer was killed partway (835 companies stored) and restarted. It finished with 2,000 companies and 32 rejected rows.
- Service responses took 15 to 25 milliseconds on a laptop, and it recovered after a database restart.
- With the consumer running, RabbitMQ was restarted: it reconnected by itself and consumed a replay of the feed. With Postgres stopped, a replay stayed on the queue while the consumer retried, and was consumed after Postgres returned. The stored companies were unchanged throughout.

Not tested: Linux or macOS, and a machine with nothing downloaded. Recommendation quality has no automated test.

## At 10 times the volume

- Run several consumers. The guarded upsert keeps concurrent writes safe.
- Embed and write in batches, and reuse vectors for identical text.
- Measure query latency. If exact search becomes too slow, add an approximate vector index (Hierarchical Navigable Small World), then check how many true matches it misses and that filtering still returns enough results.
- Add read replicas, or a short-lived cache of results if reads become the limit.
- Monitor queue depth, consumer errors and the rate of rejected messages.

## What's left

- Final revision of this document.
- Judge recommendation quality properly: have people rate the results for a sample of companies, and compare models on those ratings.
- Future improvement, not planned for this version: categorise companies across several columns (such as industry, sub-industry and business activity) and use them to narrow the search space before semantic search. This needs reliable categories first, because `industry` is sometimes missing or wrong in the feed, and a strict filter would hide good matches.
- Future improvement, not planned for this version: if descriptions become longer, summarise them with a large language model (LLM) application programming interface (API) call before embedding, instead of cutting them off. The consumer would do this once per distinct text, never during a page load. It adds cost, delay and a dependency that can fail, and the summaries would need checking for accuracy. This assignment excludes paid APIs, so it stays a design idea.

## Artificial intelligence (AI) tools

Claude Code was used to read the brief, profile the feed, review the provided code, research embedding models, troubleshoot local setup, and draft the plan and this document. It also wrote the configuration, message parser, database schema, consumer, service, tests and model comparison script, including the comparison's English and Malay test sentences, and ran checks against the local setup. This list will be updated as work continues.
