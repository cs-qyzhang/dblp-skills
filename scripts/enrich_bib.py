#!/usr/bin/env python3
"""enrich_bib.py - Replace .bib entries with official dblp BibTeX.

Usage:
    python enrich_bib.py <input.bib> [--output <output.bib>] [--delay 1.0] [--dry-run]
"""
import re
import json
import time
import sys
import urllib.request
import urllib.parse
import argparse
from difflib import SequenceMatcher
from pathlib import Path

try:
    from pybtex.database import parse_string
    HAS_PYBTEX = True
except ImportError:
    HAS_PYBTEX = False

MATCH_THRESHOLD = 0.82
DBLP_SEARCH_API = "https://dblp.org/search/publ/api"


# ---------- Title cleaning ----------

def clean_for_search(title):
    """Strip LaTeX formatting for dblp search queries."""
    if not title:
        return ""
    t = title
    t = re.sub(r'\$[^$]+\$', '', t)
    t = re.sub(r'\\(text|textbf|textit|emph|mathrm|mathbf|mathcal|mathit|operatorname)\{([^}]*)\}', r'\2', t)
    t = re.sub(r'\\[a-zA-Z]+\*', '', t)
    t = re.sub(r'\\[a-zA-Z]+\{[^}]*\}', '', t)
    t = re.sub(r'\\[&%$#_]', lambda m: {'\\&': '&', '\\%': '%', '\\$': '$', '\\#': '#', '\\_': '_'}.get(m.group(), ''), t)
    t = re.sub(r'[{}]', '', t)
    t = re.sub(r'~', ' ', t)
    t = re.sub(r'\s+', ' ', t).strip()
    return t


def clean_for_compare(title):
    """Normalize title for fuzzy comparison (lowercase, no punctuation)."""
    t = clean_for_search(title)
    t = t.lower()
    t = re.sub(r'[^\w\s]', '', t)
    t = re.sub(r"\b(a|an|the|and|or|for|in|on|of|to|with|from|by|is|are)\b", '', t)
    t = re.sub(r'\s+', ' ', t).strip()
    return t


def fuzzy_match_score(a, b):
    return SequenceMatcher(None, clean_for_compare(a), clean_for_compare(b)).ratio()


# ---------- BibTeX raw parsing ----------

def split_bib_entries(content):
    """Split .bib content into chunks: entries and non-entry blocks."""
    chunks = []
    entry_re = re.compile(r'@(\w+)\s*\{', re.IGNORECASE)
    pos = 0
    for m in entry_re.finditer(content):
        if m.start() > pos:
            between = content[pos:m.start()].strip()
            if between:
                chunks.append({'kind': 'comment', 'raw': between})
        brace_depth = 0
        started = False
        i = m.start()
        while i < len(content):
            if content[i] == '{':
                brace_depth += 1
                started = True
            elif content[i] == '}':
                brace_depth -= 1
                if started and brace_depth == 0:
                    entry_raw = content[m.start():i + 1]
                    chunks.append({'kind': 'entry', 'raw': entry_raw})
                    pos = i + 1
                    break
            i += 1
    if pos < len(content):
        trailing = content[pos:].strip()
        if trailing:
            chunks.append({'kind': 'comment', 'raw': trailing})
    return chunks


def extract_title(raw_entry):
    """Extract title field value from raw BibTeX entry text."""
    m = re.search(r'\btitle\s*=\s*\{', raw_entry, re.IGNORECASE)
    if not m:
        return None
    start = m.end()
    depth = 1
    i = start
    while i < len(raw_entry) and depth > 0:
        if raw_entry[i] == '{':
            depth += 1
        elif raw_entry[i] == '}':
            depth -= 1
        i += 1
    return raw_entry[start:i - 1].strip()


def _extract_field(raw_entry, field_name):
    """Generic extractor for a brace-delimited BibTeX field."""
    m = re.search(rf'\b{field_name}\s*=\s*\{{', raw_entry, re.IGNORECASE)
    if not m:
        return None
    start = m.end()
    depth = 1
    i = start
    while i < len(raw_entry) and depth > 0:
        if raw_entry[i] == '{':
            depth += 1
        elif raw_entry[i] == '}':
            depth -= 1
        i += 1
    return raw_entry[start:i - 1].strip()


def extract_year(raw_entry):
    """Extract year field from raw BibTeX entry."""
    val = _extract_field(raw_entry, 'year')
    if val:
        m = re.search(r'\d{4}', val)
        return m.group() if m else None
    return None


