# Method card: Custody transfer

## Purpose

Moves or copies a case between folders or devices, or individual objects between cases, so that every recorded hash stays valid and the record shows who held custody and when. It does not protect a bundle in transit from being read; encryption of bundles is planned for the hardening phase.

## Method version

1.0.0 (Phase 1 extension, version 0.3.0).

## Model

1. A transfer begins with a `transfer.out` event in the source (mode `handoff` or `copy`).
2. A manifest lists every case file with its SHA-256 and size, and names the head event (which is the `transfer.out`).
3. Files are copied byte for byte into a staging folder beside the destination (or into a single ZIP bundle without compression), hashing as they go.
4. The staged copy is compared with the manifest and checked by the standalone verifier before it receives its final name. Nothing is ever overwritten.
5. Handoff: the receiving investigator's first event is `transfer.in`, naming the source event and the manifest hash. The verifier requires that a handoff is followed immediately by its receipt or by `transfer.abort`; anything else is reported as writing after handoff. The source becomes read-only.
6. Copy: the copy receives `COPY-NOTICE.json`, all its files become read-only, and the application refuses to write to it. The verifier reports any event recorded after the copy point.
7. Objects between cases: the source records `object.export`; the destination records an `ingest` with method `received` and a provenance block naming the source case, transfer and export event. The provenance can be checked against the source ledger.

## Assumptions

- Only one live copy of a case exists at any time. Handoffs and copy notices enforce this inside the application; outside it, forks are detected by comparing ledgers, not prevented.
- The receiving investigator's key was introduced in the case before a handoff.

## Inputs

A case (or objects in a case), a destination folder or bundle path, the mode, and the receiving signer.

## Outputs

A verified destination folder, `transfer.*` and `object.export` events, a manifest hash recorded at both ends.

## Uncertainty treatment

Not applicable; checks are binary.

## Known failure modes

- If a handoff bundle is aborted at the source and later imported anyway, both copies continue and the record forks. `compare_ledgers` reports this; the application cannot prevent it once the bundle exists.
- A bundle replaced wholesale by a consistent forgery (re-signed with a stolen key) is detected only against an external witness or anchor.
- Removing the source after a handoff is permanent; it is done only on request and only after the destination has verified.

## Validation evidence

T-CUSTODY-001 to T-CUSTODY-008 and T-INV-001 to T-INV-002, including injected corruption during copying, five forms of tampered bundle (altered object, path traversal, missing file, extra file, altered manifest), failed receipt with rollback, writing into a copy, and forged provenance.

## Change history

- 2026-12-05: Created with the file-management extension (version 0.3.0).
