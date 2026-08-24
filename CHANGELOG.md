# Changelog

## 0.2.1 — 2026-08-23

- Give exact photographic ancestor contexts such as `imagenes`, `Photos`, `Pictures`, `Camera`,
  `DCIM`, and `WhatsApp Images` priority over generic personal-source review for media files,
  while preserving document, screenshot, diagram, and bundle precedence.
- Add conservative valid-date parsing for dated IMG/VID, WhatsApp, and PhotoRoom filenames while
  retaining EXIF/QuickTime dates as the strongest chronological evidence.
- Add `scan --refresh-metadata` for physically unchanged compatible images/videos. It refreshes
  structured metadata, date, and classification without clearing or recalculating stored SHA256.
- Persist only an allowlist of useful EXIF fields and omit precise GPS coordinates; individual
  ExifTool/ffprobe failures remain non-fatal and both tools remain optional.
- Advance classifier fingerprint from `13` to `14`; SQLite remains schema v8.
- Add GitHub CI, publication metadata, repository hygiene, and release documentation; local
  configuration, databases, and generated reports remain excluded from version control.

## 0.2.0 — Stable classification baseline

- Reserve dated photo/video destinations for media supported by camera metadata, explicit
  camera/phone filenames, or an exact photographic folder context. Ambiguous images are
  intentionally sent to `00_PARA_REVISAR`.
- Classify Draw.io/VSDX and strongly named technical diagrams before media handling, with stable
  Architecture, DevOps, Networking, and Other groups under `03_TECNOLOGIA/Diagramas`.
- Separate explicit screenshots into `04_FOTOS_Y_VIDEOS/Capturas_Pantalla` and preserve trusted
  WhatsApp/PhotoRoom filename dates when richer metadata is absent.
- Protect `.app`, `static-website`, saved-web, and `package.json` project members as logical
  bundles: their children are excluded from duplicate groups and receive `SKIP_BUNDLE` plans.
- Route `.dmg` and `.pkg` files to `10_SOFTWARE_E_INSTALADORES/macOS` before technology keyword
  rules; archives remain unopened and require manual review.
- Add conservative technology-document and filename-only cloud/key credential groups without
  reading or logging sensitive file content.
- Keep ExifTool and ffprobe optional, reuse persisted structured metadata during reclassification,
  and avoid media probes for structurally identified diagrams, document images, and screenshots.
- Advance classifier fingerprint from `12` to `13`; SQLite remains schema v8.

## 0.1.17

- Add selective employment-entry and employment-exit context fallbacks for recognized documents
  below `documentos_ingreso` and `documentosretiro`, after stronger classifications run.
- Route specific police/judicial/procuraduría antecedent documents and ASO occupational medical
  orders into dedicated personal destinations.
- Recognize combined pension-and-cesantía filenames and bank-reference documents without
  weakening exact affiliation or financial rules.
- Keep ambiguous numeric, San Buenaventura certificate, and ZIP names in global review.
- Advance classifier fingerprint from `11` to `12`; SQLite remains schema v8.

## 0.1.16

- Recognize professional-card documents conservatively under personal COPNIA records without
  treating generic `tarjeta` or `profesional` tokens as sufficient evidence.
- Add explicit cesantías signals to pension/affiliation documents while preserving EPS, Sanitas,
  Colfondos, Porvenir, Colpensiones, and Protección behavior.
- Support issuer-suffixed compact laboral certificate filenames through an anchored
  `certificadolaboral` prefix rule.
- Add the specific `Arquitectura_Software` study subcategory while leaving either generic word
  alone unclassified.
- Advance classifier fingerprint from `10` to `11`; SQLite remains schema v8.

## 0.1.15

- Route exact signature filename tokens and `HV` resumes into the canonical personal-document
  hierarchy without allowing embedded-word matches.
- Add conservative destinations for income-tax declarations, tax certificates, and bank
  certificates using only specific filename/path phrases.
- Classify recovery-code and 1Password emergency-kit filenames under personal digital security
  without reading file contents or recording sensitive filename data in classification reasons.
- Add high-confidence subsidy-procedure routing and remove generic affiliation certificates as
  sufficient pension evidence while preserving explicit Colfondos, pension, Sanitas, and EPS
  matches.
- Advance classifier fingerprint from `9` to `10`; SQLite remains schema v8.

## 0.1.14

- Add conservative high-confidence personal-document rules for health/EPS affiliations,
  pension-fund affiliations, employment offers/contracts, occupational SST documents, and CVs.
- Recognize `AWS Certified ...` credentials consistently under personal professional AWS
  certifications while retaining exam/study guides in the global AWS study taxonomy.
