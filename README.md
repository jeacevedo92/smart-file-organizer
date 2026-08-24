# Smart File Organizer

[![CI](https://github.com/jeacevedo92/smart-file-organizer/actions/workflows/ci.yml/badge.svg)](https://github.com/jeacevedo92/smart-file-organizer/actions/workflows/ci.yml)

Smart File Organizer (`sfo`) is a conservative, auditable Python CLI for inventorying,
classifying, and organizing large personal file collections. Version 0.2.1 refines the stable
classification baseline and uses deterministic rules only: no AI, filename similarity,
perceptual hashing, or automatic deletion.

Ambiguous files are intentionally sent to `00_PARA_REVISAR`. The stable baseline prioritizes
precision and structural safety over classifying every file.

> **Always keep a backup before reorganizing important files.**

## Features

- Recursive streaming scan of one or more sources
- Dynamic progress with source, phase, current file, throughput, and metadata metrics
- Incremental resume using canonical path, size, and nanosecond modification time
- Isolated scan runs and organization plans with durable IDs
- Directory pruning before excluded trees are traversed
- Filesystem, MIME, ExifTool, and ffprobe metadata (external tools are optional)
- SQLite audit database and CSV reports
- Deterministic classification with configurable confidence threshold
- Exact duplicate detection: equal size **and** equal SHA256
- Collision-safe organization plans and atomic, verified copies
- Dry-run by default for every workflow capable of changing files
- Explicit, separately reviewed plans for duplicate cleanup and consolidation
- Symlinks are never followed by default

## Safety principles

Normal scanning, planning, and duplicate detection never alter source files. Organization uses
copy mode by default and dry-run unless `--execute` is explicit. A real copy is written to a
temporary file, flushed, size-checked, and SHA256-checked. Publication first uses an atomic,
exclusive hard link. Filesystems that reject hard links with `ENOTSUP`/`EOPNOTSUPP` use an
exclusive-create copy from that verified temporary file, followed by another size and SHA256
verification. Existing targets are never overwritten; different content receives `__001`,
`__002`, and so on. Internal move mode uses an atomic no-replace rename where the platform
supports it. When the filesystem rejects that operation, it uses verified copy-delete and removes
the source only after destination size and SHA256 verification succeeds.

Only equal-size files with the same SHA256 are reported as exact duplicates. Duplicate detection
never deletes files. Cleanup is a separate, fail-closed workflow that requires a persisted plan,
manual review, and explicit `--execute`.

## Requirements

- Python 3.11 or newer
- Optional: [ExifTool](https://exiftool.org/) for image metadata
- Optional: `ffprobe` from FFmpeg for video metadata

Missing optional tools produce warnings and scanning continues with filesystem dates.
ExifTool runs as one persistent `-stay_open` process per scan instead of one process per image.

## Installation

```bash
git clone https://github.com/jeacevedo92/smart-file-organizer.git
cd smart-file-organizer
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
sfo --help
```

For development:

```bash
python -m pip install -e '.[dev]'
pytest
ruff check .
```

## Quick start (safe temporary fixture)

Never begin with an important drive. Create a fictitious fixture first:

```bash
mkdir -p /tmp/sfo-test/source/AWS /tmp/sfo-test/destination
printf 'fictional course notes\n' > '/tmp/sfo-test/source/AWS/SAA-C03 notes.txt'
cp '/tmp/sfo-test/source/AWS/SAA-C03 notes.txt' '/tmp/sfo-test/source/copy.txt'
```

Create `/tmp/sfo-test/config.yaml`:

```yaml
sources:
  - /tmp/sfo-test/source
destination: /tmp/sfo-test/destination
database: /tmp/sfo-test/state/organizer.db
reports_directory: /tmp/sfo-test/state/reports
confidence_threshold: 0.90
hash_chunk_size_mb: 8
exclude:
  directories: []
  directory_names: [.smart-file-organizer, .git, node_modules, .venv, __pycache__]
  extensions: [.iso]
  calculate_hash_larger_than_mb: false
  max_hash_size_mb: 10240
```

Then run the read-only workflow:

```bash
sfo scan --config /tmp/sfo-test/config.yaml
# Assume scan printed "Scan run: 1"
sfo duplicates --config /tmp/sfo-test/config.yaml --run 1
sfo plan --config /tmp/sfo-test/config.yaml --run 1
# Assume plan printed "Plan ID: 1"
sfo organize --config /tmp/sfo-test/config.yaml --plan 1 --dry-run
```

Inspect `/tmp/sfo-test/state/reports/organization_plan_1.csv`. Only after reviewing it should a
copy be requested explicitly:

```bash
sfo organize --config /tmp/sfo-test/config.yaml --plan 1 --execute --mode copy
```

## Configuration

Copy `config.example.yaml` to an untracked `config.yaml`. Sources may also be supplied by
repeating `--source`. Exact excluded paths and excluded directory names are removed from
`os.walk` before traversal. Extension comparisons are case-insensitive. The configured hash
limit avoids unexpectedly hashing enormous files; set `calculate_hash_larger_than_mb: true` to
include candidates beyond that limit.

Built-in classification covers photos/videos, technical study material, conservative personal
document signals, finance filenames, and books with credible library signals. Documents and book
formats below a `books`, `book`, `libros`, `ebooks`, `biblioteca`, or `library` folder inherit that
source context, including through nested subfolders. Folder-name matching is exact and
case-insensitive, so unrelated PDFs are not classified as books. A result below
`confidence_threshold` is routed to `00_PARA_REVISAR`.

Image extensions alone are not photographic evidence. Dated photo/video organization requires
camera metadata, a strong camera/phone filename, or an exact photographic directory context.
Draw.io/VSDX exports and strongly named technical diagrams route under `03_TECNOLOGIA/Diagramas`;
explicit screenshots route to `04_FOTOS_Y_VIDEOS/Capturas_Pantalla`; otherwise generic images
remain in review. ExifTool and ffprobe remain optional enhancements.

Exact photographic ancestors—including `imagenes`, `Photos`, `Pictures`, `Fotos`, `Camera`,
`DCIM`, and `WhatsApp Images`—take priority over generic personal-folder context only for media.
Use `sfo scan --refresh-metadata` to explicitly refresh optional EXIF/ffprobe metadata for
physically unchanged files after installing those tools. Normal scans continue reusing persisted
metadata, and refresh never recalculates an unchanged file's stored SHA256.

macOS `.app` directories, saved websites, `static-website` trees, and projects identified by a
`package.json` marker are protected as logical bundles. Their children are not planned or
deduplicated individually. DMG and PKG installers route to `10_SOFTWARE_E_INSTALADORES/macOS`
before study keyword rules.

Semantic personal-document rules run before generic photo/video routing. Consequently,
`cedula.png`, `diploma_pregrado.jpg`, or `certificado_laboral.png` retain their physical image type
but are planned under `01_DOCUMENTOS_PERSONALES`. Matching normalizes case, accents, underscores,
hyphens, and whitespace without fuzzy similarity. Ambiguous names such as `diploma_123456.pdf`
remain in review.

Canonical managed folders are sticky: absent a stronger contradictory semantic rule, a file
already below a numbered personal subcategory keeps that classification. This includes
`99_PARA_REVISAR`, so an image is not moved to generic photos merely because its physical type is
`PHOTO`. Personal-context rules also recognize utilities, generic degree records, personal
letters, work histories, exclusion/vaccine records, and explicit pension/affiliation signals.
Technical or academic certificate names below `CERTIFICADOS/` route to
`02_ESTUDIO_Y_FORMACION/Certificaciones`; formal degree signals retain the personal-title model.
Specific tax declarations and tax/bank certificates route under `06_FINANZAS`. Signature,
subsidy, recovery-code, and 1Password emergency-kit names have dedicated personal destinations;
these deterministic rules inspect filenames and paths only, never file contents.

Personal-document destinations use this hierarchy:

```text
01_DOCUMENTOS_PERSONALES/
├── 01_IDENTIFICACION/{Cedula,Licencia_Conduccion,Libreta_Militar,Otros}
├── 02_ESTUDIOS_Y_TITULOS/{Colegio,Tecnologia,Pregrado,Posgrado}
├── 03_LABORALES/{Certificados_Laborales,Ofertas_Y_Contratos,SST,Ingreso,Retiro,Salud_Ocupacional,Cartas,Otros}
├── 04_PROFESIONALES/{COPNIA,Certificaciones/AWS,Otros}
├── 05_HOJA_DE_VIDA
├── 06_SERVICIOS_Y_RESIDENCIA
├── 07_SEGUROS_Y_POLIZAS/{Afiliaciones_Salud,Pensiones_Y_Afiliaciones}
├── 08_TRAMITES/{Firmas,Subsidios,Antecedentes,Cartas}
├── 09_SEGURIDAD_DIGITAL/{Recovery_Codes,Password_Manager,Cloud_Accounts,Keys_Credentials}
└── 99_PARA_REVISAR
```

Financial-document destinations use `06_FINANZAS/{Declaraciones_Renta,
Certificados_Tributarios,Certificados_Bancarios}` for their respective strong phrases.

The final precedence is: archives/installers, semantic personal documents, technical diagrams,
screenshots, security filenames, technology documents, specialized keyword rules, academic
certificate context, canonical/employment context, strongly evidenced personal media,
source-folder context, generic book types, then global review. Saved-web, application, and project
bundle protections remain outside and ahead of this classifier flow.

Additional source-folder contexts can be added without replacing the built-ins:

```yaml
source_context_rules:
  11_LIBROS_Y_BIBLIOTECA: [reading, lecturas]
```

Strong personal-document phrases can also be extended without replacing built-ins:

```yaml
personal_document_rules:
  08_TRAMITES: [apostilla, solicitud de visa]
```

## Commands

### Scanning

```bash
sfo scan --config config.yaml
sfo scan --source /tmp/source-one --source /tmp/source-two
sfo scan --config config.yaml --source /tmp/photos --refresh-metadata
```

The inventory is incrementally upserted into SQLite. macOS metadata files, configured extensions,
symlinks, and excluded trees are logged to `ignored.csv` where relevant.

When one or more `--source` options are present, they replace—rather than extend—the configured
sources. Without `--source`, the YAML sources are used. A repeated scan skips unchanged files by
canonical path, size, and `mtime_ns`; it does not hash them or repeat metadata extraction. Each
inventory row also stores a classification fingerprint. Changes to classification behavior,
keyword/source-context rules, or the confidence threshold refresh classification for unchanged
files using stored path/type/date information. Unrelated configuration changes do not invalidate
classification. Ctrl+C commits the active SQLite batch, closes metadata processes, prints an
interruption summary, and the same command resumes safely.

Photo dates prefer EXIF/QuickTime dates, then a valid date encoded in a recognized camera/media
filename, then an already persisted media date, and finally filesystem modification/creation
time. Use `--refresh-metadata` explicitly after installing ExifTool or ffprobe; the refresh does
not recalculate a stored SHA256 for a physically unchanged file.

Databases created by v0.1.0/v0.1.1 are migrated in place. Existing inventory and historical plan
rows are retained. v0.1.2 adds scan-run relationships and plan IDs; legacy plans have no plan ID
and therefore cannot be executed accidentally. Schema v6 adds internal plan mode and summary
counts additively; existing plans default to `STANDARD`. Schema v7 adds independent duplicate
cleanup plans/items. Schema v8 adds post-reorganization consolidation plans/items and retains all
earlier history. On first encounter, a matching legacy filesystem timestamp is upgraded without
re-running metadata extraction.

### Duplicate detection

```bash
sfo duplicates --config config.yaml --run 42
sfo duplicates --config config.yaml --run 42 --against-inventory
```

Files are grouped by size first. SHA256 is calculated in chunks only for relevant candidates
(subject to the configured size limit). By default duplicates are compared inside the explicit
scope; `--against-inventory` compares that scope with the master inventory. Nothing is deleted.

Planning reuses these stored hashes. Within a scope, each `(size, SHA256)` group publishes exactly
one canonical file; other members are audited as `EXACT_DUPLICATE` and keep references to the
canonical source and destination. Canonical selection prefers the shallowest path, then the
shortest path, then stable lexical order. Missing hashes are never inferred from equal size, and
the planner does not hash unhashed sources implicitly.

### Exact-duplicate cleanup

Cleanup is a separate, explicitly reviewed workflow. Creating a plan rechecks that every current
candidate is a regular non-symlink file and verifies its complete SHA256. Historical inventory
paths that no longer exist are not treated as physical copies.

```bash
sfo duplicate-cleanup-plan --config config.yaml --run 9
# Assume the command printed "Duplicate cleanup plan ID: 3"
sfo duplicate-cleanup --config config.yaml --plan 3 --dry-run
```

Each group has one deterministic `KEEP_CANONICAL`. Eligible redundant files are
`DELETE_EXACT_DUPLICATE`; uncertain classifications become `MANUAL_REVIEW`, and coherent HDV,
LaTeX, saved-web, or other preserved bundle assets become `SKIP_BUNDLE_ASSET`. Planning and
dry-run never delete anything, and directories are never removed.

Real cleanup additionally requires `--execute`. Immediately before each unlink, SFO reopens both
paths without following symlinks and revalidates regular-file type, size, full SHA256, and path
identity. A missing/changed canonical or duplicate fails closed. The canonical remains open during
unlink, is checked afterward, and the duplicate is restored from its open handle if the canonical
path disappears during the operation. Results and exact errors remain persisted in schema v7.

The cleanup report is `duplicate_cleanup_plan_<PLAN_ID>.csv`. It records group/hash, canonical,
duplicate, planned action, classification evidence, verification state, potential savings,
initial/final status, processing timestamp, and error.

### Post-reorganization consolidation

Consolidation handles files and legacy directories that remain outside the ten canonical
personal-document folders. Planning and execution are deliberately separate:

```bash
sfo consolidation-plan --config config.yaml --run 10
# Assume the command printed "Consolidation plan ID: 4"
sfo consolidate --config config.yaml --plan 4 --dry-run
```

`consolidate --run 10 --dry-run` is also available as a safe plan-and-preview shortcut. Real
execution deliberately rejects `--run`; it requires the separately generated and reviewed
`--plan` ID plus explicit `--execute`.

Current exact legacy copies with a verified canonical survivor become `SAFE_DELETE_DUPLICATE`.
Unique legacy files become `MOVE_TO_CANONICAL` when their classification is actionable, or
`MANUAL_REVIEW` when it remains globally uncertain. Consolidation discovers the outer coherent
HDV/LaTeX root and complete HTML/`*_files` pairs directly from the current filesystem. Every file
inside those logical units is `SKIP_BUNDLE`, even when an identical canonical survivor exists;
their roots and descendants are never directory-removal candidates. Canonical directories are
also never removal candidates.

Directories are simulated from the complete expected post-plan filesystem. They become
`REMOVE_EMPTY_DIRECTORY` only when every contained file has a removal action and every child
directory is itself removable. `KEEP`, `MANUAL_REVIEW`, `SKIP_BUNDLE`, unmanaged/ignored files,
and symlinks block the directory and all required ancestors. Execution processes candidates
deepest first, rechecks emptiness with `scandir`, and uses only `rmdir`. It never uses recursive
deletion. The audit report is `consolidation_plan_<PLAN_ID>.csv`.

During internal reorganization, canonical selection additionally ranks classification quality
before path shape: an already organized file wins first, followed by strong semantic/bundle/
canonical signals, confidence, a non-review destination, destination specificity, and an explicit
semantic-signal priority. Depth, path length, and lexical order are only final deterministic
tiebreakers. Standard copy plans retain their existing path-based selection.

If equally ranked strong signals propose incompatible classifications, every member is marked
`CANONICAL_CLASSIFICATION_CONFLICT`; none is moved. The plan command writes
`duplicate_classification_conflicts_<PLAN_ID>.csv` with each proposal, the deterministic audit
representative, and resolution `UNRESOLVED_NO_MOVE`. All ordinary `EXACT_DUPLICATE` members still
reference one shared canonical source and final destination.

### Planning

```bash
sfo plan --config config.yaml --run 42
sfo plan --config config.yaml --source /tmp/source-one
```

Planning requires exactly one explicit scope; it never selects the entire historical inventory.
Photos and personal videos use `04_FOTOS_Y_VIDEOS/YYYY/YYYY-MM`; missing dates use `SIN_FECHA`.
Sidecars and Live Photo components with a shared basename/source directory are planned together.
Other files use category/subcategory paths. The full plan is stored in SQLite and exported with
`canonical_source` and `canonical_destination` audit columns. Same-name files with different
SHA-256 values retain collision suffixes such as `__001`; identical content never does.

An identical file outside the scope is skipped only when its published destination can be found
and independently verified by size and SHA-256. An inventory row alone, without a verified
published file, never causes a source copy to be omitted.

For a source tree already managed beneath the configured destination, opt in explicitly:

```bash
sfo scan --config config.yaml --source /tmp/organized/01_DOCUMENTOS_PERSONALES
# Assume scan printed "Scan run: 43"
sfo plan --config config.yaml --run 43 --destination /tmp/organized --internal-reorganize
# Assume plan printed "Plan ID: 19"
sfo organize --config config.yaml --plan 19 --dry-run --mode move
```

An internal plan is frozen before execution. Misplaced canonical files are `MOVE`, files whose
classified destination is their current path are `ALREADY_ORGANIZED`, and equal-size/equal-SHA256
redundant sources are `EXACT_DUPLICATE`. Exact duplicates are retained physically. The plan also
writes `duplicate_cleanup_candidates_<PLAN_ID>.csv` for later human review; it never deletes them.
An internal plan can execute only with explicit `--execute --mode move`, and move mode rejects
standard plans.

`LOW_CONFIDENCE_REVIEW` is non-overlapping: it counts only actionable `COPY`/`MOVE` rows routed to
global or personal review. `EXACT_DUPLICATE` and `ALREADY_ORGANIZED` have their own counts and are
never included in that metric.

Coherent `HDV/` LaTeX packages containing `.tex` plus `.cls` or `.sty` files retain their complete
relative tree under `01_DOCUMENTOS_PERSONALES/05_HOJA_DE_VIDA/HDV`. AppleDouble and common system
metadata files remain ignored. Classification can also move unrelated content from a personal
source subtree into an appropriate global category.

### Dry-run and organization

```bash
sfo organize --config config.yaml --plan 18 --dry-run
```

Dry-run is the default and executes only the requested plan ID. It logs every proposed operation
without creating directories or files. Real copying requires `--execute`. Move is available only
for plans explicitly created with `--internal-reorganize` and requires `--mode move`.

Plans ending in `COMPLETED_WITH_ERRORS` can be retried with the same command. Completed plan
items are skipped, while failed items are safely re-evaluated against the live destination.

## Reports

`sfo reports` regenerates inventory, plan-index, error, and ignored reports. Scoped duplicate and
plan commands create ID/scope-specific CSV files; internal plans also create an audit-only
duplicate cleanup candidate report. Real inventory databases,
reports, and common local secrets are excluded by `.gitignore`.

## Architecture

```text
src/smart_file_organizer/
├── classification/   deterministic rules and confidence
├── cleanup/          reviewed exact-duplicate cleanup workflow
├── consolidation/    post-reorganization consolidation workflow
├── database/         SQLite schema and audit access
├── duplicates/       chunked SHA256 and exact grouping
├── metadata/         filesystem, ExifTool, and ffprobe adapters
├── organizer/        collision-safe planner and verified executor
├── reports/          streaming CSV exports
├── scanner/          pruned filesystem traversal
├── cli.py            Typer commands and Rich output
├── config.py         YAML configuration
└── models.py         shared value objects
```

The database is the boundary between phases, so scan, duplicate analysis, planning, and execution
remain independently auditable and restartable.

Scan keeps one SQLite connection and commits every `database_commit_interval` files (100 by
default). The active batch is also committed during a handled Ctrl+C. `scan` never calculates
SHA256; hashing remains entirely in `duplicates`.

## Development

Tests use only pytest temporary directories and fictitious content. They never depend on personal
files, EXIF coordinates, or real hashes. Run:

```bash
pytest
ruff check .
python -m compileall -q src tests
```

## Project status

Version 0.2.1 is the stable deterministic-classification baseline. Future changes should favor
general rules and safety improvements over one-off filename classifications. Potential future
features—such as optional semantic assistance for review files—must remain opt-in and may never
weaken exact-hash, no-overwrite, bundle, dry-run, or explicit-execution guarantees.

Filename similarity and perceptual similarity are never sufficient grounds for deletion.

See [CHANGELOG.md](CHANGELOG.md) for release history and [CONTRIBUTING.md](CONTRIBUTING.md) for
development and safety requirements.

## License

MIT. See [LICENSE](LICENSE).
