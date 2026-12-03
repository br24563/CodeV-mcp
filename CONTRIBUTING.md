# Contributing

Bug reports, questions and pull requests are welcome. See
[ROADMAP.md](ROADMAP.md) for where the project is heading.

## Keep vendor material out

This repository contains no CODE V software, documentation or data, and it
must stay that way. Please do not put any of these in issues, pull requests or
test fixtures:

- text from the CODE V manuals or help files
- glass catalog data or other files from a CODE V installation
- CODE V lens files (`.len`, `.seq`) derived from the sample lenses

Test fixtures are synthetic: they follow CODE V's formats with made-up values.

## Tests

The unit tests use a fake CODE V and run anywhere on Windows, including CI:

```powershell
.venv\Scripts\python.exe -m pip install -e ".[test]"
.venv\Scripts\python.exe -m pytest tests
```

The scripts in `scripts/` drive a real CODE V and need a licence; run the ones
that cover your change before opening a pull request, and say which you ran.

## Sign your commits (DCO)

Every commit must carry a `Signed-off-by` line, certifying the
[Developer Certificate of Origin](https://developercertificate.org/): that you
wrote the change or otherwise have the right to submit it under this project's
licence (Apache-2.0). Add it with:

```powershell
git commit -s
```

This keeps the provenance of every contribution clear, which matters if the
project is later maintained by or with another organization.
