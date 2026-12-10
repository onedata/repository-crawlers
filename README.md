# Repository Crawlers

Tools for automatic discovery and registration of public scientific datasets in
[Onedata](https://onedata.org/).

## Overview

This project provides:
- **Crawlers** — framework for fetching and processing datasets from public repositories
- **Registrar** — tool for registering processed datasets in Onedata

```mermaid
graph LR
    A["Data Source<br/>(eCUDO, EODC, Bgee, VIP, EMPIAR, ...)"] --> B["Crawler"]
    B --> C["processed.jsonl<br/>(with metadata)"]
    C --> D["Registrar"]
    D --> E["Onedata"]
```

## Installation

Requires [uv](https://docs.astral.sh/uv/):

```bash
make sync
```

This installs all workspace packages, development tools, and optional plugin
dependencies.

## Crawlers

The `crawlers` framework fetches datasets from various sources and produces
JSONL files ready for registration.

### Available Plugins

| Plugin | Source | Description |
|--------|--------|-------------|
| `ecudo` | [eCUDO.pl](http://central.ecudo.pl) | Polish university scientific datasets |
| `eodc` | [EODC STAC](https://stac.eodc.eu) | Earth Observation Data Centre |
| `bgee` | [Bgee](https://bgee.org) | Gene expression database (schema.org JSON-LD) |
| `vip` | [VIP Girder](https://vip.creatis.insa-lyon.fr) | Virtual Imaging Platform datasets |
| `topanat` | [GWAS Catalog](https://www.ebi.ac.uk/gwas/) | Curated GWAS Catalog traits and publications (TopAnat workflow) |
| `empiar` | [EMPIAR](https://www.ebi.ac.uk/empiar/) | Cryo-EM movie datasets prepared for the Scipion 2D Xmipp workflow |

### Usage

```bash
# List available plugins
uv run crawlers --list-plugins

# Show plugin help
uv run crawlers ecudo --help

# Show command help
uv run crawlers ecudo crawl --help
```

Every plugin provides a `crawl` command and usually a `list-*` command to
inspect available data sources.

### Examples

**eCUDO** — crawls datasets from Polish scientific institutions:

```bash
uv run crawlers ecudo list-orgs
uv run crawlers ecudo crawl iopan
uv run crawlers ecudo crawl iopan -n 100 -o ./data
```

**EODC** — crawls STAC items from Earth Observation Data Centre:

```bash
uv run crawlers eodc list-collections
uv run crawlers eodc crawl SENTINEL1_GRD -n 50
```

**Bgee** — crawls gene expression datasets from the SIB Bgee database:

```bash
uv run crawlers bgee crawl
uv run crawlers bgee crawl --base-url https://bgee.org/search/species -n 200
```

**VIP** — crawls datasets from the Virtual Imaging Platform Girder API:

```bash
uv run crawlers vip list-collections
uv run crawlers vip crawl COLLECTION_NAME
```

**EMPIAR** — crawls cryo-EM movie datasets from the Electron Microscopy
Public Image Archive:

```bash
# Crawl one or more explicit accessions
uv run crawlers empiar crawl 10305
uv run crawlers empiar crawl 10305 10306

# Alternatively, select accessions from a file, a range, or the whole archive
uv run crawlers empiar crawl --ids-file empiar-ids.txt
uv run crawlers empiar crawl --from 10300 --to 10400
uv run crawlers empiar crawl --from 10300
uv run crawlers empiar crawl --to 10400
# Crawl at most 10 entries; --all still fetches and sorts the complete archive index first
uv run crawlers empiar crawl --all -n 10
```

The ID file must contain one numeric EMPIAR accession per line, without the
`EMPIAR-` prefix. Blank lines and lines beginning with `#` are ignored:

```text
# Entries selected for crawling
10305
10306
```

Choose exactly one selection method per run. For each entry, the crawler
prefers a multiframe movie imageset and otherwise falls back to the first valid
imageset. It registers only the discovered movie files and their gain reference,
rather than every file in the EMPIAR deposit. It emits a record only when it can
determine the movie pattern, locate the gain file, and parse the gain
rotation/flip required by MotionCor2/3 in the Scipion 2D Xmipp workflow.
Entries marked obsolete by EMPIAR are skipped and are written to neither
`processed.jsonl` nor `rejected.jsonl`.

### Configuration

Crawlers support configuration from multiple sources (in priority order):
1. CLI arguments
2. YAML config file (`-c config.yaml`)
3. Default values

```bash
uv run crawlers ecudo -c config.yaml crawl iopan
```

All common options (`--timeout`, `--max-retries`, `-o`, `--concurrency`,
`--queue-size`, `-n`, `--no-url-validation`) are shared across plugins via
the base config classes. Run `uv run crawlers <plugin> crawl --help` for
the full list.

### Output

Each crawl creates a timestamped run directory under
`<output_dir>/runs/<timestamp>_<plugin>_<context>/`:

```
data/runs/2026-03-29T21-06-52_ecudo_iopan/
├── config.json       # resolved configuration snapshot
├── processed.jsonl   # Onedata-ready records with metadata XML
├── rejected.jsonl    # records that failed validation
└── state.json        # run summary (counts, duration, errors)
```

The `metadata_xml` field in processed records contains standardized metadata
(OpenAIRE or DataCite format) for Onedata registration.

## Registrar

The registrar takes processed JSONL files and registers datasets in Onedata.

### Setup

Copy the example config file and fill in your Onedata credentials:

```bash
cp registrar.example.yaml registrar.yaml
```

See [`registrar.example.yaml`](registrar.example.yaml) for all available
options with descriptions. At minimum you need to set the two tokens and
the Onedata domains. Run `uv run registrar register --help` to see every
option with its corresponding env var and YAML key.

### Usage

```bash
# Register datasets from a crawl run
uv run registrar -c registrar.yaml register data/runs/<run_dir>/processed.jsonl

# Auto-confirm the plan (skip the interactive prompt)
uv run registrar -c registrar.yaml register data/runs/<run_dir>/processed.jsonl --yes

# List available spaces / storages
uv run registrar -c registrar.yaml list-spaces
uv run registrar -c registrar.yaml list-storages
```

### Output

Each registration run creates a timestamped directory under
`<output_dir>/runs/`:

```
data/runs/2026-05-11T14-30-00_register/
├── config.yaml       # effective configuration snapshot
├── registration.log  # full debug-level log
└── summary.json      # machine-readable outcome (counts, failures)
```

## Complete Workflow

```bash
# 1. Crawl datasets
uv run crawlers ecudo crawl iopan -o ./data

# 2. Review the run output
ls data/runs/                                       # find the latest run directory
head data/runs/<run_dir>/processed.jsonl

# 3. Register in Onedata (review the plan, then confirm)
uv run registrar -c registrar.yaml register data/runs/<run_dir>/processed.jsonl
```

## Development

### Writing a New Plugin

See the [Writing Plugins](apps/crawlers/docs/guides/writing-plugins.md) guide for
step-by-step instructions.

### Architecture

- [Crawlers Architecture](apps/crawlers/docs/internals/_overview.md) — framework
  design, data flow, and key decisions
- [Registrar Design](apps/registrar/docs/internals/_overview.md) — registration
  pipeline, space/storage resolution, and identifier policies

### Linting and Tests

```bash
make sync     # install workspace packages and development dependencies
make format   # auto-format with ruff
make lint     # ruff format/lint check + mypy
make test     # run pytest
```

## Contributing

We welcome contributions! See [CONTRIBUTING.md](CONTRIBUTING.md) for setup
instructions, workflow, and code style guidelines.

## License

MIT — See [LICENSE.txt](LICENSE.txt)
