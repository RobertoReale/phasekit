# 01 - A timing field of 502 ms is read as an HTTP 502, and a refused account looks like the network

Seen with phasekit 2.3.0 on Windows, 2026-12-23, in `phasekit auto` with `switchAccounts: true`
and two Claude account directories. Status: **to verify**; the false match below is reproduced
on the current main (the first assert fails).

## What happened

1. The account in use hit its usage limit; phasekit switched to the other account directory.
2. That account was logged in but its subscription could not be used. Claude Code ended with:

   > Claude Code can't use your Claude subscription, usually because a payment is past due ·
   > Pay or renew at https://claude.ai/settings/billing (if you just paid, try again shortly),
   > or use an Anthropic API key instead

3. phasekit printed `network error - resuming in 2 min` three times (attempts 1-3 of 5), on the
   same refused account each time, then stopped the target with "ended without committing"; the
   arbiter gave no decision and the sequence stopped. About 3.5 hours were lost before a person
   looked; another account was usable the whole time.

## Why it said "network"

`failures._TRANSIENT` treats a bare 502/503/504 as a gateway status:

```python
r"...|(?<![\w.+-])50[234](?![\w.:+-])|overloaded"
```

The log tail of that run holds Claude Code's JSON timing block, which contains

```
"resume_live_check_ms":502,
```

The `502` there is preceded by `:` and followed by `,`, neither of which the lookarounds exclude,
so `test_transient_failure` returns True: a timing in milliseconds reads as "Bad Gateway". (The
comment above the pattern already records the same kind of false match with a session id.) The
billing refusal itself matches no rule, so nothing tells phasekit the account is the problem.

## Reproduce

```python
from phasekit.failures import test_transient_failure
assert not test_transient_failure('{"timings":{"resume_live_check_ms":502,"x":1}}')   # fails today
assert not test_transient_failure("Claude Code can't use your Claude subscription, usually because a payment is past due")
```

## Possible fix

- `_TRANSIENT`: accept a 50x only where it is a status (`status 502`, `HTTP 502`, `502 Bad Gateway`,
  `"status":502`, `API Error: 502`), or exclude a number that is a JSON value after a key ending
  in `_ms`/`ms"` (simplest: add `:` to the lookbehind and require a non-digit, non-JSON context).
- A new reading, next to the auth one: the billing / "can't use your Claude subscription" message
  is an **account** problem. With `switchAccounts`, mark that account unusable for this run and
  switch to the next usable one; with none left, stop at once with that reason ("account <name>:
  its subscription cannot be used; fix the billing or log another account in"), not after three
  network retries.
- `phasekit account -Live` could show such an account as "refused (billing)" instead of a usage
  reading, so it is visible before a run picks it.