- Recognize compact `ActaDeGrado` plus Pregrado signals and spreadsheet-based SST documents.
- Preserve exact-duplicate safety and retain each source row's strong semantic classification even
  when its verified published survivor currently has an inferior canonical location.
- Add false-positive coverage for generic format/work/contract terms, embedded `cv`, `pepsico`,
  and data-protection documents.
- Advance classifier fingerprint from `8` to `9`; SQLite remains schema v8.

## 0.1.13

- Detect the complete outer legacy HDV/LaTeX bundle root and mark every member `SKIP_BUNDLE`, even
  when identical canonical survivors exist; never emit per-file deletes for preserved bundles.
- Protect complete HTML plus `*_files` logical bundles and exclude bundle roots and descendants
  from empty-directory removal.
- Rebuild removable-directory selection from the expected post-plan filesystem: any `KEEP`,
  `MANUAL_REVIEW`, `SKIP_BUNDLE`, unmanaged/ignored file, or symlink blocks removal through its
  required ancestor chain.
- Preserve normal verified duplicate deletion and unique classified moves unchanged.
- Keep SQLite schema v8 and classifier fingerprint `8` unchanged.

## 0.1.12

- Add persistent post-reorganization consolidation plans and a dry-run-by-default `consolidate`
  workflow for legacy files and directories outside the canonical personal structure.
- Safely distinguish verified legacy duplicates, unique files to move, manual review, protected
  bundles, canonical survivors, and empty-directory candidates.
- Revalidate size/full SHA256 immediately before duplicate deletion and reuse verified no-overwrite
  internal MOVE behavior for unique files.
- Remove only directories proven empty at execution time, deepest first and exclusively with
  `rmdir`; canonical directories, symlinks, non-empty directories, and bundles remain protected.
- Add idempotent completion states and additive SQLite schema v7→v8 while preserving all scan,
  organization, cleanup, and operation history.
- Keep classification rules and fingerprint `8` unchanged.

## 0.1.11

- Add independent `duplicate-cleanup-plan` and dry-run-by-default `duplicate-cleanup` commands;
  deletion always requires an existing reviewed plan plus explicit `--execute`.
- Select one physically verified canonical per current exact `(size, SHA256)` group, prefer the
  organized structure, and exclude missing historical inventory paths.
- Reopen and fully revalidate canonical and duplicate immediately before unlink, without following
  symlinks; preserve the duplicate on every validation failure and restore it if the canonical
  disappears during deletion.
- Protect HDV/LaTeX, saved-web, and other preserved bundle assets from individual cleanup, retain
  review-destination groups for manual review, and never remove directories.
- Persist cleanup plans, items, initial/final states, timestamps, and errors in additive SQLite
  schema v7, with `duplicate_cleanup_plan_<PLAN_ID>.csv` audit reports.
- Keep classification rules and fingerprint `8` unchanged.

## 0.1.10

- Rank exact-duplicate canonicals during internal reorganization by already-organized status,
  strong classification evidence, confidence, non-review destination, specificity, semantic
  priority, and only then deterministic path characteristics.
- Ensure a source-context-only review copy cannot beat an identical specialized semantic copy and
  ensure every duplicate member references the same canonical source and destination.
- Mark equally ranked incompatible strong classifications as
  `CANONICAL_CLASSIFICATION_CONFLICT`, skip all movement for those groups, and generate a dedicated
  `duplicate_classification_conflicts_<PLAN_ID>.csv` audit report.
- Preserve v0.1.9 classification rules and classifier fingerprint `8`; SQLite remains schema v6
  with no migration.

## 0.1.9

- Make numbered canonical personal folders sticky unless a stronger semantic rule contradicts
  their location, including stable handling for images in `99_PARA_REVISAR`.
- Add conservative rules for utilities, generic degree acts, personal letters, work histories,
  exclusion/vaccine records, pension affiliations, and technical academic certificates.
- Prefer EXIF/media metadata, persisted media date, and modification time before filesystem birth
  time when assigning photo destinations.
- Replace the overlapping `REVIEW` summary with non-overlapping `LOW_CONFIDENCE_REVIEW`, counting
  only actionable copy/move rows and excluding duplicates/already-organized files.
- Advance the deterministic classifier fingerprint version to `8`, refreshing unchanged inventory
  without repeating metadata extraction. SQLite remains schema v6 with no destructive migration.

## 0.1.8

- Add explicit `INTERNAL_REORGANIZATION` plans for source trees below destination, with `MOVE` and
  `ALREADY_ORGANIZED` operations and frozen plan-only execution.
