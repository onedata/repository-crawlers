# repository-crawlers

This repo holds two command-line tools that bring public scientific datasets
into [Onedata](https://onedata.org/). `crawlers` reads a public repository's
catalog and writes its datasets, with their metadata, to a JSONL file.
`registrar` registers the datasets of that file in a Onedata space: for each
dataset it registers the files on a read-only HTTP storage that points at the
repository, shares them, and can publish a public data record with a
persistent identifier.

From a source to Onedata, through the two tools and the file between them:

```mermaid
graph LR
    Source["🌐 data source<br/>eCUDO, EODC, Bgee, VIP, EMPIAR, GWAS Catalog"] --> Crawlers["💻 crawlers"]
    Crawlers --> Processed[("📄 processed.jsonl<br/>with metadata")]
    Processed --> Registrar["💻 registrar"]
    Registrar --> Onedata["Onedata"]
    Onedata -.->|reads the files| Source

    classDef internal fill:#98f0ee,stroke:#076261,stroke-width:1.5px,color:#000000,font-weight:600
    classDef data fill:#ddc7ff,stroke:#5d3888,stroke-width:1.5px,color:#000000,font-weight:600
    classDef external fill:#bfc5cb,stroke:#445160,stroke-width:1.5px,stroke-dasharray:5 3,color:#000000,font-weight:600
    class Crawlers,Registrar internal
    class Processed data
    class Source,Onedata external
```

## Installation

You need git and [uv](https://docs.astral.sh/uv/); uv fetches Python 3.12,
the version that the repo pins, when you have none.

```bash
git clone https://github.com/onedata/repository-crawlers.git
cd repository-crawlers
uv sync --all-packages
```

`uv run crawlers` and `uv run registrar` then run the tools from the checkout.

## Example

Crawl the datasets of one eCUDO organization, look at what the crawl wrote,
and register them. The registrar needs its configuration file first; see
[Registrar](#registrar).

```bash
# 1. Crawl
uv run crawlers ecudo crawl iopan -o ./data

# 2. Review: the crawl's directory is data/runs/<timestamp>_ecudo_iopan/
head data/runs/<run_dir>/processed.jsonl

# 3. Register: the registrar shows its plan and asks before it changes anything
uv run registrar -c registrar.yaml register data/runs/<run_dir>/processed.jsonl
```

## Crawlers

Each plugin crawls one source:

| Plugin | Source | Its datasets | Crawl with |
|---|---|---|---|
| `ecudo` | [eCUDO](https://ecudo.pl) | oceanographic data of Polish institutions | `crawl ORG`, an organization that `list-orgs` shows |
| `eodc` | [EODC STAC](https://stac.eodc.eu/api/v1) | Earth observation data of EODC | `crawl COLLECTION`, a collection that `list-collections` shows |
| `bgee` | [Bgee](https://bgee.org) | gene expression data, from schema.org JSON-LD | `crawl`, the whole catalog |
| `vip` | [VIP Girder](https://srmnopt.creatis.insa-lyon.fr/api/v1) | Virtual Imaging Platform data | `crawl COLLECTION`, a collection that `list-collections` shows |
| `topanat` | [GWAS Catalog](https://www.ebi.ac.uk/gwas/) | curated GWAS Catalog traits and publications (TopAnat workflow) | `crawl`, the seed list that `list-seeds` shows, or the one that `--seeds FILE` gives |
| `cryoem` | [EMPIAR](https://www.ebi.ac.uk/empiar/) | Cryo-EM movie datasets prepared for the Scipion 2D Xmipp workflow | `crawl EMPIAR_ID...`, or select with `--ids-file`, `--from`/`--to`, or `--all` |

For example:

```bash
uv run crawlers --list-plugins
uv run crawlers eodc list-collections
uv run crawlers eodc crawl COLLECTION -n 50
```

`-n` caps the number of records. `uv run crawlers PLUGIN crawl --help` lists
every option, with its environment variable and its key in a configuration
file.

**CryoEM** — crawls cryo-EM movie datasets from the Electron Microscopy
Public Image Archive (EMPIAR):

```bash
# Crawl one or more explicit accessions
uv run crawlers cryoem crawl 10305
uv run crawlers cryoem crawl 10305 10306

# Alternatively, select accessions from a file, a range, or the whole archive
uv run crawlers cryoem crawl --ids-file empiar-ids.txt
uv run crawlers cryoem crawl --from 10300 --to 10400
uv run crawlers cryoem crawl --from 10300
uv run crawlers cryoem crawl --to 10400
# Crawl at most 10 entries; --all still fetches and sorts the complete archive index first
uv run crawlers cryoem crawl --all -n 10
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

An option takes its value from the first of these that sets it:

1. the command line;
2. an environment variable made of `CRAWLER_` and the option's name, such as
   `CRAWLER_TIMEOUT`;
3. a YAML file given with `-c FILE`, from its most specific scope: the
   command's, then the plugin's, then `global`; with several `-c` files, a
   later one wins;
4. the option's default.

```yaml
global:
  timeout: 30

plugins:
  ecudo:
    timeout: 60
    commands:
      crawl:
        max_records: 1000
```

A key outside these three scopes is ignored without a warning.

### Output

Each crawl writes a directory under `OUTPUT_DIR/runs/`, `./data/runs/` by
default:

```text
data/runs/2026-03-29T21-06-52_ecudo_iopan/
├── config.json       # the resolved configuration
├── processed.jsonl   # the datasets, each with its metadata
├── rejected.jsonl    # the records that failed fetching, parsing or validation
└── state.json        # the run's status and counts
```

A dataset's `metadata_xml` holds its metadata in the OpenAIRE format
(`ecudo`) or in DataCite (the other plugins).

## Registrar

The registrar registers the datasets of a crawl's `processed.jsonl` in one
space of a Oneprovider. It plans first and shows you the plan; only once you
confirm it does it create what the plan needs and register the datasets. The
plan names the space, among those that this Oneprovider supports, and a
read-only HTTP storage:

| `space` or `storage` sets | The space | The storage |
|---|---|---|
| nothing | the one named after the domain of the first file's URL, created when there's none | the one that supports the space, else the one named after the space, created when there's none |
| `name` | the one with that name, created when there's none | the one with that name, created when there's none |
| `id` | the one with that ID | the one with that ID |

For each dataset, the registrar then registers the files, shares them, and,
when `public_data_records.enabled` is on, publishes a public data record. A run
interrupted halfway can be repeated with the same input: what's already done is
skipped.

### Setup

Copy the example configuration and fill it in:

```bash
cp registrar.example.yaml registrar.yaml
```

A run needs:

| Key | Holds |
|---|---|
| `tokens.admin_token` | a Onepanel admin token of the Oneprovider, for the storage and the space's support |
| `tokens.space_owner_token` | a token of the user who owns the space, for the space, the files, the shares, and the records |
| `onedata.onezone_domain`, `onedata.oneprovider_domain` | the deployment's domains; the defaults are the demo deployment's |
| `public_data_records.handle_service_id` | the handle service that publishes the records; or set `public_data_records.enabled: false` |

The tokens can come from environment variables instead,
`REGISTRAR_TOKENS__ADMIN_TOKEN` and `REGISTRAR_TOKENS__SPACE_OWNER_TOKEN`,
which keeps them out of the file. As for the crawlers, the command line wins
over an environment variable, and an environment variable over the file. The
example configuration describes the other options, and
`uv run registrar register --help` lists every option with its environment
variable and its key.

### Usage

```bash
uv run registrar -c registrar.yaml register data/runs/<run_dir>/processed.jsonl
uv run registrar -c registrar.yaml list-spaces     # the spaces on the Oneprovider
uv run registrar -c registrar.yaml list-storages   # its storages
```

`list-spaces` and `list-storages` show what `space` and `storage` can name.
`register --amend` also updates the metadata of records already published, and
registers again the files whose URLs changed.

### Output

Each run writes a directory under `output.dir/runs/`, `./data/runs/` by
default:

```text
data/runs/2026-05-11T14-30-00_register/
├── config.yaml       # the effective configuration, the tokens masked
├── registration.log  # the full debug-level log
└── summary.json      # the outcome: counts and failures
```

`summary.json` is written once the registration runs: a run cancelled at the
plan, or one whose planning fails, has none.

## Compatibility

The registrar works with Onedata 25.0 or newer; older releases aren't tested.
The tools run on Python 3.12.

## Contributing

To change the tools, see [CONTRIBUTING](CONTRIBUTING.md).

## License

MIT; see [LICENSE.txt](LICENSE.txt).
