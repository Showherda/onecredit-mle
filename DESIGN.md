# Design

```
Registry feed → RabbitMQ (company-events) → consumer → Postgres + pgvector ← service ← portal
```

The consumer embeds and stores in the background. The service only reads stored data and vectors, so a page load never waits for the embedding model.

## What the feed contains

2,518 messages describing 2,000 companies.

- 37 are unusable: 5 invalid JavaScript Object Notation (JSON), 6 not an object, 10 without a valid registration number, 7 without `updatedAt`, 9 where `data` is not an object. Rejecting them loses no company.
- Registration numbers and state names vary in case and spacing, and timestamps come in four formats.
- 68 lines are exact duplicates, and 66 companies have messages out of time order.
- Descriptions mix English and Malay, with only 177 distinct ones. 39 companies have none.

## Decisions

| Area | Decision | Reason |
|---|---|---|
| Storage | One `companies` table keyed by normalised registration number | One current record per company |
| Ordering and duplicates | A write applies only if it is at least as new as what is stored. Details and struck-off status each keep their own time | Safe for duplicates and late messages, in one atomic statement. With one shared time, a strike-off arriving first would discard an older upsert and leave the company without details |
| Bad messages | Save to `rejected_messages` with the reason, once per `message_id`, then acknowledge | Nothing is silently dropped or retried forever. The queue cannot take dead-letter arguments |
| Temporary failures | Wait 5 seconds, then return the message to the queue | An outage must not turn good messages into rejects |
| Throughput | One message at a time. Each distinct text is embedded once per run | Simple, and descriptions repeat heavily |
| Struck-off companies | Keep them, never recommend them, but still show their own similar companies | A closed company is not a useful lead, but its page stays |
| Missing description | Embed name and industry instead | Every company gets a vector |
| Search | Exact cosine search in pgvector, with no vector index | Cheap at 2,000 companies and never misses a match, even after filtering. An approximate index can, especially with many identical vectors |
| Tied scores | Order ties by a hash of both registration numbers | Ordering them by registration number left 915 of 1,992 active companies (46%) out of every other company's top 10. With the hash, none were left out on this feed, and each page is stable between requests. A very large group of identical companies could still leave some out |
| Service | FastAPI, `asyncpg` and plain Structured Query Language (SQL) | Small surface, one main table |

## Embedding model

All three candidates are open source and run on a laptop central processing unit. `just compare` produced:

| Measure | `multilingual-e5-small` | `multilingual-e5-base` | `bge-m3` |
|---|---|---|---|
| Dimensions | 384 | 768 | 1024 |
| English and Malay translations ranked first, of 36 | 36 | 36 | 36 |
| Same industry in the top 5 | 79.0% | 79.7% | 76.3% |
| Same business elsewhere beats another business in the same place: English | 99.9% | 100.0% | 79.0% |
| The same: Malay | 95.7% | 97.3% | 86.8% |
| Milliseconds to embed one text | 24 | 57 | 186 |

The tests use 18 hand-written sentence pairs (too easy to separate the models), 172 distinct feed descriptions (with imperfect industry labels), and made-up "business in place" phrases.

**Choice: `intfloat/multilingual-e5-small`** (MIT, Massachusetts Institute of Technology, licence). `e5-base` scored slightly higher, by margins too small to trust here, at over twice the time and vector size. `bge-m3` was slower, scored lower on this data and was swayed more by place names. These small tests do not measure recommendation quality as users would judge it.

The e5 models get the `query: ` prefix their authors advise, and all vectors are normalised. Each model has its own column, so the service can switch between stored models without re-embedding. `google/embeddinggemma-300m` was ruled out for its gated download and Gemma terms.

## Service responses

`GET /companies/{registration_number}/similar?limit=10` returns each similar company's registration number, name, industry, state and score, most similar first. `limit` is 1 to 50. Database connections and queries time out after 3 seconds.

| Case | Response |
|---|---|
| Badly formed registration number or limit | 422 |
| Unknown company | 404 |
| Struck-off company | 200 with its similar companies |
| Known company with no embedding | 200 with an empty list |
| Database unavailable (the service still starts) | 503 |

## Assumptions

- A time without a timezone is Malaysian time (+08:00). Read that way, such messages sit within 10 minutes of their neighbours.
- A message without `updatedAt` cannot be ordered, so it is rejected. In this feed, all such messages are placeholders named "Unknown".
- A time more than a day in the future is wrong and rejected. Otherwise one mistyped year would block every later change to that company.
- "Latest" means the newest `updatedAt`, not the latest arrival. For equal times, the later arrival wins.
- An upsert newer than a strike-off restores the company.
- Each upsert is a full snapshot of the company. A field missing from a newer upsert clears the stored value.
- Industry and state are optional and for display only.
- To guard against unvalidated input, a repeated phrase in a description is reduced to one copy, descriptions are cut at 1,000 characters, and other text fields at 200.

## Testing

`just test` covers parsing (each kind of bad message and the whole feed), the consumer (every mix of upserts and strike-offs over three messages in every arrival order, equal times, duplicates, concurrent writes, retries, and the feed loaded, replayed and loaded backwards with identical results) and the service (ranking, ties, exclusions, limits and errors). It uses a separate database, a stand-in model and no queue.

Checked by hand with the real model and queue:

- The feed was consumed in about 15 seconds (model already downloaded).
- A consumer killed partway finished correctly after a restart.
- The consumer recovered from RabbitMQ and Postgres outages without losing messages, and the service recovered from a Postgres restart.
- Service responses took 15 to 25 milliseconds.

## At 10 times the volume

- Run several consumers. Concurrent writes are tested within one process, but not with several consumers reading the queue.
- Embed and write in batches, and reuse stored vectors across restarts and consumers.
- Measure query latency, which grows with the number of companies. If exact search is too slow, add an approximate index (Hierarchical Navigable Small World) and check how many true matches it misses.
- Add read replicas or a short-lived result cache if reads become the limit.
- Monitor queue depth, consumer errors and the rejection rate.

## What's left

Known gaps:

- Recommendation quality is unjudged. People should rate results for a sample of companies.
- A bug that fails on one particular message would retry it and hold up the queue until fixed.
- Outage logs are noisy, and there is no monitoring.
- Nothing warns if the consumer is not computing the serving model, which leaves results empty.
- Changing the schema needs a reset, and a running service errors if its tables are removed.
- Not tested on Linux, macOS or a machine with nothing downloaded.

Later ideas, not built:

- Use reliable categories to narrow the search before comparing vectors. Today `industry` is sometimes missing or wrong, so filtering on it would hide good matches.
- If descriptions grow long, stop cutting them: the e5 models read at most 512 tokens. Either split the text into chunks (average their vectors, which is simple but blurs distinct activities, or store each and score a company by its best match, which needs a new table), or summarise it first with a large language model (LLM) application programming interface (API) call, once per distinct text and with accuracy checks. Paid APIs are excluded here.

## Artificial intelligence (AI) tools

Claude Code was used to read the brief, profile the feed, review the provided code, research models, troubleshoot setup, plan, write the code, tests and comparison script (including its English and Malay test sentences), run checks and draft this document. I directed the work one step at a time, made the main design choices, and reviewed each step.