def extract_authors(raw_entry):
    """Extract author surnames from raw BibTeX entry."""
    val = _extract_field(raw_entry, 'author')
    if not val:
        return []
    # Split by ' and ', then extract surname (last word or part before comma)
    parts = re.split(r'\s+and\s+', val, flags=re.IGNORECASE)
    surnames = []
    for part in parts:
        part = re.sub(r'[{}]', '', part).strip()
        if ',' in part:
            # "Last, First" format
            surnames.append(part.split(',')[0].strip().split()[-1])
        else:
            # "First Last" or "First Middle Last" format
            words = part.split()
            if words:
                surnames.append(words[-1])
    return [s for s in surnames if s and len(s) > 1]


def extract_doi(raw_entry):
    """Extract DOI field from raw BibTeX entry."""
    return _extract_field(raw_entry, 'doi')


def parse_dblp_authors(authors_field):
    """Parse author surnames from dblp API authors field."""
    if not authors_field:
        return []
    if isinstance(authors_field, dict):
        authors_field = authors_field.get('author', [])
    if isinstance(authors_field, dict):
        authors_field = [authors_field]
    surnames = []
    for a in authors_field:
        if isinstance(a, dict):
            name = a.get('$.text', a.get('text', ''))
        else:
            name = str(a)
        # Remove trailing digits (dblp disambiguation like "Hao Zhang 0001")
        name = re.sub(r'\s*\d{4}$', '', name).strip()
        parts = name.split()
        if parts:
            surnames.append(parts[-1])
    return surnames


# ---------- dblp API ----------

def search_dblp(title, max_results=5):
    """Search dblp for a paper title. Returns list of dicts."""
    query = clean_for_search(title)
    params = urllib.parse.urlencode({'q': query, 'format': 'json', 'h': max_results})
    url = f"{DBLP_SEARCH_API}?{params}"
    try:
        req = urllib.request.Request(url, headers={'User-Agent': 'dblp-skill/1.0'})
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode('utf-8'))
    except Exception as e:
        print(f"  [API Error] {e}")
        return []

    hits_obj = data.get('result', {}).get('hits', {})
    if not hits_obj or str(hits_obj.get('@total', '0')) == '0':
        return []

    hit_list = hits_obj.get('hit', [])
    if isinstance(hit_list, dict):
        hit_list = [hit_list]

    results = []
    for hit in hit_list:
        info = hit.get('info', {})
        if not info:
            continue
        dblp_key = info.get('key', '')
        pub_title = info.get('title', '')
        if isinstance(pub_title, dict):
            pub_title = pub_title.get('$.text', pub_title.get('text', ''))
        year = str(info.get('year', ''))
        venue_raw = info.get('venue', '')
        if isinstance(venue_raw, list):
            venue = ', '.join(str(v) for v in venue_raw)
        else:
            venue = str(venue_raw)
        # Capture authors for cross-validation
        authors_raw = info.get('authors', {})
        author_surnames = parse_dblp_authors(authors_raw)
        results.append({
            'key': dblp_key,
            'title': str(pub_title),
            'year': year,
            'venue': venue,
            'author_surnames': author_surnames,
        })
    return results


def download_dblp_bib(dblp_key):
    """Download official BibTeX from dblp. Returns BibTeX string or None."""
    url = f"https://dblp.org/rec/{dblp_key}.bib"
    try:
        req = urllib.request.Request(url, headers={'User-Agent': 'dblp-skill/1.0'})
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.read().decode('utf-8')
    except Exception:
        return None


def is_formal_key(dblp_key):
    """True if the dblp key is a formally published venue/journal (not arXiv)."""
    if dblp_key.startswith('journals/corr/'):
        return False
    return dblp_key.startswith('conf/') or dblp_key.startswith('journals/')


