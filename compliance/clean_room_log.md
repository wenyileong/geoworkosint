# Clean-room log

First-party code is written from scratch. Third-party libraries are used only as declared dependencies (see `licence_register.csv`). This log records open-source projects or documents consulted for design ideas, and what was learned. Nothing is copied.

| Date | Consulted | What was learned | Copied? |
|---|---|---|---|
| 2026-12-05 | RFC 8785 (JSON Canonicalization Scheme) | Key ordering by UTF-16 code units; ECMAScript string escaping; number handling (avoided by forbidding floats) | No |
| 2026-12-05 | RFC 9162 (Certificate Transparency 2.0) | Merkle tree hash definition, domain-separated leaf and node prefixes, inclusion proof verification algorithm | No |
| 2026-12-05 | RFC 9943 (SCITT architecture) | Signed statements, transparency log and receipts as a model for the ledger | No |
| 2026-12-05 | RFC 3161 and the rfc3161-client documentation | Request and response structure; message imprint and nonce checks; library used as a declared dependency | No |
| 2026-12-05 | GeographicLib and PROJ documentation (geodesic problems, `topocentric` operation) | Frames and calling conventions of the wrapped libraries; reference values for tests | No |
| 2026-12-05 | Chocolatey shimgen documentation | Shims report their target with `--shimgen-help` without starting it | No |
| 2026-12-05 | The author's own International Tax Network Lab and A-share Company Intelligence interfaces | Shared look (colours, layout, components), locale files with fallback, reading modes, local server protections, and the interactions every chart should offer; the chart runtime here is written afresh | No (design only; the colour values and CSS variable names are the author's own suite conventions) |
| 2026-12-05 | GDAL, pyogrio and rasterio documentation (drivers, virtual file systems, configuration options) | Restricting drivers by extension; disabling remote file access in the worker | No |
| 2026-12-05 | RFC 7946 (GeoJSON) | GeoJSON coordinates are WGS84 longitude and latitude | No |
