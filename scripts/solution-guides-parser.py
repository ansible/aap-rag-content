"""Download and parse solution guides for RAG DB ingestion."""  # pylint: disable=invalid-name,import-error

import argparse
import json
import os
import re
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from aap_rag_content.utils import resolve_output_path

SOLUTION_GUIDES_WEB_PAGE = "https://ansible-tmm.github.io/solution-guides/"
METADATA_DIR = ".metadata"

RAW_BASE_URL = "https://raw.githubusercontent.com/ansible-tmm/solution-guides"
REF_FILE = os.path.join(os.path.dirname(__file__), "solution-guides-source-ref.txt")
STATUSES = {"published", "wip", "redirect", "meta"}
MAX_CATALOG_BYTES = 2 * 1024 * 1024
MAX_GUIDE_BYTES = 10 * 1024 * 1024


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """Reject redirects instead of following an upstream URL to another host."""

    def redirect_request(
        self, req, fp, code, msg, headers, newurl
    ):  # pylint: disable=unused-argument
        """Fail rather than following an untrusted redirect target."""
        raise ValueError(f"Unexpected redirect from {req.full_url} to {newurl}")


def fetch_bytes(url, limit):
    """Fetch a bounded HTTPS response without following redirects."""
    if urllib.parse.urlsplit(url).scheme != "https":
        raise ValueError(f"Refusing non-HTTPS URL: {url}")
    with urllib.request.build_opener(NoRedirect()).open(url, timeout=30) as response:
        data = response.read(limit + 1)
        if len(data) > limit:
            raise ValueError(f"Response exceeds {limit} bytes: {url}")
        return data


def validate_catalog_entry(entry, seen):
    """Validate one catalog entry before using its path or citation URL."""
    if not isinstance(entry, dict):
        raise ValueError(f"Invalid catalog entry: {entry!r}")
    slug, path, url, status = (entry.get(key) for key in ("slug", "path", "url", "status"))
    if (
        not isinstance(slug, str)
        or not re.fullmatch(r"README(?:-[A-Za-z0-9-]+)?", slug)
        or path != f"{slug}.md"
        or url != f"{SOLUTION_GUIDES_WEB_PAGE}{slug}"
        or status not in STATUSES
    ):
        raise ValueError(f"Invalid catalog entry: {entry!r}")
    if slug in seen:
        raise ValueError(f"Duplicate guide slug: {slug}")
    seen.add(slug)


def load_catalog(ref):
    """Validate a pinned catalog and return its explicitly published entries."""
    if not re.fullmatch(r"[0-9a-f]{40}", ref):
        raise ValueError("Source revision must be a full 40-character commit SHA")
    raw = fetch_bytes(f"{RAW_BASE_URL}/{ref}/guides-catalog.json", MAX_CATALOG_BYTES)
    catalog = json.loads(raw)
    if not isinstance(catalog, dict) or catalog.get("version") != 1:
        raise ValueError("Unsupported solution guides catalog version")
    if catalog.get("base_url") != SOLUTION_GUIDES_WEB_PAGE.rstrip("/"):
        raise ValueError("Unexpected solution guides base URL")
    policy = catalog.get("ingestion")
    if (
        not isinstance(policy, dict)
        or policy.get("include") != ["published"]
        or (policy.get("exclude") != ["wip", "redirect", "meta"])
    ):
        raise ValueError("Catalog ingestion policy changed; review before updating")
    entries = catalog.get("guides")
    if not isinstance(entries, list) or not entries:
        raise ValueError("Catalog has no guide entries")
    seen = set()
    for entry in entries:
        validate_catalog_entry(entry, seen)
    selected = [entry for entry in entries if entry["status"] == "published"]
    if not selected:
        raise ValueError("No published guides; refusing to create an empty corpus")
    return catalog, sorted(selected, key=lambda entry: entry["path"])