def select_best(results, target_title, orig_year=None, orig_authors=None):
    """Pick the best dblp result using multi-field cross-validation.

    Validation layers:
      1. Title similarity >= MATCH_THRESHOLD (primary gate)
      2. Year cross-check: same year or ±1 (preprint→formal shift)
      3. Author overlap: at least one of the first 3 authors matches
    Candidates failing BOTH year and author checks are rejected even if
    the title score is high — this prevents matching a different paper
    that happens to have a similar title.
    """
    orig_top3 = [a.lower() for a in (orig_authors or [])[:3]]

    scored = []
    for r in results:
        title_score = fuzzy_match_score(r['title'], target_title)
        if title_score < MATCH_THRESHOLD:
            continue

        # --- Year cross-validation ---
        year_ok = None  # None = no data to validate
        if orig_year and r.get('year'):
            try:
                year_diff = abs(int(r['year']) - int(orig_year))
                year_ok = year_diff <= 1  # allow ±1 for preprint→formal
            except (ValueError, TypeError):
                year_ok = None

        # --- Author cross-validation (first 3 authors) ---
        author_ok = None
        author_matches = 0
        if orig_top3 and r.get('author_surnames'):
            dblp_surnames_lower = [a.lower() for a in r['author_surnames']]
            author_matches = sum(1 for a in orig_top3 if a in dblp_surnames_lower)
            author_ok = author_matches > 0

        # --- Combined verdict ---
        # Reject only when BOTH year and author disagree (strong signal of wrong paper)
        if year_ok is False and author_ok is False:
            continue  # both disagree → wrong paper
        if year_ok is False and author_ok is None:
            continue  # year disagrees and no author data to override
        if year_ok is None and author_ok is False:
            continue  # author disagrees and no year data to override

        # Compute a composite score for ranking
        bonus = 0.0
        if year_ok is True:
            bonus += 0.03
        if author_ok is True:
            # Scale bonus: 1/3 authors match = 0.03, 2/3 = 0.05, 3/3 = 0.07
            bonus += 0.01 + 0.02 * min(author_matches, 3)
        composite = title_score + bonus

        scored.append((r, title_score, composite))

    if not scored:
        return None, 0.0

    # Sort: formal preferred, then highest composite, then latest year
    def rank_key(item):
        r, ts, comp = item
        formal = 1 if is_formal_key(r['key']) else 0
        return (formal, comp, r.get('year', ''))

    best_r, best_ts, best_comp = max(scored, key=rank_key)
    return best_r, best_ts


# ---------- Processing ----------

def process_entry(chunk, delay=1.0, known_key=None):
    """Try to match one entry on dblp. Returns (new_raw, matched: bool).

    If known_key is provided, skips search and directly downloads+validates.
    """
    title = extract_title(chunk['raw'])
    if not title:
        return chunk['raw'], False

    # Extract metadata for cross-validation
    orig_year = extract_year(chunk['raw'])
    orig_authors = extract_authors(chunk['raw'])

    if known_key:
        # Direct download path — skip search, still validate after download
        version = "formal" if is_formal_key(known_key) else "arXiv"
        print(f"  Re-downloading: {known_key} ({version})")

        bib_text = download_dblp_bib(known_key)
        time.sleep(delay)

        if not bib_text:
            return chunk['raw'], False

        # Validate the downloaded entry against original
        dl_title = extract_title(bib_text)
        dl_year = extract_year(bib_text)
        dl_authors = extract_authors(bib_text)

        if dl_title:
            t_score = fuzzy_match_score(title, dl_title)
            if t_score < MATCH_THRESHOLD:
                print(f"  VALIDATION FAILED: title mismatch ({t_score:.2f})")
                print(f"    Original: \"{clean_for_search(title)[:70]}\"")
                print(f"    Downloaded: \"{clean_for_search(dl_title)[:70]}\"")
                return chunk['raw'], False

        # Year cross-check
        year_ok = None
        if orig_year and dl_year:
            try:
                year_diff = abs(int(dl_year) - int(orig_year))
                year_ok = year_diff <= 1
            except (ValueError, TypeError):
                year_ok = None

        # Author cross-check (top 3)
        author_ok = None
        author_matches = 0
        orig_top3 = [a.lower() for a in (orig_authors or [])[:3]]
        if orig_top3 and dl_authors:
            dl_surnames_lower = [a.lower() for a in dl_authors]
            author_matches = sum(1 for a in orig_top3 if a in dl_surnames_lower)
            author_ok = author_matches > 0

        if year_ok is False and author_ok is False:
            print(f"  VALIDATION FAILED: year={orig_year}→{dl_year}, no author match")
            return chunk['raw'], False
        if year_ok is False and author_ok is None:
            print(f"  VALIDATION FAILED: year mismatch ({orig_year}→{dl_year}), no author data")
            return chunk['raw'], False
        if year_ok is None and author_ok is False:
            print(f"  VALIDATION FAILED: no author match, no year data")
            return chunk['raw'], False

        bonus_parts = []
        if year_ok is True:
            bonus_parts.append(f"year={dl_year}")
        if author_ok is True:
            bonus_parts.append(f"{author_matches}/3 authors")
        print(f"  Validated OK ({', '.join(bonus_parts) if bonus_parts else 'no cross-data'})")

        # Preserve user's citation key
        key_m = re.match(r'@\w+\s*\{\s*([^,]+),', chunk['raw'])
        if key_m:
            user_key = key_m.group(1).strip()
            bib_text = re.sub(
                r'(@\w+\s*\{\s*)[^,]+,',
                rf'\g<1>{user_key},',
                bib_text,
                count=1,
            )

        return bib_text.rstrip(), True

    # Normal search path
    clean_t = clean_for_search(title)
    print(f"  Searching: \"{clean_t[:80]}{'...' if len(clean_t) > 80 else ''}\"")
    if orig_year or orig_authors:
        meta_parts = []
        if orig_year:
            meta_parts.append(f"year={orig_year}")
        if orig_authors:
            top3 = orig_authors[:3]
            meta_parts.append(f"authors=[{', '.join(top3)}]")
        print(f"  Cross-validate: {', '.join(meta_parts)}")

    results = search_dblp(title)
    time.sleep(delay)

    if not results:
        return chunk['raw'], False

    best, score = select_best(results, title, orig_year=orig_year, orig_authors=orig_authors)
    if not best:
        return chunk['raw'], False

    dblp_key = best['key']
    version = "formal" if is_formal_key(dblp_key) else "arXiv"
    print(f"  Matched ({score:.2f}, {version}): {dblp_key}")

    bib_text = download_dblp_bib(dblp_key)
    time.sleep(delay)

    if not bib_text:
        return chunk['raw'], False

    # Preserve user's citation key — extract from original entry
    key_m = re.match(r'@\w+\s*\{\s*([^,]+),', chunk['raw'])
    if key_m:
        user_key = key_m.group(1).strip()
        bib_text = re.sub(
            r'(@\w+\s*\{\s*)[^,]+,',
            rf'\g<1>{user_key},',
            bib_text,
            count=1,
        )

    return bib_text.rstrip(), True


