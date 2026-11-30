# c2j question-set

Use the direct `op: git+https://github.com/colony-2/askme.git//ops/question-set@<full-commit>` selector. The worker needs Unix Python 3.11+ and verified HTTPS access to the reviewed OpenAI-compatible `/chat/completions` endpoint. No Ask server, database or Python dependencies are needed. Allow at least 25 minutes at the recipe node: the default start window is 600 seconds, but it can be configured up to 1,200 and an admitted request has its own 120-second deadline.

Use either `documents` (inline, suitable for synthetic inputs) or `documents_file` (a trusted **stored** artifact ref from the recipe's artifact map), never both. The artifact is UTF-8 JSON with an array of `{name, content}` objects, just like `documents`. Provide 1–12 uniquely named `.md` documents, no more than 120,000 characters per document or 200,000 in total. Staged JSON must fit within 3 MiB. `title` is optional. The op has no private-file fallback: pass the stored reference, not a path or external URL. Use c2j workers that support `x-c2j-artifact-file`. Restrict artifact and result access, and enforce endpoint egress in the worker; a provider receives the source text, and the adapter cannot prevent a c2j preparer from fetching an external ref before validation.

| Field | Tenant default | Fallback |
| --- | --- | --- |
| `model` | `context.config.ask_model` | Required; no demo model |
| `api_key` | `context.secrets.ask_api_key` | Required; grant only this secret, or bind it explicitly from the authorized recipe |
| `api_base_url` | `context.config.ask_api_base_url` | `https://api.openai.com/v1` |
| `provider` | `context.config.ask_provider` | Metric alias `openai` at the default URL; otherwise `openai_compatible` |
| `cache_mode` | `context.config.ask_cache_mode` | `auto`; use `implicit` to omit explicit cache fields, or `explicit` for a reviewed compatible provider |

`exploration` accepts `depth` (default 3, `0..6`), `target_questions` (64, `8..256`), `max_questions` (256, `16..256`), `max_requests` (48, `2..96`), `timeout_seconds` (600, `30..1200`), and `token_targets` (optional positive safe integers keyed by `input`, `cached_input`, `output`). The target cannot exceed `max_questions`. Each request, including audit and repair, uses the same start gate. The last request may cross a time or token target and still be applied. Unknown targeted usage prevents another request. Cached input is a subset of total input, not an extra charge. Prefix reuse does not guarantee provider cache hits.

Read `outputs.packet` as `InterviewPacketV1`. `questions` are topologically ordered; `requires` contains all `question_id`/`option_id` assignments that must be true together. `exploration` describes scope, shortened paths, audit acceptance, known token totals and missing counts. `budget_limit` is successful, even for an empty bank. `local_validated` describes structure, not semantic coverage. Do not request new questions to continue a path. Response and validation failures are nonzero and have no promised packet; normal exit still emits known `llm_tokens_total` counters labeled by `provider`, `model`, and `token_type`. A killed worker may not report usage. See the [example external recipe](../../tests/integration/ask-op-consumer.yaml).