class SolutionGuidesParser:
    """Parse solution guide markdown files and generate metadata for RAG."""

    def __init__(self, repo_dir, out_dir):
        # repo_dir is a read-only source location and may legitimately live
        # outside the working directory; only the output dir is contained.
        self.repo_dir = repo_dir
        self.out_dir = resolve_output_path(out_dir)
        self.metadata_dir = os.path.join(self.out_dir, METADATA_DIR)

        if not os.path.isdir(self.out_dir):
            os.makedirs(self.out_dir)
        if not os.path.isdir(self.metadata_dir):
            os.makedirs(self.metadata_dir)

    def _build_web_url(self, source_file):
        """Return the GitHub Pages URL for a source file."""
        slug = source_file.replace(".md", "")
        return f"{SOLUTION_GUIDES_WEB_PAGE}{slug}"

    def _strip_leading_raw_tag(self, lines):
        """Return lines without a leading Jinja '{% raw %}' line."""
        if lines and lines[0].strip() == "{% raw %}":
            return lines[1:]
        return lines

    def _strip_trailing_endraw_tag(self, lines):
        """Return lines without a trailing Jinja '{% endraw %}' line."""
        if lines and lines[-1].strip() == "{% endraw %}":
            return lines[:-1]
        return lines

    def _unescape_markdown(self, text):
        """Return text with markdown backslash-escapes decoded."""
        return re.sub(r"\\([!\"#$%&'()*+,\-./:;<=>?@\[\\\]^_`{|}~])", r"\1", text)

    def _is_markdown_heading(self, line):
        """Return True if line is an ATX markdown heading."""
        return bool(re.match(r"#{1,6}\s", line.lstrip()))

    def _html_block_end(self, lines, start, tag):
        """Return the index of the closing tag for an opening tag at start.

        Returns None when the line at start is not that tag or no closing tag
        is found.
        """
        if start >= len(lines) or not re.match(
            rf"<{tag}\b", lines[start].lstrip(), flags=re.IGNORECASE
        ):
            return None
        close = re.compile(rf"</{tag}>", flags=re.IGNORECASE)
        end = start
        while end < len(lines):
            if close.search(lines[end]):
                return end
            end += 1
        return None

    def _preamble_block_end(self, lines, start):
        """Return (tag, end_index) for a preamble HTML block opening at start."""
        for tag in ("div", "style", "a"):
            end = self._html_block_end(lines, start, tag)
            if end is not None:
                return tag, end
        return None, None

    def _strip_preamble_html(self, lines):
        """Remove preamble HTML blocks before the first markdown heading.

        Drops leading <div>, <style>, and <a> blocks. Returns
        (first_div_html, remaining_lines). first_div_html is None when no
        preamble <div> is present.
        """
        remaining = []
        first_div = None
        idx = 0
        while idx < len(lines):
            if self._is_markdown_heading(lines[idx]):
                remaining.extend(lines[idx:])
                break
            tag, end = self._preamble_block_end(lines, idx)
            if end is not None:
                if tag == "div" and first_div is None:
                    first_div = "".join(lines[idx : end + 1])
                idx = end + 1
                continue
            remaining.append(lines[idx])
            idx += 1
        return first_div, remaining

    def _strip_leading_blank_lines(self, lines):
        """Return lines without a leading run of blank lines."""
        idx = 0
        while idx < len(lines) and not lines[idx].strip():
            idx += 1
        return lines[idx:]

    def _strip_html_comments(self, text):
        """Remove HTML comments from text."""
        while "<!--" in text:
            comment_start = text.find("<!--")
            comment_end = text.find("-->", comment_start + 4)
            if comment_end == -1:
                break
            text = (text[:comment_start] + text[comment_end + 3 :]).strip()
        return text

    def _title_from_h1(self, html):
        """Return the text of the first HTML <h1>, or None."""
        match = re.search(
            r"<h1\b[^>]*>(.*?)</h1>",
            html,
            flags=re.DOTALL | re.IGNORECASE,
        )
        if not match:
            return None
        title = self._strip_html_comments(match.group(1))
        title = re.sub(r"<[^>]+>", "", title)
        title = re.sub(r"\s+", " ", title).strip()
        return title or None

    def _extract_markdown_title(self, lines):
        """Return the first markdown H1 heading, stripping HTML comments."""
        for line in lines:
            if line.startswith("# "):
                title = self._strip_html_comments(line.lstrip("# ").strip())
                if title:
                    title = self._unescape_markdown(title)
                return title or None
        return None

    def _extract_title(self, lines):
        """Return the document title from a leading HTML h1 or markdown H1."""
        lines = self._strip_leading_raw_tag(lines)
        first_div, remaining = self._strip_preamble_html(lines)
        if first_div:
            title = self._title_from_h1(first_div)
            if title:
                return title
            lines = remaining
        return self._extract_markdown_title(lines)

    def _parse_file(self, source_file, web_url=None):
        """Copy a source file to out_dir (stripping images) and write metadata."""
        file_path = os.path.join(self.repo_dir, source_file)
        if not os.path.isfile(file_path):
            raise FileNotFoundError(file_path)

        with open(file_path, encoding="utf-8") as f:
            lines = f.readlines()

        title = self._extract_title(lines)
        if not title:
            raise ValueError(f"Missing title in published guide: {source_file}")
        if web_url is None:
            web_url = self._build_web_url(source_file)
        stem = source_file.replace(".md", "")
        _, body_lines = self._strip_preamble_html(self._strip_leading_raw_tag(lines))
        body_lines = self._strip_leading_blank_lines(body_lines)
        body_lines = self._strip_trailing_endraw_tag(body_lines)

        body = "".join(body_lines)
        # Active embeds do not belong in the RAG text, and should not be
        # passed through to a Markdown renderer by a future consumer.
        body = re.sub(
            r"<(iframe|script)\b[^>]*>.*?</\1\s*>",
            "",
            body,
            flags=re.IGNORECASE | re.DOTALL,
        )
        if re.search(r"<\s*(?:iframe|script)\b|javascript:|<[^>]*\son\w+\s*=", body, re.I):
            raise ValueError(f"Active HTML in published guide: {source_file}")
        body = re.sub(r"<img\s[^>]*>", "", body)
        body = re.sub(r"\[!\[[^\]]*\]\([^)]*\)\]\([^)]*\)", "", body)
        body = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", body)
        # Prepared files are plain RAG text, not renderable Markdown; avoid
        # committing upstream trailing spaces / multiple blank lines at EOF.
        body = "\n".join(line.rstrip() for line in body.splitlines()).rstrip() + "\n"
        if not body.strip():
            raise ValueError(f"Empty published guide: {source_file}")
        out_file = os.path.join(self.out_dir, source_file)
        with open(out_file, "w", encoding="utf-8") as f:
            f.write(body)

        metadata = {
            "title": title,
            "url": web_url,
            "path": source_file,
        }
        metadata_file = os.path.join(self.metadata_dir, f"{stem}.json")
        with open(metadata_file, "w", encoding="utf-8") as f:
            json.dump(metadata, f, indent=2)
            f.write("\n")

    def _check_url(self, url):
        """Return None if url is reachable, otherwise a description of the failure."""
        if urllib.parse.urlparse(url).scheme == "https":
            try:
                with urllib.request.build_opener(NoRedirect()).open(url, timeout=30) as response:
                    if 200 <= response.status < 400:
                        return None
                    return f"{url} (HTTP {response.status})"
            except urllib.error.HTTPError as e:
                return f"{url} (HTTP {e.code})"
            except (OSError, ValueError) as e:
                return f"{url} ({e})"
        return f"{url} (unsupported scheme)"

    def _verify_metadata_urls(self, guides):
        """Abort if any generated metadata URL is unreachable."""
        unreachable = []
        for guide in guides:
            source_file = guide["path"]
            stem = source_file.replace(".md", "")
            metadata_file = os.path.join(self.metadata_dir, f"{stem}.json")
            if not os.path.isfile(metadata_file):
                raise FileNotFoundError(metadata_file)
            with open(metadata_file, encoding="utf-8") as f:
                metadata = json.load(f)
            url = metadata.get("url")
            if not url:
                unreachable.append(f"{metadata_file}: missing url")
                continue
            print(f"Verifying {url}...")
            error = self._check_url(url)
            if error:
                unreachable.append(error)

        if unreachable:
            print(
                "ERROR: unreachable metadata URL(s):",
                file=sys.stderr,
            )
            for item in unreachable:
                print(f"  {item}", file=sys.stderr)
            sys.exit(1)

    def download_files(self, ref, guides):
        """Download selected guides from the same revision as the catalog."""
        if not os.path.isdir(self.repo_dir):
            os.makedirs(self.repo_dir)

        raw_base_url = f"{RAW_BASE_URL}/{ref}/"

        failures = []
        for guide in guides:
            source_file = guide["path"]
            url = raw_base_url + source_file
            dest = os.path.join(self.repo_dir, source_file)
            print(f"Downloading {source_file}...")
            try:
                content = fetch_bytes(url, MAX_GUIDE_BYTES)
                with open(dest, "wb") as out:
                    out.write(content)
            except (OSError, ValueError) as e:
                print(
                    f"ERROR: failed to download {source_file}: {e}",
                    file=sys.stderr,
                )
                failures.append(source_file)

        if failures:
            print(
                f"\n{len(failures)} download(s) failed: {', '.join(failures)}",
                file=sys.stderr,
            )
            print(
                "Aborting to avoid producing an incomplete corpus.",
                file=sys.stderr,
            )
            sys.exit(1)

    def run(self, guides):
        """Parse all source files and write plaintext output with metadata."""
        for guide in guides:
            self._parse_file(guide["path"], guide["url"])
        self._verify_metadata_urls(guides)


