# Method card: Audit ledger

## Purpose

Records every action taken in a case so that a third party can check, without trusting this software, that the record has not been altered, that each action is attributable to a key holder, and (from the last externally anchored checkpoint backwards) that no event has been removed. It does not prove that the actions recorded were correct, competent or complete; it proves only what was recorded and by whom.

## Method version

Ledger event schema `ledger.event/1`; method version 1.0.0 (Phase 1).

## Model

1. Each event is a JSON object. Floating-point numbers are forbidden; decimal values are carried as strings. Integers must lie within plus or minus (2^53 - 1).
2. The event is serialised with the JSON Canonicalization Scheme (RFC 8785). Because floats are excluded, canonicalisation reduces to: object keys sorted by their UTF-16 code units, no insignificant whitespace, and ECMAScript string escaping.
3. `event_hash` = SHA-256 of the canonical serialisation of the event with `event_hash` and `signature` removed.
4. Each event carries `prev_hash`, the `event_hash` of the previous event (64 zeros for event 0), forming a hash chain.
5. The actor signs the message `b"geoworkosint/ledger-event/v1\x00" || event_hash_bytes` with Ed25519. The domain prefix prevents a signature from being reused in another context.
6. Event 0 (`case.create`) is self-signed and introduces the creator's public key. Further keys are introduced by `key.create` events signed by an already active key, and withdrawn by `key.revoke`. A key may sign only events after its introduction and before its revocation.
7. A `checkpoint` event at sequence n records the Merkle tree hash (RFC 9162, SHA-256, leaf prefix 0x00, node prefix 0x01) over the `event_hash` values of events 0 to n-1.
8. An `anchor` event records an RFC 3161 time-stamp token over a checkpoint root, or the failure to obtain one.

## Assumptions

- SHA-256 is collision resistant. If broken, hash-chain integrity fails; the schema allows a second digest for algorithm agility in the vault.
- Ed25519 private keys are held only by the named user. If a key is shared or stolen, attribution fails for events signed with it.
- The time-stamping authority's key was not compromised at the time of stamping. If it was, the time attestation for that checkpoint fails, but chain integrity is unaffected.
- System clocks may be wrong. `time_utc` values are the workstation's claim; only anchored checkpoints give independent time evidence.

## Inputs

Actions performed through the application: ingestion, viewing, tombstoning, key management, configuration changes, checkpoints and anchors.

## Outputs

An append-only SQLite database, a JSON Lines mirror, and a verification report (text and JSON) from the standalone verifier.

## Uncertainty treatment

Not applicable to integrity checks, which are binary. Time evidence is bounded: an event is proved to have existed no later than the time of the first anchored checkpoint covering it.

## Known failure modes

- Truncation of events after the last anchored checkpoint cannot be detected. The verifier reports how many events are unanchored.
- A party holding all signing keys can rewrite unanchored history.
- Database triggers that block updates can be removed by anyone with file access; they guard against accidents, not attackers. Detection comes from the hashes and signatures.
- If the JSON Lines mirror and the database diverge, the verifier reports the divergence; it does not decide which is authentic.

## Validation evidence

T-LEDGER-001 to T-LEDGER-012 and T-VERIFY-001 to T-VERIFY-002 in the test suite, including property-based tamper tests and cross-checking the first-party canonicaliser against an independent RFC 8785 implementation.

## Change history

- 2026-12-05: Method card created (Phase 0).