# ---------- Main ----------

def main():
    parser = argparse.ArgumentParser(description='Replace .bib entries with official dblp BibTeX')
    parser.add_argument('input', help='Path to input .bib file')
    parser.add_argument('--output', '-o', help='Output path (default: <input>_enriched.bib)')
    parser.add_argument('--delay', type=float, default=1.0, help='Delay between API requests (seconds)')
    parser.add_argument('--dry-run', action='store_true', help='Preview without writing')
    args = parser.parse_args()

    if not HAS_PYBTEX:
        print("Warning: pybtex not installed. Using raw parsing only.", file=sys.stderr)

    input_path = Path(args.input)
    if not input_path.exists():
        print(f"Error: File not found: {input_path}", file=sys.stderr)
        sys.exit(1)

    output_path = Path(args.output) if args.output else input_path.with_name(input_path.stem + '_enriched.bib')
    content = input_path.read_text(encoding='utf-8')
    chunks = split_bib_entries(content)

    entry_chunks = [c for c in chunks if c['kind'] == 'entry']
    print(f"Parsed {len(entry_chunks)} entries from {input_path.name}\n")

    replaced, not_found = 0, 0
    output_parts = []

    for chunk in chunks:
        if chunk['kind'] == 'comment':
            output_parts.append(chunk['raw'])
            continue
        title = extract_title(chunk['raw'])
        label = clean_for_search(title)[:60] if title else "(no title)"

        # If already has dblp biburl with a formal key, re-download + validate (skip search)
        biburl_m = re.search(r'biburl\s*=\s*\{https://dblp\.org/rec/([^}]+)\.bib\}', chunk['raw'], re.IGNORECASE)
        if biburl_m:
            existing_key = biburl_m.group(1).strip()
            if is_formal_key(existing_key):
                print(f"[REFRESH] {label}  (formal key: {existing_key})")
                new_raw, matched = process_entry(chunk, delay=args.delay, known_key=existing_key)
                if matched:
                    output_parts.append(new_raw)
                    replaced += 1
                    print()
                    continue
                # Validation failed or download failed → fall through to normal search
                print(f"  REFRESH failed, falling through to search...")
            # arXiv key → fall through to search for formal version

        print(f"[LOOKUP] {label}")
        new_raw, matched = process_entry(chunk, delay=args.delay)
        output_parts.append(new_raw)

        if matched:
            replaced += 1
        else:
            print(f"  NOT FOUND on dblp")
            if not re.search(r'%%\s*NOT FOUND ON DBLP', new_raw):
                output_parts[-1] = f"%% NOT FOUND ON DBLP\n{new_raw}"
            not_found += 1
        print()

    # Summary
    print("=" * 60)
    print(f"Summary: {replaced} replaced | {not_found} not found")
    print("=" * 60)

    if not args.dry_run:
        out = '\n\n'.join(p for p in output_parts if p.strip())
        output_path.write_text(out, encoding='utf-8', newline='\n')
        print(f"\nOutput: {output_path}")
    else:
        print("\n(dry-run mode, no file written)")


if __name__ == '__main__':
    main()
