# Contributing to repository-crawlers

How to change the crawlers and the registrar. To use them, start from the
[README](README.md).

## Setup

Clone the repo, or your fork of it when you plan a pull request (see
[Submitting a change](#submitting-a-change)). You need make and
[uv](https://docs.astral.sh/uv/); uv fetches Python 3.12, the version that
the repo pins, when you have none.

```bash
make sync     # create the .venv with every package and the development tools
make check    # lint (ruff, mypy) and the tests
```

A fresh clone passes `make check`. `make format` applies the formatter and the
autofixes, `make test` runs the tests alone, and `make help` lists every
target.

## What's in the repo

The repo is one uv workspace of four packages:

| Package | Path | Holds | Docs |
|---|---|---|---|
| `repository-crawlers` | `apps/crawlers/` | the `crawlers` command and its plugins | [internals](apps/crawlers/docs/internals/_overview.md), [writing a plugin](apps/crawlers/docs/guides/writing-plugins.md) |
| `repository-registrar` | `apps/registrar/` | the `registrar` command | [internals](apps/registrar/docs/internals/_overview.md) |
| `confline` | `packages/confline/` | the configuration and subcommand framework that both commands build on | [getting started](packages/confline/docs/guides/getting-started.md), [internals](packages/confline/docs/internals/_overview.md) |
| `onedata-dataset` | `packages/onedata-dataset/` | the dataset record that the crawlers write and the registrar reads | — |

## Writing a crawler plugin

Each source has its plugin in `apps/crawlers/src/crawlers/plugins/<name>/`.
The [writing plugins](apps/crawlers/docs/guides/writing-plugins.md) guide
takes a new one from its configuration to its registration, step by step, and
the [write-plugin skill](.claude/skills/write-plugin/SKILL.md) walks a coding
agent through the same steps.

## Section dividers

A long module is divided into sections in two tiers. A major section, between
top-level definitions or large parts of a class, opens with a banner of three
lines, its label between two lines of `─` (U+2500):

```python
# ─────────────────────────────────────────────────────────────────────────────
# Section label
# ─────────────────────────────────────────────────────────────────────────────
```

A sub-section, which groups related methods inside a class, opens with one
line:

```python
# --- Sub-section label ---
```

A file whose structure is plain without them has none.

## Docs

The docs are in each package's `docs/`: `guides/` holds one guide per task,
and `internals/` says how the package works inside. Each doc names its reader
in the `audience` field at its top: `integrator` for whoever uses the package,
`maintainer` for whoever changes it.

A change to what a package does changes the doc that states it, in the same
pull request. A doc lists the modules it describes under `source_modules`, so
a search finds the docs of a module. A doc's `source_commits` names the commit
that the doc was last checked against: bump `source_commits` only when you
re-read the whole doc against the code of your change.

```bash
grep -rl "registrar/config.py" apps packages --include=*.md
```

## Submitting a change

The repo is developed in Onedata's internal repository, which GitHub mirrors.
A change from outside the team comes through GitHub:

1. Fork the [repo](https://github.com/onedata/repository-crawlers) and create
   a branch from `develop`.
2. Make your change, with the docs it touches, and run `make check`.
3. Open a pull request against `develop`.

GitHub runs `make lint` and `make test` on the pull request. A maintainer
reviews it on GitHub and merges it in the internal repository; GitHub then
marks it as merged by itself.

## Reporting issues

Open an [issue on GitHub](https://github.com/onedata/repository-crawlers/issues)
with what you were doing, what happened instead, the steps to reproduce it,
and your Python version and operating system.

## License

By contributing you agree that your contributions are licensed under the
[MIT license](LICENSE.txt).
