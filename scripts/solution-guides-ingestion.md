# Solution Guide corpus refresh

`solution-guides-plaintext/` is generated, not a hand-curated allowlist. The parser
reads `guides-catalog.json` from the commit in `solution-guides-source-ref.txt`,
selects only entries whose `status` is `published`, and downloads each selected
`path` from **that same commit**. The catalog's `url` becomes citation metadata.
WIP, redirect, and meta pages do not enter the corpus; published subpages do.

To refresh, review an upstream commit and update the full SHA in
`solution-guides-source-ref.txt`, then run from the repository root:

```sh
PYTHONPATH=src python3.12 scripts/solution-guides-parser.py
```

`make update-solution-guides` runs the same refresh without pre-deleting any
files. The previously checked-in `solution-guides/` source snapshot is not used:
the parser stages each download from the pinned commit. To parse local sources
for debugging, pass both `--skip-download` and `--repo-dir <local-source-dir>`.

Review the printed added/removed/changed list, the prepared Markdown and metadata
diff, and `solution-guides-plaintext/catalog-source.json`. Commit the pin and
all generated changes together. Do not pass `main` as `--ref`: only immutable
commit SHAs are accepted. Downloads and citation checks require network access;
failures leave the existing output untouched. An unexpected file in the output
directory also aborts rather than deleting data outside the generated corpus.

The build consumes **all** Markdown files in the prepared directory. After a
refresh, validate the resulting image's vector DB and citations, not just the
source directory or the build status. The final image copies the vector DB and
embedding model, not the parser or its Python dependencies.
