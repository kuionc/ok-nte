# Upstream tracking

- Upstream: https://github.com/BnanZ0/ok-nte
- Fork: https://github.com/kuionc/ok-nte
- Baseline commit: `c7eb06ac9fa6945bfd134358506c6c5b1a8e33fb` (2026-12-18)
- Working branch: `linux`

Local checkout is a partial clone with sparse checkout. The current sparse set
is `src`, `docs`, `i18n`, and `packaging`. Large directories such as `assets`,
`ok_templates`, and `tests` are not fetched until needed.

## Syncing with upstream

```sh
git fetch upstream main
git rebase upstream/main
git push --force-with-lease origin linux
```

All fork-specific code belongs under `linux_port/` plus the separate
`run_linux.py` entry point. Avoid changing files under `src/`; if a change is
unavoidable, keep it as a small, self-contained patch and record it here.

## Reference code

MaaFramework Linux control-unit files are kept outside this repository under
`~/.local/src/references/maa-framework` (LGPL-3.0), with the exact upstream
commit recorded in `UPSTREAM.txt`. They are reference material only and are
not part of the ok-nte fork.
