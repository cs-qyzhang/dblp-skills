#!/usr/bin/env python3
"""cite_to_bib.py - Extract \\cite keys from .tex and generate .bib from dblp.

Usage:
    python cite_to_bib.py <paper.tex> [--bib extra.bib] [--output refs.bib] [--delay 1.0]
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

# ---------- Constants ----------

STOP_WORDS = {
    'a', 'an', 'the', 'and', 'or', 'for', 'in', 'on', 'of', 'to', 'with',
    'is', 'are', 'from', 'by', 'as', 'at', 'be', 'it', 'its', 'that',
    'this', 'these', 'those', 'not', 'no', 'but', 'if', 'so', 'do',
    'can', 'will', 'has', 'have', 'had', 'was', 'were', 'been', 'being',
    'all', 'each', 'every', 'both', 'few', 'more', 'most', 'other',
    'some', 'such', 'than', 'too', 'very', 'just', 'about', 'above',
    'after', 'again', 'also', 'any', 'because', 'before', 'between',
    'into', 'through', 'during', 'here', 'there', 'up', 'out', 'off',
    'over', 'under', 'until', 'while', 'how', 'what', 'when', 'where',
    'which', 'who', 'whom', 'why', 'new', 'based', 'using', 'via',
    'towards', 'toward', 'into', 'across', 'along', 'around',
}

VENUE_ABBREV = {
    'Neural Information Processing Systems': 'NeurIPS',
    'International Conference on Machine Learning': 'ICML',
    'International Conference on Learning Representations': 'ICLR',
    'Annual Meeting of the Association for Computational Linguistics': 'ACL',
    'Empirical Methods in Natural Language Processing': 'EMNLP',
    'North American Chapter of the Association for Computational Linguistics': 'NAACL',
    'Operating Systems Design and Implementation': 'OSDI',
    'Symposium on Operating Systems Principles': 'SOSP',
    'Computer Architecture': 'ISCA',
    'High Performance Computer Architecture': 'HPCA',
    'File and Storage Technologies': 'FAST',
    'Networked Systems Design and Implementation': 'NSDI',
    'Annual Technical Conference': 'ATC',
    'SIGCOMM': 'SIGCOMM',
    'Knowledge Discovery and Data Mining': 'KDD',
    'Computer Vision and Pattern Recognition': 'CVPR',
    'International Conference on Computer Vision': 'ICCV',
    'European Conference on Computer Vision': 'ECCV',
    'Management of Data': 'SIGMOD',
    'Very Large Data Bases': 'VLDB',
    'International Conference on Data Engineering': 'ICDE',
    'Software Engineering': 'ICSE',
    'Conference on Fairness': 'FAccT',
    'Information and Computation': 'IandC',
    'Machine Learning and Systems': 'MLSys',
    'Natural Language Generation': 'INLG',
    'Parallel Processing': 'ICPP',
}

SYSTEM_NAMES = {
    'flashattention': 'FlashAttention',
    'vllm': 'vLLM',
    'pagedattention': 'PagedAttention',
    'sglang': 'SGLang',
    'orin': 'Orin',
    'orca': 'Orca',
    'distserve': 'DistServe',
    'splitwise': 'Splitwise',
    'sarathi': 'Sarathi',
    'mooncake': 'Mooncake',
    'infinigen': 'InfiniGen',
    'nano': 'NanoFlow',
    'nanoflow': 'NanoFlow',
    'minference': 'MInference',
    'duoattention': 'DuoAttention',
    'lserve': 'LServe',
    'h2o': 'H2O',
    'gqa': 'GQA',
    'streamingllm': 'StreamingLLM',
    'longbench': 'LongBench',
    'qasper': 'QASPER',
    'qmsum': 'QMSum',
    're': 'ReAct',
    'react': 'ReAct',
    'toolformer': 'Toolformer',
    'deepseek': 'DeepSeek',
    'impress': 'IMPRESS',
    'quest': 'QUEST',
    'kvpr': 'KVPR',
    'neo': 'NEO',
    'arkvale': 'ArkVale',
    'razorattention': 'RazorAttention',
    'retrievalattention': 'RetrievalAttention',
    'cachedattention': 'CachedAttention',
    'pqcache': 'PQCache',
    'servegen': 'ServeGen',
    'aegaeon': 'Aegaeon',
    'serverlessllm': 'ServerlessLLM',
}

MATCH_THRESHOLD = 0.82
DBLP_SEARCH_API = "https://dblp.org/search/publ/api"


# ---------- Citation extraction ----------

def extract_cite_keys(tex_content):
    """Extract all unique citation keys from LaTeX cite commands."""
    patterns = [
        r'\\cite\s*\{([^}]+)\}',
        r'\\citep\s*\{([^}]+)\}',
        r'\\citet\s*\{([^}]+)\}',
        r'\\citeauthor\s*\{([^}]+)\}',
        r'\\citeyear\s*\{([^}]+)\}',
        r'\\nocite\s*\{([^}]+)\}',
        r'\\citealp\s*\{([^}]+)\}',
        r'\\citealt\s*\{([^}]+)\}',
        r'\\fullcite\s*\{([^}]+)\}',
        r'\\Cite\s*\{([^}]+)\}',
        r'\\Citep\s*\{([^}]+)\}',
        r'\\Citet\s*\{([^}]+)\}',
    ]
    raw_keys = set()
    for pat in patterns:
        for m in re.finditer(pat, tex_content):
            for key in m.group(1).split(','):
                k = key.strip()
                if k and '/' not in k and '.' not in k:
                    raw_keys.add(k)
    seen = set()
    unique = []
    for k in raw_keys:
        lk = k.lower()
        if lk not in seen:
            seen.add(lk)
            unique.append(k)
    return unique


# ---------- Bibliography extraction ----------

def extract_inline_bib(tex_content):
    """Extract bib info from \\bibitem blocks in the tex."""
    bib = {}
    pattern = re.compile(r'\\bibitem\s*(?:\[[^\]]*\])?\s*\{([^}]+)\}', re.MULTILINE)
    for m in pattern.finditer(tex_content):
        key = m.group(1).strip()
        start = m.end()
        next_m = pattern.search(tex_content, start)
        text = tex_content[start:next_m.start() if next_m else start + 500].strip()

        title_m = re.search(r'[.!?]\s*["\']?([A-Z][^.!?\n]{10,150})', text)
        author_m = re.match(r'([A-Z][a-zA-Z]+(?:\s+[A-Z]\.?\s*[A-Z][a-zA-Z]+)*\s*(?:,|and)\s*.+)', text)

        entry = {'raw_text': text[:300]}
        if title_m:
            entry['title'] = title_m.group(1).strip().rstrip('.')
        if author_m:
            entry['authors'] = author_m.group(1).strip()
        bib[key] = entry
    return bib


def parse_bib_file(bib_path):
    """Parse .bib file. Returns {key: {'title': ..., 'raw': ...}}."""
    result = {}
    content = Path(bib_path).read_text(encoding='utf-8')
    entry_re = re.compile(r'@(\w+)\s*\{([^,]+),', re.IGNORECASE)
    for m in entry_re.finditer(content):
        key = m.group(2).strip()
        start = m.start()
        brace_depth = 0
        started = False
        i = start
        while i < len(content):
            if content[i] == '{':
                brace_depth += 1
                started = True
            elif content[i] == '}':
                brace_depth -= 1
                if started and brace_depth == 0:
                    raw = content[start:i + 1]
                    title_m = re.search(r'\btitle\s*=\s*\{(.+?)\}\s*[,}]', raw, re.IGNORECASE | re.DOTALL)
                    title = title_m.group(1).strip() if title_m else ''
                    result[key] = {'title': title, 'raw': raw}
                    break
            i += 1
    return result


def find_associated_bib(tex_path, tex_content):
    """Locate a .bib file referenced by \\bibliography{} or co-located."""
    if tex_path:
        tex_dir = Path(tex_path).parent
        for name in ['references.bib', 'ref.bib', 'bibliography.bib', 'refs.bib',
                     Path(tex_path).stem + '.bib']:
            p = tex_dir / name
            if p.exists():
                print(f"Found associated bib: {p}")
                return parse_bib_file(p)

    bib_m = re.search(r'\\bibliography\s*\{([^}]+)\}', tex_content)
    if bib_m and tex_path:
        tex_dir = Path(tex_path).parent
        for ref in bib_m.group(1).split(','):
            p = tex_dir / (ref.strip() + '.bib')
            if p.exists():
                print(f"Found referenced bib: {p}")
                return parse_bib_file(p)
    return {}


# ---------- dblp API ----------

def search_dblp(title, max_results=5):
    query = clean_title_for_search(title)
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
        venue = ', '.join(str(v) for v in venue_raw) if isinstance(venue_raw, list) else str(venue_raw)
        results.append({'key': dblp_key, 'title': str(pub_title), 'year': year, 'venue': venue})
    return results


def download_dblp_bib(dblp_key):
    url = f"https://dblp.org/rec/{dblp_key}.bib"
    try:
        req = urllib.request.Request(url, headers={'User-Agent': 'dblp-skill/1.0'})
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.read().decode('utf-8')
    except Exception:
        return None


# ---------- Title cleaning ----------

def clean_title_for_search(title):
    if not title:
        return ""
    t = title
    t = re.sub(r'\$[^$]+\$', '', t)
    t = re.sub(r'\\(text|textbf|textit|emph|mathrm|mathbf|mathcal|mathit)\{([^}]*)\}', r'\2', t)
    t = re.sub(r'\\[a-zA-Z]+\*', '', t)
    t = re.sub(r'\\[a-zA-Z]+\{[^}]*\}', '', t)
    t = re.sub(r'\\[&%$#_]', lambda m: {'\\&': '&', '\\%': '%', '\\$': '$', '\\#': '#', '\\_': '_'}.get(m.group(), ''), t)
    t = re.sub(r'[{}]', '', t)
    t = re.sub(r'~', ' ', t)
    return re.sub(r'\s+', ' ', t).strip()


def clean_for_compare(title):
    t = clean_title_for_search(title).lower()
    t = re.sub(r'[^\w\s]', '', t)
    t = re.sub(r"\b(a|an|the|and|or|for|in|on|of|to|with|from|by|is|are)\b", '', t)
    return re.sub(r'\s+', ' ', t).strip()


def fuzzy_match_score(a, b):
    return SequenceMatcher(None, clean_for_compare(a), clean_for_compare(b)).ratio()


def is_formal_key(dblp_key):
    if dblp_key.startswith('journals/corr/'):
        return False
    return dblp_key.startswith('conf/') or dblp_key.startswith('journals/')


def select_best(results, target_title):
    scored = [(r, fuzzy_match_score(r['title'], target_title)) for r in results]
    scored = [(r, s) for r, s in scored if s >= MATCH_THRESHOLD]
    if not scored:
        return None, 0.0
    formal = [(r, s) for r, s in scored if is_formal_key(r['key'])]
    if formal:
        return max(formal, key=lambda x: (x[1], x[0].get('year', '')))
    arxiv = [(r, s) for r, s in scored if r['key'].startswith('journals/corr/')]
    if arxiv:
        return arxiv[0]
    return scored[0]


# ---------- Citation key generation ----------

def get_venue_abbrev(venue_str, title=''):
    """Derive a short venue abbreviation from the venue string."""
    if not venue_str:
        return ''
    for full, abbrev in VENUE_ABBREV.items():
        if full.lower() in venue_str.lower():
            return abbrev
    for m in re.finditer(r'\b([A-Z]{2,8})\b', venue_str):
        abbr = m.group(1)
        if abbr not in ('USA', 'IEEE', 'ACM', 'USENIX', 'PMLR', 'LLM', 'AI', 'ML', 'NLP', 'CV', 'GPU', 'CPU', 'KV'):
            return abbr
    return ''


def generate_citation_key(title, year, venue, authors=''):
    """Generate a readable citation key like FlashAttentionNeurIPS22."""
    year_short = str(year)[-2:] if year else ''
    clean_title = clean_title_for_search(title)
    words = [w for w in re.findall(r'\b[A-Za-z]+\b', clean_title) if w.lower() not in STOP_WORDS and len(w) > 1]

    keyword = words[0] if words else 'Paper'
    if words and len(words[0]) <= 3 and len(words) > 1:
        keyword = words[1]

    # Check for well-known system names
    title_lower = clean_title.lower()
    for name_lower, display in SYSTEM_NAMES.items():
        if name_lower in title_lower:
            keyword = display
            break

    venue_short = get_venue_abbrev(venue, title)

    if keyword and venue_short and year_short:
        key = f"{keyword}{venue_short}{year_short}"
    elif keyword and year_short:
        key = f"{keyword}{year_short}"
    else:
        first_author = authors.split(',')[0].split()[-1] if authors else 'Unknown'
        key = f"{first_author}{year_short}{keyword}"

    return re.sub(r'[^a-zA-Z0-9]', '', key)[:40]


def rename_key_in_bib(bib_text, old_key, new_key):
    """Replace the citation key inside a BibTeX entry string."""
    return re.sub(
        rf'(@\w+\s*\{{\s*){re.escape(old_key)}(\s*,)',
        rf'\g<1>{new_key}\2',
        bib_text,
        count=1,
    )


# ---------- Main ----------

def main():
    parser = argparse.ArgumentParser(description='Extract \\cite keys from .tex and generate .bib from dblp')
    parser.add_argument('tex_file', help='Path to .tex file')
    parser.add_argument('--bib', nargs='*', default=[], help='Additional .bib file(s) for title lookup')
    parser.add_argument('--output', '-o', help='Output .bib path (default: <tex>_references.bib)')
    parser.add_argument('--delay', type=float, default=1.0, help='Delay between API requests (seconds)')
    args = parser.parse_args()

    tex_path = Path(args.tex_file)
    if not tex_path.exists():
        print(f"Error: File not found: {tex_path}", file=sys.stderr)
        sys.exit(1)

    output_path = Path(args.output) if args.output else tex_path.with_name(tex_path.stem + '_references.bib')
    tex_content = tex_path.read_text(encoding='utf-8')

    # ---- Phase 1: Extract keys & titles ----
    print(f"Reading {tex_path.name}...")
    cite_keys = extract_cite_keys(tex_content)
    print(f"Found {len(cite_keys)} unique citation keys\n")

    inline_bib = extract_inline_bib(tex_content)
    if inline_bib:
        print(f"Found {len(inline_bib)} inline \\bibitem entries")

    assoc_bib = find_associated_bib(tex_path, tex_content)
    if assoc_bib:
        print(f"Loaded {len(assoc_bib)} entries from associated .bib")

    explicit_bib = {}
    for bp in args.bib:
        p = Path(bp)
        if p.exists():
            fb = parse_bib_file(p)
            print(f"Loaded {len(fb)} entries from {p.name}")
            explicit_bib.update(fb)

    all_keys = list(dict.fromkeys(cite_keys + list(inline_bib.keys())))
    print(f"\nTotal unique keys to process: {len(all_keys)}\n")

    # ---- Phase 2: Lookup on dblp ----
    entries = {}
    key_mapping = {}
    not_found_keys = []

    for i, key in enumerate(all_keys, 1):
        print(f"[{i}/{len(all_keys)}] Processing: {key}")

        title = None
        if key in inline_bib and 'title' in inline_bib[key]:
            title = inline_bib[key]['title']
        if not title and key in assoc_bib and assoc_bib[key].get('title'):
            title = assoc_bib[key]['title']
        if not title and key in explicit_bib and explicit_bib[key].get('title'):
            title = explicit_bib[key]['title']

        if not title:
            print(f"  No title found, skipping dblp lookup")
            raw = None
            if key in inline_bib:
                raw = inline_bib[key].get('raw')
            elif key in assoc_bib:
                raw = assoc_bib[key].get('raw')
            elif key in explicit_bib:
                raw = explicit_bib[key].get('raw')
            if raw:
                entries[key] = raw
            else:
                entries[key] = f"%% NOT FOUND ON DBLP - no title available\n@misc{{{key},\n  title = {{{{TODO: add title}}}},\n  year = {{{{TODO}}}}\n}}"
            not_found_keys.append(key)
            key_mapping[key] = key
            continue

        results = search_dblp(title, max_results=5)
        time.sleep(args.delay)

        best, score = select_best(results, title)
        if best:
            dblp_key = best['key']
            version = "formal" if is_formal_key(dblp_key) else "arXiv"
            bib_text = download_dblp_bib(dblp_key)
            time.sleep(args.delay)

            if bib_text:
                new_ck = generate_citation_key(best['title'], best['year'], best['venue'])
                bib_text = rename_key_in_bib(bib_text, dblp_key, new_ck)
                entries[key] = bib_text.strip()
                key_mapping[key] = new_ck
                print(f"  Matched ({score:.2f}, {version}): {dblp_key} -> {new_ck}")
                continue

        print(f"  NOT FOUND on dblp")
        raw = None
        if key in assoc_bib:
            raw = assoc_bib[key].get('raw')
        elif key in explicit_bib:
            raw = explicit_bib[key].get('raw')
        if raw:
            entries[key] = f"%% NOT FOUND ON DBLP\n{raw.strip()}"
        else:
            entries[key] = f"%% NOT FOUND ON DBLP\n@misc{{{key},\n  title = {{{title}}},\n  year = {{{{TODO}}}}\n}}"
        not_found_keys.append(key)
        key_mapping[key] = key

    # ---- Phase 3: Write output ----
    used_keys = set()
    final_parts = []
    for old_key in all_keys:
        raw = entries.get(old_key, '')
        new_key = key_mapping.get(old_key, old_key)
        if new_key in used_keys and new_key != old_key:
            new_key = f"{new_key}b"
        used_keys.add(new_key)
        final_parts.append(raw)

    bib_out = '\n\n'.join(final_parts)
    output_path.write_text(bib_out, encoding='utf-8', newline='\n')
    print(f"\nBibTeX written to: {output_path}")

    # Key mapping file
    mapping_path = output_path.with_name(output_path.stem + '_key_mapping.txt')
    lines = [f"# Key Mapping: {tex_path.name} -> {output_path.name}\n"]
    matched = [(k, v) for k, v in key_mapping.items() if k not in not_found_keys]
    if matched:
        lines.append("## Matched on dblp (old -> new):\n")
        for old, new in matched:
            lines.append(f"\\cite{{{old}}} -> \\cite{{{new}}}")
    if not_found_keys:
        lines.append("\n## Not found on dblp (key unchanged):\n")
        for k in not_found_keys:
            lines.append(f"\\cite{{{k}}} -> \\cite{{{k}}}  %% NOT FOUND")
    mapping_path.write_text('\n'.join(lines), encoding='utf-8', newline='\n')
    print(f"Key mapping written to: {mapping_path}")

    matched_n = len(matched)
    nf = len(not_found_keys)
    print(f"\nSummary: {matched_n} matched | {nf} not found | {len(all_keys)} total")


if __name__ == '__main__':
    main()