def validate_output_entry(item):
    """Reject anything other than a generated guide, metadata directory or manifest."""
    expected = (
        (item.name == METADATA_DIR and item.is_dir())
        or (item.name == "catalog-source.json" and item.is_file())
        or (item.is_file() and re.fullmatch(r"README(?:-[A-Za-z0-9-]+)?\.md", item.name))
    )
    if item.is_symlink() or not expected:
        raise ValueError(f"Unexpected file in guide output: {item.path}")


def validate_metadata_entry(item):
    """Reject symlinks and non-guide metadata before replacing an output tree."""
    if item.is_symlink() or not (
        item.is_file() and re.fullmatch(r"README(?:-[A-Za-z0-9-]+)?\.json", item.name)
    ):
        raise ValueError(f"Unexpected metadata file: {item.path}")


def validate_output_dir(target):
    """Refuse to replace an output tree containing unrelated or symlinked files."""
    if os.path.islink(target):
        raise ValueError("Refusing to replace symlinked output directory")
    if not os.path.exists(target):
        return
    if not os.path.isdir(target):
        raise ValueError("Output path is not a directory")
    for item in os.scandir(target):
        validate_output_entry(item)
    metadata_dir = os.path.join(target, METADATA_DIR)
    if os.path.exists(metadata_dir):
        for item in os.scandir(metadata_dir):
            validate_metadata_entry(item)


