# Quality score

Graded per domain and layer. Updated when a plan completes. Grades: A (tested, documented, no known
debt), B (tested, minor debt), C (works, gaps), D (scaffold), – (not started).

| Area | Grade | Notes |
| --- | --- | --- |
| Docs and map | B | Link-checked by `scripts/check_docs.py`; generated docs drift-checked by `tests/store/test_durability.py` |
| Contracts and layers | B | Frozen pydantic contracts; layering and confinement enforced by `tests/structure/` |
| Identity | C | Email/password and provider linking tested; the OAuth adapters themselves are untested against real providers (plan-03). Company sign-in tested with a real ID token over HTTP and run against a local Keycloak (plan 13); no other issuer tried |
| Conversations and chat | B | Reply pipeline tested with the scripted backend; streamed live through the engine (evidence 2026-10-19) |
| Context window | B | Derived from the smallest advertised window; output reserve capped at half the window; dropped turns reported; token estimate approximate (T1) |
| Billing (two books) | B | Retail exact and property-tested for chat and images; network cost read from the engine (D29), failed paid replies included; the app's own probes are not in the ledger (T6) |
| Admin | C | Routes and permissions tested; image counts shown; no quotas (phase 2) |
| Images (model-driven) | B | Tool loop, pricing, retention and the route tested; shown live through the app; one image model, no editing |
| Jobs in every mode | B | Settling tested at every point a process can stop, on SQLite and on builder-core's real engine over fakes; nothing run live, and no browser test (plan 12) |
| Store and migrations | B | Contract suite runs on SQLite and the in-memory fake; migration drift test |
| HTTP and SSE | B | Routes, CSRF, ownership and the SSE frame format tested |
| UI | C | Builds, typed, zod at the boundary; the chat page, voice controller and jobs pages tested in jsdom; verified in a real browser by hand; no automated browser test yet |
| Deploy and images | B | The full stack ran end to end with paid replies (evidence 2026-10-19); first-run script not yet exercised (T5) |
| Streaming (builder-core) | B | Merged in builder-core and pinned (D2); every reply uses it |

## Test coverage

`uv run pytest --cov --cov-report=json && uv run python scripts/check_coverage.py`. The total floor is in
`pyproject.toml`; per-layer floors in `scripts/check_coverage.py` protect the layers that guard money and
correctness. Do not lower a floor to make a change pass.
