# Documentation

Start with the [README](../README.md) for what the project does and how to install it.

| Doc | Read it to |
|---|---|
| [OPERATOR_GUIDE.md](OPERATOR_GUIDE.md) | run it: every command, what you do by hand, recovery, batches, regression runs |
| [ARCHITECTURE.md](ARCHITECTURE.md) | understand the code: stages, files, state, how each source type is handled |
| [DESIGN.md](DESIGN.md) | see why the main design choices were made: page-turn proof, text repair rules, citation formats |
| [TESTING.md](TESTING.md) | see what the tests prove and what stays heuristic |
| [BENCHMARK.md](BENCHMARK.md) | see how accurate the OCR is, measured on public-domain scans |
| [LIBRARY.md](LIBRARY.md) | build a searchable library of finished books, with your highlights |
| [PRODUCTION.md](PRODUCTION.md) | use the optional LLM summary stage |
| [upstream-audit.md](upstream-audit.md) | see what was kept from and changed in the upstream project |

[history/](history/) keeps three records from development: the plan for fitting the pipeline to a
summary framework and Google Drive, the first pilot's results with the criteria for scaling up, and the
development log of the pull requests before v1.0.0. They describe decisions as they were made; where they
differ from the docs above, the docs above are current.
