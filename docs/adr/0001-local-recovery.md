# 0001 · Local recovery without prior setup

status: proposed

Developers often need recovery after their first incident. Look for copies that already exist, offline and without installing hooks. Model observations separately from content and keep exact paths separate from guesses. Support read-only Git queries, editor history and optional agent records. Treat recorded operations as untrusted data. Never execute them. Do not modify the source tree or Git state. Export explicit selections under a fresh directory outside the project. Use a versioned JSON interface for agents and an optional self-contained report for humans.

The trade-off is incomplete coverage. If no source retained a copy, the tool cannot reconstruct it. Log formats and retention vary. Display the evidence and limitations with each result. Content-bearing reports and exports are private local artifacts.
