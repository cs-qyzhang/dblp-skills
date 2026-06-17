---
name: dblp-skill
description: Generate and enrich BibTeX files from dblp.org. Two main workflows - (1) enrich-bib replaces entries in an existing .bib with official dblp BibTeX, (2) cite-to-bib extracts cite keys from a LaTeX paper and generates a complete .bib. Prefers formally published venue/journal entries over arXiv preprints. Also supports keyword/author/venue search on dblp. Use when the user mentions dblp, bib, bibliography, citations, cite, or needs to manage academic references.
version: 1.0.0
---

# dblp Academic Search & BibTeX Generator

## Setup

Requires Python 3.7+. Optional: `pip install pybtex` for better .bib parsing (scripts fall back to regex parsing if unavailable).

Scripts location: `scripts/` directory relative to this SKILL.md file.

## Workflow 1: enrich-bib (Replace existing .bib with dblp official)

Upgrades entries in an existing .bib file by searching dblp for each paper title and downloading the official BibTeX.

**When to use:** User provides a .bib file and wants to standardize/upgrade entries with dblp's official versions.

### Run

```bash
python scripts/enrich_bib.py <input.bib> --output <output.bib>
```

Options: `--delay 1.0` (seconds between API calls), `--dry-run` (preview only).

### Behavior

- Parses every `@entry{...}` in the file, extracts title, year, and author fields.
- Searches dblp by title (fuzzy match, threshold 0.82).
- **Multi-field cross-validation**: compares year (±1 tolerance) and top-3 author surnames against the original entry. A candidate is rejected only when BOTH year AND none of the top-3 authors match — prevents matching a different paper with a similar title.
- Downloads official BibTeX from `https://dblp.org/rec/{key}.bib`.
- **Preserves the user's original citation key** (does not rename).
- **Always re-fetches from dblp**: entries with a formal dblp key (`conf/`, `journals/` not `corr/`) are re-downloaded directly (skipping search) and validated against the original entry using the same cross-validation rules; entries with an arXiv dblp key (`journals/corr/`) go through normal search to find a formal version. If REFRESH validation fails, falls through to normal search.
- Unmatched entries: kept unchanged with `%% NOT FOUND ON DBLP` comment.
- **Version priority**: formal venue/journal (`conf/`, `journals/` but not `journals/corr/`) > arXiv preprint.

### Example agent flow

1. User says "enrich my references.bib"
2. Run: `python scripts/enrich_bib.py /path/to/references.bib --output /path/to/references_enriched.bib`
3. Show the summary (N replaced, N not found)
4. If the user wants in-place replacement, copy output back to original

## Workflow 2: cite-to-bib (Generate .bib from LaTeX paper)

Extracts all `\cite{...}` keys from a .tex file, looks up each paper on dblp, and generates a complete .bib with readable citation keys.

**When to use:** User has a LaTeX paper and needs to generate or regenerate its bibliography.

### Run

```bash
python scripts/cite_to_bib.py <paper.tex> --output <refs.bib>
```

Options: `--bib extra.bib` (additional .bib for title lookup), `--delay 1.0`.

### Behavior

- Extracts keys from `\cite`, `\citep`, `\citet`, `\citeauthor`, `\citeyear`, `\nocite`, etc.
- Looks up titles from: inline `\bibitem` blocks, associated .bib file (auto-detected), or user-provided `--bib`.
- Generates **readable citation keys**: `{SystemName}{Venue}{YY}` (e.g., `FlashAttentionNeurIPS22`, `vLLMSOSP23`).
- Outputs a key mapping file (`*_key_mapping.txt`) showing `\cite{old_key} -> \cite{new_key}`.
- Version priority: same as enrich-bib (formal > arXiv).

### Example agent flow

1. User says "generate bib for my paper.tex"
2. Run: `python scripts/cite_to_bib.py /path/to/paper.tex --output /path/to/refs.bib`
3. Show the key mapping table to the user so they can update `\cite{}` commands in their .tex
4. Mention that the user needs to replace old keys with new keys in their .tex file

## Search (No Script Needed)

Use these dblp APIs directly via WebFetch or curl when the user asks to search:

**Paper search:**
```
https://dblp.org/search/publ/api?q={query}&format=json&h={count}
```

**Author search:**
```
https://dblp.org/search/author/api?q={query}&format=json&h={count}
```

**Venue search:**
```
https://dblp.org/search/venue/api?q={query}&format=json&h={count}
```

Display results as a table: Title | Authors | Venue | Year | dblp URL.

### Parsing dblp JSON

The JSON response has XML-to-JSON artifacts. Key fields:

- `result.hits.hit[]` — array of results
- `hit.info.key` — dblp key (used in URL and .bib download)
- `hit.info.title` — may be a string or `{"$.text": "..."}` object
- `hit.info.venue` — may be a string or array
- `hit.info.year` — publication year

### Downloading a single entry

```
https://dblp.org/rec/{dblp_key}.bib
```

Returns raw BibTeX text. Example key: `conf/nips/DaoFEKGR22`.

## Key Rules

1. **Version priority**: `conf/*` or `journals/*` (excluding `journals/corr/*`) = formal. Always prefer formal over arXiv. If only arXiv exists, use arXiv.
2. **Title cleaning**: Strip LaTeX commands (`\textbf{}`, `$\mathcal{O}$`), braces, and special chars before searching.
3. **Rate limiting**: >= 1 second between API requests. The scripts enforce this via `--delay`.
4. **UTF-8**: All output uses UTF-8 encoding. Preserve special characters like `{\"u}`.
5. **Fuzzy matching**: Titles compared after lowercasing, removing punctuation and stop words. Threshold: 0.82.
6. **Cross-validation**: enrich-bib cross-checks year (±1) and first 3 author surnames. A candidate is only rejected when BOTH disagree — if either year matches or any top-3 author matches, the candidate passes. Bonus score scales with number of matching authors (1/3→0.03, 2/3→0.05, 3/3→0.07).
7. **Citation keys**: For cite-to-bib, use `{Name}{Venue}{YY}` format. The scripts maintain a built-in list of well-known system names and venue abbreviations.
