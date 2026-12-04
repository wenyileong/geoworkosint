# Clean-room log

First-party code is written from scratch. Third-party libraries are used only as declared dependencies (see `licence_register.csv`). This log records open-source projects or documents consulted for design ideas, and what was learned. Nothing is copied.

| Date | Consulted | What was learned | Copied? |
|---|---|---|---|
| 2026-12-05 | RFC 8785 (JSON Canonicalization Scheme) | Key ordering by UTF-16 code units; ECMAScript string escaping; number handling (avoided by forbidding floats) | No |
| 2026-12-05 | RFC 9162 (Certificate Transparency 2.0) | Merkle tree hash definition, domain-separated leaf and node prefixes, inclusion proof verification algorithm | No |
| 2026-12-05 | RFC 9943 (SCITT architecture) | Signed statements, transparency log and receipts as a model for the ledger | No |
| 2026-12-05 | RFC 3161 and the rfc3161-client documentation | Request and response structure; message imprint and nonce checks; library used as a declared dependency | No |