- Prefer atomic no-replace rename for same-filesystem moves; fall back on unsupported filesystems
  to verified copy-delete, preserving source on copy or verification failure.
- Prefer an already organized file as the canonical exact duplicate, retain all redundant sources,
  and generate an audit-only `duplicate_cleanup_candidates_<PLAN_ID>.csv` report.
- Add conservative personal-context classification for actas de grado, school records, utilities,
  personal letters, and Protección/pension certificates.
- Preserve coherent HDV LaTeX package trees and continue ignoring AppleDouble/system metadata.
- Add the additive SQLite schema v5→v6 migration for plan mode, move count, and already-organized
  count while retaining inventory and all historical audit data.

## 0.1.7

- Reuse persisted `(size, SHA256)` values during planning to publish one deterministic canonical
  file per exact-duplicate group and mark the rest as `EXACT_DUPLICATE`.
- Select canonicals by shallower path, then shorter path, then stable lexical order; equal content
  never receives `__001`, while same-name content with different hashes still does.
- Record canonical source/destination references, copy/duplicate/review counts, and avoided bytes
  in plans and CSV reports.
- Skip exact duplicates during dry-run and execution without deleting sources, including move mode.
- Recognize verified identical files already published in destination/master inventory.
- Add an additive SQLite schema v4→v5 migration preserving all historical data.

## 0.1.6

- Add deterministic semantic classification for scanned personal documents across PDF, office,
  and image formats, with semantic documents taking precedence over generic photo routing.
- Add the numbered personal-document hierarchy for identification, education, employment,
  professional credentials, CVs, services, insurance, administrative procedures, and review.
- Distinguish earned AWS certificates from AWS exam/study material and retain conservative
  behavior for ambiguous diplomas, utility terms, insurance terms, and ordinary photographs.
- Add personal-document source contexts and extensible YAML `personal_document_rules` without
  replacing built-in semantic, source-context, or generic keyword rules.
- Advance the classifier rules version to `6`, causing unchanged v0.1.5 inventory to be safely
  reclassified without repeating metadata extraction. SQLite schema version remains 4.

## 0.1.5

- Persist a stable classification fingerprint derived from classifier behavior, active keyword
  and source-context rules, and the confidence threshold.
- Reclassify physically unchanged files when their stored fingerprint is stale without re-running
  metadata extraction or reading file content.
- Record reclassified files in scan runs and display a dedicated `Reclassified` scan metric.
- Migrate schema v3 databases additively while preserving inventory, runs, plans, and operations.

## 0.1.4

- Classify documents and books under `books`, `book`, `libros`, `ebooks`, `biblioteca`,
  or `library` source folders as `11_LIBROS_Y_BIBLIOTECA` with an auditable context reason.
- Inherit source-folder context through nested directories using exact, case-insensitive folder
  name matching, without treating arbitrary PDFs as books.
- Add YAML `source_context_rules` that extend built-in folder contexts without replacing existing
  built-in keyword rules.

## 0.1.3

- Keep atomic, exclusive hard-link publication as the preferred copy path.
- Fall back on `ENOTSUP`/`EOPNOTSUPP` to an exclusive-create, flushed, size- and
  SHA256-verified copy from the verified staging file.
- Re-resolve publication-time collisions as exact duplicates or numbered names without
  overwriting existing files.
- Show execution errors in the CLI and include them in `errors.csv`.
- Allow plans completed with errors to retry only unfinished/error plan items.

## 0.1.2

- Give every scan a durable run ID and associate seen files without duplicating inventory rows.
- Require explicit `--run` or `--source` scope for planning and duplicate analysis.
- Give every organization plan an ID and require `organize --plan ID`.
- Preserve historical inventory and legacy plan rows while preventing them from leaking into new plans.
- Preserve relative source hierarchy for files routed to `00_PARA_REVISAR`.
- Exclude common removable-drive metadata and recognize saved HTML `_files` bundles.
- Distinguish duplicates inside a scope from comparisons against the master inventory.

## 0.1.1

- Add dynamic Rich scan progress with phase, source, current file, counters, size, and rate.
- Make scans resumable using canonical path, size, and `mtime_ns` without SHA256.
- Commit SQLite scan batches periodically and commit the active batch on handled Ctrl+C.
- Reuse one persistent ExifTool `-stay_open` process during a scan.
- Cache ffprobe availability and invoke it only for supported personal-video extensions.
- Add end-of-scan metadata and database performance metrics.
- Make CLI `--source` values exclusively override configured sources.
- Migrate v0.1.0 databases in place by adding `files.mtime_ns`; no rows are deleted.
