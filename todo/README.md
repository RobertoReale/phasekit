# todo

Defects seen in real unattended runs, written down to be **verified first, then fixed if they
are confirmed**. Each file says what happened, the evidence, where in the code it seems to come
from, how to reproduce it, and a possible fix. None of them is confirmed by a failing test yet.

| File | Seen | Status |
|---|---|---|
| [01-timing-field-read-as-gateway-error.md](01-timing-field-read-as-gateway-error.md) | 2.3.0, 2026-12-23 | to verify |
| [02-task-merged-with-its-done-when-unmet.md](02-task-merged-with-its-done-when-unmet.md) | 2.3.0, 2026-12-24 | to verify |

When one is fixed: add the regression test, note the version in `CHANGELOG.md`, and delete its
file and its row here.