def prepare(ref, repo_dir, out_dir, skip_download=False):
    """Stage all guides, validate citations, then atomically replace the corpus."""
    catalog, guides = load_catalog(ref)
    target = resolve_output_path(out_dir)
    validate_output_dir(target)
    # out_dir is an operator-supplied CLI path, not an HTTP/LLM input. The
    # resolver rejects relative escapes; validate_output_dir refuses a
    # symlinked target, symlinked entries, unknown files and non-directories.
    # Absolute output paths are an explicitly supported operator choice.
    parent = os.path.dirname(target)
    os.makedirs(parent, exist_ok=True)  # NOSONAR - validated operator output path
    with tempfile.TemporaryDirectory(prefix=".guides-stage-", dir=parent) as stage:
        stage_out = os.path.join(stage, "output")
        source_dir = repo_dir if skip_download else os.path.join(stage, "source")
        parser = SolutionGuidesParser(source_dir, stage_out)
        if not skip_download:
            parser.download_files(ref, guides)
        parser.run(guides)
        previous = (
            {name for name in os.listdir(target) if name.endswith(".md")}
            if (os.path.isdir(target))
            else set()
        )
        current = {guide["path"] for guide in guides}
        changed = sorted(
            name
            for name in previous & current
            if Path(target, name).read_bytes() != Path(stage_out, name).read_bytes()  # NOSONAR
        )
        print(f"Selection: added={sorted(current - previous)}")
        print(f"Selection: removed={sorted(previous - current)}")
        print(f"Content changed={changed}")
        manifest = {
            "ref": ref,
            "version": catalog["version"],
            "generated": catalog.get("generated"),
            "paths": sorted(current),
        }
        with open(os.path.join(stage_out, "catalog-source.json"), "w", encoding="utf-8") as f:
            json.dump(manifest, f, indent=2)
            f.write("\n")
        backup = os.path.join(stage, "backup")
        if os.path.exists(target):
            os.replace(target, backup)  # NOSONAR - validated generated output only
        try:
            os.replace(stage_out, target)  # NOSONAR - validated generated output only
        except OSError:
            if os.path.exists(backup):
                os.replace(backup, target)  # NOSONAR - restore previous validated output
            raise


def main():
    """Entry point for the solution guides parser CLI."""
    start = time.time()
    try:
        arg_parser = argparse.ArgumentParser()
        arg_parser.add_argument("-o", "--out-dir", default="solution-guides-plaintext")
        arg_parser.add_argument("-r", "--repo-dir", default="solution-guides")
        arg_parser.add_argument("--ref", help="Override the checked-in source commit SHA")
        arg_parser.add_argument(
            "--skip-download",
            action="store_true",
            help="Skip downloading source files from the repository",
        )
        args = arg_parser.parse_args()

        with open(REF_FILE, encoding="utf-8") as f:
            ref = args.ref or f.read().strip()
        prepare(ref, args.repo_dir, args.out_dir, args.skip_download)
    finally:
        print(f"Execution time: {(time.time() - start):.3f} secs")


if __name__ == "__main__":
    main()
