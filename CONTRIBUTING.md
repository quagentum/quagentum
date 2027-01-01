# Contributing

Thank you for looking at the code. Before the main network starts, the most useful help is review
and testing.

## Before you open an issue

- **Security problems go to `SECURITY.md`, never to a public issue.**
- Search existing issues first. One issue per problem.
- Include the commit, the network (`labreg`, test or main), the exact command and what you expected.

## Pull requests

- Keep each pull request to one change, with a test that fails before it and passes after.
- Consensus changes (anything that can make two nodes disagree about a block) need a written
  rationale in `docs/CONSENSUS-CHANGES.md` and a test on real nodes in `tests/`.
- Run `tests/unit.sh` and the integration test closest to your change before you push.
- Do not add dependencies that download code at build time. Compiling must work offline
  (only making a build image downloads packages).
- Write plainly. No price predictions, profit promises or listing announcements. Code and docs that
  handle amounts or rates (for example the QGTM ↔ AIC exchange) describe how they work, never what
  the coin is worth.

## Mining in tests

Tests mine only on the `labreg` chain at the lowest difficulty. Do not add tests that mine on
shared or rented machines.
