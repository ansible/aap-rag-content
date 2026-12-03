# Copyright 2025 Red Hat, Inc.
# All Rights Reserved.
#
#    Licensed under the Apache License, Version 2.0 (the "License"); you may
#    not use this file except in compliance with the License. You may obtain
#    a copy of the License at
#
#         http://www.apache.org/licenses/LICENSE-2.0
#
#    Unless required by applicable law or agreed to in writing, software
#    distributed under the License is distributed on an "AS IS" BASIS, WITHOUT
#    WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied. See the
#    License for the specific language governing permissions and limitations
#    under the License.
"""Tests for solution_guides_parser module."""

# pylint: disable=C0415,import-error,protected-access
import copy
import importlib
import json
import sys
import urllib.error
from pathlib import Path
from unittest.mock import call, patch

import pytest

repo_root = Path(__file__).parent.parent.parent
sys.path.insert(0, str(repo_root / "src"))
sys.path.insert(0, str(repo_root / "scripts"))

# The module file uses hyphens (solution-guides-parser.py), so we need importlib
_mod = importlib.import_module("solution-guides-parser")
SolutionGuidesParser = _mod.SolutionGuidesParser
GUIDES = [
    {
        "path": "README-AIOps.md",
        "url": "https://ansible-tmm.github.io/solution-guides/README-AIOps",
    },
    {"path": "README-EDB.md", "url": "https://ansible-tmm.github.io/solution-guides/README-EDB"},
]
_urllib_request = _mod.urllib.request


class TestSolutionGuidesParserInit:
    """Test cases for SolutionGuidesParser initialization."""

    def test_init_creates_directories(self, tmp_path):
        """Test __init__ creates out_dir and .metadata when they don't exist."""
        out_dir = str(tmp_path / "output")
        repo_dir = str(tmp_path / "repo")
        parser = SolutionGuidesParser(repo_dir, out_dir)

        assert Path(out_dir).is_dir()
        assert Path(out_dir, ".metadata").is_dir()
        assert parser.repo_dir == repo_dir
        assert parser.out_dir == out_dir

    def test_init_existing_directories(self, tmp_path):
        """Test __init__ succeeds when directories already exist."""
        out_dir = tmp_path / "output"
        out_dir.mkdir()
        (out_dir / ".metadata").mkdir()
        repo_dir = str(tmp_path / "repo")

        parser = SolutionGuidesParser(repo_dir, str(out_dir))
        assert parser.out_dir == str(out_dir)


class TestBuildWebUrl:
    """Test cases for _build_web_url."""

    def test_build_web_url(self, tmp_path):
        """Test URL generation from a source filename."""
        parser = SolutionGuidesParser(str(tmp_path / "repo"), str(tmp_path / "out"))
        url = parser._build_web_url("README-AIOps.md")
        assert url == "https://ansible-tmm.github.io/solution-guides/README-AIOps"

    def test_build_web_url_different_file(self, tmp_path):
        """Test URL generation with a different filename."""
        parser = SolutionGuidesParser(str(tmp_path / "repo"), str(tmp_path / "out"))
        url = parser._build_web_url("README-EDB.md")
        assert url == "https://ansible-tmm.github.io/solution-guides/README-EDB"


class TestExtractTitle:
    """Test cases for _extract_title."""

    def test_extract_title_simple(self, tmp_path):
        """Test extracting a simple H1 title."""
        parser = SolutionGuidesParser(str(tmp_path / "repo"), str(tmp_path / "out"))
        title = parser._extract_title(["# My Title\n"])
        assert title == "My Title"

    def test_extract_title_strips_html_comment(self, tmp_path):
        """Test that HTML comments are stripped from titles."""
        parser = SolutionGuidesParser(str(tmp_path / "repo"), str(tmp_path / "out"))
        title = parser._extract_title(["# Title <!-- omit in toc -->\n"])
        assert title == "Title"

    def test_extract_title_no_heading(self, tmp_path):
        """Test that None is returned when no H1 heading exists."""
        parser = SolutionGuidesParser(str(tmp_path / "repo"), str(tmp_path / "out"))
        title = parser._extract_title(["No heading here\n", "Just text\n"])
        assert title is None

    def test_extract_title_skips_non_h1(self, tmp_path):
        """Test that non-H1 headings are skipped."""
        parser = SolutionGuidesParser(str(tmp_path / "repo"), str(tmp_path / "out"))
        title = parser._extract_title(["## H2 heading\n", "# H1 heading\n"])
        assert title == "H1 heading"

    def test_extract_title_from_html_h1(self, tmp_path):
        """Test extracting a title from <h1> inside a leading HTML div."""
        parser = SolutionGuidesParser(str(tmp_path / "repo"), str(tmp_path / "out"))
        title = parser._extract_title(
            [
                '<div class="guide-header">\n',
                "\n",
                "<h1>AIOps automation with Ansible</h1>\n",
                "\n",
                '<span class="badge">Solution Guide</span>\n',
                "\n",
                "</div>\n",
                "\n",
                "## Overview\n",
            ]
        )
        assert title == "AIOps automation with Ansible"

    def test_extract_title_skips_raw_tag(self, tmp_path):
        """Test that a leading '{% raw %}' line is ignored when finding the title."""
        parser = SolutionGuidesParser(str(tmp_path / "repo"), str(tmp_path / "out"))
        title = parser._extract_title(
            [
                "{% raw %}\n",
                '<div class="guide-header">\n',
                "<h1>Zero Trust Architecture</h1>\n",
                "</div>\n",
            ]
        )
        assert title == "Zero Trust Architecture"

    def test_extract_title_html_preferred_over_markdown(self, tmp_path):
        """Test that a leading HTML h1 is used instead of a later markdown H1."""
        parser = SolutionGuidesParser(str(tmp_path / "repo"), str(tmp_path / "out"))
        title = parser._extract_title(
            [
                '<div class="guide-header">\n',
                "<h1>HTML Title</h1>\n",
                "</div>\n",
                "# Markdown Title\n",
            ]
        )
        assert title == "HTML Title"

    def test_extract_title_div_without_h1_falls_back_to_markdown(self, tmp_path):
        """Test markdown H1 fallback when the leading div has no h1."""
        parser = SolutionGuidesParser(str(tmp_path / "repo"), str(tmp_path / "out"))
        title = parser._extract_title(
            [
                '<div class="guide-header">\n',
                "<span>badge</span>\n",
                "</div>\n",
                "# Fallback Title\n",
            ]
        )
        assert title == "Fallback Title"

    def test_extract_title_html_h1_strips_inner_tags(self, tmp_path):
        """Test that tags inside <h1> are stripped from the title."""
        parser = SolutionGuidesParser(str(tmp_path / "repo"), str(tmp_path / "out"))
        title = parser._extract_title(
            [
                "<div>\n",
                "<h1>AIOps <em>automation</em></h1>\n",
                "</div>\n",
            ]
        )
        assert title == "AIOps automation"

    def test_extract_title_unescapes_markdown(self, tmp_path):
        """Test that markdown backslash-escapes are decoded in the H1 fallback."""
        parser = SolutionGuidesParser(str(tmp_path / "repo"), str(tmp_path / "out"))
        title = parser._extract_title(
            ["# LogicMonitor \\+ Ansible Automation Platform: AIOps Solution Guide\n"]
        )
        assert title == "LogicMonitor + Ansible Automation Platform: AIOps Solution Guide"


class TestParseFile:
    """Test cases for _parse_file."""

    def test_parse_file_strips_html_img(self, tmp_path):
        """Test that HTML img tags are removed from output."""
        repo_dir = tmp_path / "repo"
        out_dir = tmp_path / "out"
        repo_dir.mkdir()
        source = repo_dir / "test.md"
        source.write_text(
            '# Title\nBefore <img src="x.png" alt="y"> After\n',
            encoding="utf-8",
        )

        parser = SolutionGuidesParser(str(repo_dir), str(out_dir))
        parser._parse_file("test.md")

        result = (out_dir / "test.md").read_text(encoding="utf-8")
        assert "<img" not in result
        assert "Before  After" in result

    def test_parse_file_strips_markdown_image(self, tmp_path):
        """Test that markdown images ![alt](url) are removed from output."""
        repo_dir = tmp_path / "repo"
        out_dir = tmp_path / "out"
        repo_dir.mkdir()
        source = repo_dir / "test.md"
        source.write_text(
            "# Title\nSee ![alt text](https://example.com/img.png) here\n",
            encoding="utf-8",
        )

        parser = SolutionGuidesParser(str(repo_dir), str(out_dir))
        parser._parse_file("test.md")

        result = (out_dir / "test.md").read_text(encoding="utf-8")
        assert "![" not in result
        assert "See  here" in result

    def test_parse_file_strips_linked_image(self, tmp_path):
        """Test that linked images [![alt](img)](link) are removed."""
        repo_dir = tmp_path / "repo"
        out_dir = tmp_path / "out"
        repo_dir.mkdir()
        source = repo_dir / "test.md"
        source.write_text(
            "# Title\n[![diagram](img.png)](https://link.com)\n",
            encoding="utf-8",
        )

        parser = SolutionGuidesParser(str(repo_dir), str(out_dir))
        parser._parse_file("test.md")

        result = (out_dir / "test.md").read_text(encoding="utf-8")
        assert "[![" not in result
        assert "![" not in result

    def test_parse_file_strips_active_embeds(self, tmp_path):
        """Do not embed remote iframe or script markup in RAG content."""
        repo = tmp_path / "repo"
        repo.mkdir()
        (repo / "test.md").write_text(
            '# Title\nBefore <iframe src="https://example.com"></iframe> after\n'
            "<script>alert(1)</script>\n",
            encoding="utf-8",
        )
        parser = SolutionGuidesParser(str(repo), str(tmp_path / "out"))
        parser._parse_file("test.md")
        body = (tmp_path / "out" / "test.md").read_text(encoding="utf-8")
        assert "<iframe" not in body
        assert "<script" not in body
        assert "Before  after" in body

    @pytest.mark.parametrize(
        "markup", ["<script>alert(1)", '<div onload="alert(1)">', '<a href="javascript:alert(1)">']
    )
    def test_parse_file_rejects_active_markup(self, tmp_path, markup):
        """An unclosed tag or event handler fails before replacing the corpus."""
        repo = tmp_path / "repo"
        repo.mkdir()
        (repo / "test.md").write_text("# Title\n" + markup, encoding="utf-8")
        parser = SolutionGuidesParser(str(repo), str(tmp_path / "out"))
        with pytest.raises(ValueError, match="Active HTML"):
            parser._parse_file("test.md")

    def test_parse_file_writes_metadata_json(self, tmp_path):
        """Test that metadata JSON is written with correct title, url, path."""
        repo_dir = tmp_path / "repo"
        out_dir = tmp_path / "out"
        repo_dir.mkdir()
        source = repo_dir / "README-AIOps.md"
        source.write_text("# AIOps Guide\nContent here.\n", encoding="utf-8")

        parser = SolutionGuidesParser(str(repo_dir), str(out_dir))
        parser._parse_file("README-AIOps.md")

        metadata_file = out_dir / ".metadata" / "README-AIOps.json"
        assert metadata_file.exists()

        raw = metadata_file.read_text(encoding="utf-8")
        metadata = json.loads(raw)
        assert metadata["title"] == "AIOps Guide"
        assert metadata["url"] == "https://ansible-tmm.github.io/solution-guides/README-AIOps"
        assert metadata["path"] == "README-AIOps.md"
        assert raw.endswith("}\n")

    def test_parse_file_missing_source(self, tmp_path):
        """Test that missing source files abort rather than silently dropping guides."""
        repo_dir = tmp_path / "repo"
        out_dir = tmp_path / "out"
        repo_dir.mkdir()

        parser = SolutionGuidesParser(str(repo_dir), str(out_dir))
        with pytest.raises(FileNotFoundError, match=r"nonexistent\.md"):
            parser._parse_file("nonexistent.md")
        assert not (out_dir / "nonexistent.md").exists()
        assert not (out_dir / ".metadata" / "nonexistent.json").exists()

    def test_parse_file_preserves_non_image_content(self, tmp_path):
        """Test that non-image markdown content passes through unchanged."""
        repo_dir = tmp_path / "repo"
        out_dir = tmp_path / "out"
        repo_dir.mkdir()
        content = (
            "# Main Title\n"
            "## Section\n"
            "Regular paragraph text.\n"
            "[A link](https://example.com)\n"
            "- bullet point\n"
            "```python\ncode block\n```\n"
        )
        source = repo_dir / "test.md"
        source.write_text(content, encoding="utf-8")

        parser = SolutionGuidesParser(str(repo_dir), str(out_dir))
        parser._parse_file("test.md")

        result = (out_dir / "test.md").read_text(encoding="utf-8")
        assert result == content

    def test_parse_file_omits_raw_tag_and_leading_div(self, tmp_path):
        """Test that '{% raw %}' and the leading HTML div are omitted from output."""
        repo_dir = tmp_path / "repo"
        out_dir = tmp_path / "out"
        repo_dir.mkdir()
        source = repo_dir / "README-AIOps.md"
        source.write_text(
            "{% raw %}\n"
            '<div class="guide-header">\n'
            "\n"
            "<h1>AIOps automation with Ansible</h1>\n"
            "\n"
            '<span class="badge">Solution Guide</span>\n'
            "\n"
            "</div>\n"
            "\n"
            "## Overview\n"
            "Body text.\n"
            "{% endraw %}\n",
            encoding="utf-8",
        )

        parser = SolutionGuidesParser(str(repo_dir), str(out_dir))
        parser._parse_file("README-AIOps.md")

        result = (out_dir / "README-AIOps.md").read_text(encoding="utf-8")
        assert "{% raw %}" not in result
        assert "{% endraw %}" not in result
        assert "<div" not in result
        assert "</div>" not in result
        assert "<h1>" not in result
        assert result.startswith("## Overview\n")
        assert "Body text." in result

        metadata = json.loads(
            (out_dir / ".metadata" / "README-AIOps.json").read_text(encoding="utf-8")
        )
        assert metadata["title"] == "AIOps automation with Ansible"

    def test_parse_file_omits_leading_div_without_raw_tag(self, tmp_path):
        """Test that a leading HTML div is omitted even without '{% raw %}'."""
        repo_dir = tmp_path / "repo"
        out_dir = tmp_path / "out"
        repo_dir.mkdir()
        source = repo_dir / "test.md"
        source.write_text(
            '<div class="guide-header">\n'
            "<h1>High Availability and Disaster Recovery</h1>\n"
            "</div>\n"
            "\n"
            "## Overview\n"
            "Content here.\n",
            encoding="utf-8",
        )

        parser = SolutionGuidesParser(str(repo_dir), str(out_dir))
        parser._parse_file("test.md")

        result = (out_dir / "test.md").read_text(encoding="utf-8")
        assert "<div" not in result
        assert "<h1>" not in result
        assert result.startswith("## Overview\n")

        metadata = json.loads((out_dir / ".metadata" / "test.json").read_text(encoding="utf-8"))
        assert metadata["title"] == "High Availability and Disaster Recovery"

    def test_parse_file_omits_additional_divs_before_markdown(self, tmp_path):
        """Test that extra preamble <div>s before the first heading are omitted."""
        repo_dir = tmp_path / "repo"
        out_dir = tmp_path / "out"
        repo_dir.mkdir()
        source = repo_dir / "README-AIOps.md"
        source.write_text(
            "{% raw %}\n"
            '<div class="guide-header">\n'
            "<h1>AIOps automation with Ansible</h1>\n"
            "</div>\n"
            "\n"
            "<style>\n"
            "  div#toc { display: none; }\n"
            "</style>\n"
            "\n"
            '<div class="guide-hero-callout">\n'
            "  <p>Ansible unlocks AIOps</p>\n"
            "</div>\n"
            "\n"
            '<a href="assets/images/diagram.png">diagram</a>\n'
            "\n"
            "## Overview\n"
            '<div class="guide-outcome">Keep this body div.</div>\n'
            "Body text.\n",
            encoding="utf-8",
        )

        parser = SolutionGuidesParser(str(repo_dir), str(out_dir))
        parser._parse_file("README-AIOps.md")

        result = (out_dir / "README-AIOps.md").read_text(encoding="utf-8")
        assert "{% raw %}" not in result
        assert "guide-header" not in result
        assert "guide-hero-callout" not in result
        assert "<h1>" not in result
        assert "<style>" not in result
        assert "div#toc" not in result
        assert '<a href="assets/images/diagram.png">diagram</a>' not in result
        assert result.startswith("## Overview\n")
        assert '<div class="guide-outcome">Keep this body div.</div>' in result
        assert "Body text." in result

        metadata = json.loads(
            (out_dir / ".metadata" / "README-AIOps.json").read_text(encoding="utf-8")
        )
        assert metadata["title"] == "AIOps automation with Ansible"

    def test_parse_file_keeps_style_and_anchor_after_heading(self, tmp_path):
        """Test that <style> and <a> tags after the first heading are kept."""
        repo_dir = tmp_path / "repo"
        out_dir = tmp_path / "out"
        repo_dir.mkdir()
        source = repo_dir / "test.md"
        source.write_text(
            '<div class="guide-header">\n'
            "<h1>Title</h1>\n"
            "</div>\n"
            "<style>div#toc { display: none; }</style>\n"
            '<a href="assets/images/diagram.png">preamble</a>\n'
            "## Overview\n"
            "<style>body { color: black; }</style>\n"
            '<a href="https://example.com">Keep this body link.</a>\n',
            encoding="utf-8",
        )

        parser = SolutionGuidesParser(str(repo_dir), str(out_dir))
        parser._parse_file("test.md")

        result = (out_dir / "test.md").read_text(encoding="utf-8")
        assert "div#toc" not in result
        assert "preamble" not in result
        assert "<style>body { color: black; }</style>" in result
        assert '<a href="https://example.com">Keep this body link.</a>' in result

    def test_parse_file_strips_leading_blank_lines(self, tmp_path):
        """Test that leading blank lines are removed from plaintext output."""
        repo_dir = tmp_path / "repo"
        out_dir = tmp_path / "out"
        repo_dir.mkdir()
        source = repo_dir / "test.md"
        source.write_text(
            '<div class="guide-header">\n'
            "<h1>Title</h1>\n"
            "</div>\n"
            "\n"
            "\n"
            "## Overview\n"
            "\n"
            "Body text.\n",
            encoding="utf-8",
        )

        parser = SolutionGuidesParser(str(repo_dir), str(out_dir))
        parser._parse_file("test.md")

        result = (out_dir / "test.md").read_text(encoding="utf-8")
        assert result == "## Overview\n\nBody text.\n"

    def test_parse_file_omits_trailing_endraw_tag(self, tmp_path):
        """Test that a trailing '{% endraw %}' line is omitted from output."""
        repo_dir = tmp_path / "repo"
        out_dir = tmp_path / "out"
        repo_dir.mkdir()
        source = repo_dir / "test.md"
        source.write_text(
            "{% raw %}\n# Title\nBody text.\n{% endraw %}\n",
            encoding="utf-8",
        )

        parser = SolutionGuidesParser(str(repo_dir), str(out_dir))
        parser._parse_file("test.md")

        result = (out_dir / "test.md").read_text(encoding="utf-8")
        assert "{% raw %}" not in result
        assert "{% endraw %}" not in result
        assert result == "# Title\nBody text.\n"

    def test_run_calls_parse_for_all_source_files(self, tmp_path):
        """Test run() parses the catalog's selected entries only."""
        parser = SolutionGuidesParser(str(tmp_path / "repo"), str(tmp_path / "out"))

        with (
            patch.object(parser, "_parse_file") as mock_parse,
            patch.object(parser, "_verify_metadata_urls") as mock_verify,
        ):
            parser.run(GUIDES)

            assert mock_parse.call_count == len(GUIDES)
            expected_calls = [call(g["path"], g["url"]) for g in GUIDES]
            mock_parse.assert_has_calls(expected_calls, any_order=False)
            mock_verify.assert_called_once_with(GUIDES)


class TestDownloadFiles:
    """Test cases for download_files."""

    def test_download_files_success(self, tmp_path):
        """Test selected paths are downloaded from the pinned revision."""
        repo_dir = tmp_path / "repo"
        parser = SolutionGuidesParser(str(repo_dir), str(tmp_path / "out"))

        ref = "a" * 40
        with patch.object(_mod, "fetch_bytes", return_value=b"# Guide\n") as fetch:
            parser.download_files(ref, GUIDES)

        assert fetch.call_count == len(GUIDES)
        for guide in GUIDES:
            fetch.assert_any_call(
                f"{_mod.RAW_BASE_URL}/{ref}/{guide['path']}", _mod.MAX_GUIDE_BYTES
            )
            assert (repo_dir / guide["path"]).read_bytes() == b"# Guide\n"

    def test_download_files_http_error_aborts(self, tmp_path, capsys):
        """Test that download failures cause sys.exit(1)."""
        repo_dir = tmp_path / "repo"
        parser = SolutionGuidesParser(str(repo_dir), str(tmp_path / "out"))

        with (
            patch.object(
                _mod,
                "fetch_bytes",
                side_effect=urllib.error.HTTPError("u", 404, "Not Found", {}, None),
            ),
            pytest.raises(SystemExit, match="1"),
        ):
            parser.download_files("a" * 40, GUIDES)

        captured = capsys.readouterr()
        assert "ERROR" in captured.err
        assert "README-AIOps.md" in captured.err
        assert "Aborting" in captured.err

    def test_download_files_timeout_aborts(self, tmp_path, capsys):
        """Test that a timeout causes sys.exit(1)."""
        repo_dir = tmp_path / "repo"
        parser = SolutionGuidesParser(str(repo_dir), str(tmp_path / "out"))

        with (
            patch.object(_mod, "fetch_bytes", side_effect=TimeoutError("timed out")),
            pytest.raises(SystemExit, match="1"),
        ):
            parser.download_files("a" * 40, GUIDES)

        captured = capsys.readouterr()
        assert "ERROR" in captured.err
        assert "README-EDB.md" in captured.err

    def test_download_files_url_error_aborts(self, tmp_path, capsys):
        """Test that URLError (DNS/connection) causes sys.exit(1)."""
        repo_dir = tmp_path / "repo"
        parser = SolutionGuidesParser(str(repo_dir), str(tmp_path / "out"))

        with (
            patch.object(
                _mod, "fetch_bytes", side_effect=urllib.error.URLError("Name resolution failed")
            ),
            pytest.raises(SystemExit, match="1"),
        ):
            parser.download_files("a" * 40, GUIDES)

        captured = capsys.readouterr()
        assert "ERROR" in captured.err
        assert f"{len(GUIDES)} download(s) failed" in captured.err

    def test_download_files_creates_repo_dir(self, tmp_path):
        """Test that repo_dir is created if it doesn't exist."""
        repo_dir = tmp_path / "new_repo"
        assert not repo_dir.exists()

        parser = SolutionGuidesParser(str(repo_dir), str(tmp_path / "out"))

        with patch.object(_mod, "fetch_bytes", return_value=b"# Guide\n"):
            parser.download_files("a" * 40, GUIDES)

        assert repo_dir.is_dir()


class TestVerifyMetadataUrls:
    """Test cases for _verify_metadata_urls."""

    @staticmethod
    def _write_metadata(out_dir, stem, url):
        meta_dir = out_dir / ".metadata"
        meta_dir.mkdir(parents=True, exist_ok=True)
        (meta_dir / f"{stem}.json").write_text(
            json.dumps({"title": "Title", "url": url, "path": f"{stem}.md"}),
            encoding="utf-8",
        )

    def test_verify_metadata_urls_success(self, tmp_path):
        """Test that reachable metadata URLs do not abort the script."""
        out_dir = tmp_path / "out"
        parser = SolutionGuidesParser(str(tmp_path / "repo"), str(out_dir))
        url = "https://ansible-tmm.github.io/solution-guides/README-AIOps"
        self._write_metadata(out_dir, "README-AIOps", url)

        with patch.object(_urllib_request, "build_opener") as opener:
            opener.return_value.open.return_value.__enter__.return_value.status = 200
            parser._verify_metadata_urls(GUIDES[:1])

        opener.return_value.open.assert_called_once_with(url, timeout=30)

    def test_verify_metadata_urls_http_error_aborts(self, tmp_path, capsys):
        """Test that an HTTP error causes sys.exit(1) and prints the URL."""
        out_dir = tmp_path / "out"
        parser = SolutionGuidesParser(str(tmp_path / "repo"), str(out_dir))
        url = "https://ansible-tmm.github.io/solution-guides/README-AIOps"
        self._write_metadata(out_dir, "README-AIOps", url)

        def side_effect(checked_url, timeout=None):  # pylint: disable=unused-argument
            raise urllib.error.HTTPError(checked_url, 404, "Not Found", {}, None)

        with (
            patch.object(_urllib_request, "build_opener") as opener,
            pytest.raises(SystemExit, match="1"),
        ):
            opener.return_value.open.side_effect = side_effect
            parser._verify_metadata_urls(GUIDES[:1])

        captured = capsys.readouterr()
        assert "ERROR" in captured.err
        assert "unreachable" in captured.err
        assert url in captured.err
        assert "HTTP 404" in captured.err

    def test_verify_metadata_urls_connection_error_aborts(self, tmp_path, capsys):
        """Test that a connection error causes sys.exit(1) and prints the URL."""
        out_dir = tmp_path / "out"
        parser = SolutionGuidesParser(str(tmp_path / "repo"), str(out_dir))
        url = "https://ansible-tmm.github.io/solution-guides/README-EDB"
        self._write_metadata(out_dir, "README-EDB", url)

        def side_effect(checked_url, timeout=None):  # pylint: disable=unused-argument
            raise urllib.error.URLError("Name resolution failed")

        with (
            patch.object(_urllib_request, "build_opener") as opener,
            pytest.raises(SystemExit, match="1"),
        ):
            opener.return_value.open.side_effect = side_effect
            parser._verify_metadata_urls(GUIDES[1:])

        captured = capsys.readouterr()
        assert "ERROR" in captured.err
        assert url in captured.err

    def test_run_verifies_metadata_urls(self, tmp_path):
        """Test that run() verifies metadata URLs after parsing."""
        parser = SolutionGuidesParser(str(tmp_path / "repo"), str(tmp_path / "out"))

        with (
            patch.object(parser, "_parse_file") as mock_parse,
            patch.object(parser, "_verify_metadata_urls") as mock_verify,
        ):
            parser.run(GUIDES)

        assert mock_parse.call_count == len(GUIDES)
        mock_verify.assert_called_once_with(GUIDES)


class TestFetchBytes:
    """Test cases for the bounded HTTPS fetch helper."""

    def test_rejects_non_https(self):
        """Plain HTTP sources are refused before any request is made."""
        with pytest.raises(ValueError, match="non-HTTPS"):
            _mod.fetch_bytes("http://example.com/README-guide.md", 10)

    def test_returns_body_within_limit(self):
        """A response smaller than the limit is returned unchanged."""
        with patch.object(_mod.urllib.request, "build_opener") as opener:
            response = opener.return_value.open.return_value.__enter__.return_value
            response.read.return_value = b"# Guide\n"
            assert _mod.fetch_bytes("https://example.com/README-guide.md", 100) == b"# Guide\n"


class TestCatalogSelection:
    """Validate untrusted catalog input before it controls file or network access."""

    REF = "a" * 40

    @staticmethod
    def entry(slug, status="published", **extra):
        """Make one catalog entry."""
        return {
            "slug": slug,
            "path": f"{slug}.md",
            "url": f"{_mod.SOLUTION_GUIDES_WEB_PAGE}{slug}",
            "status": status,
            "type": "use-case",
            **extra,
        }

    def catalog(self):
        """Create a catalog with published and excluded children."""
        return {
            "version": 1,
            "generated": "2026-12-02",
            "base_url": _mod.SOLUTION_GUIDES_WEB_PAGE.rstrip("/"),
            "ingestion": {"include": ["published"], "exclude": ["wip", "redirect", "meta"]},
            "guides": [
                self.entry("README-parent"),
                self.entry("README-child", parent="README-parent"),
                self.entry("README-wip-child", "wip", parent="README-parent"),
                self.entry("README-redirect", "redirect"),
                self.entry("README-meta", "meta"),
            ],
        }

    def load(self, catalog):
        """Load a mocked catalog without network access."""
        with patch.object(_mod, "fetch_bytes", return_value=json.dumps(catalog).encode()) as fetch:
            result = _mod.load_catalog(self.REF)
        fetch.assert_called_once_with(
            f"{_mod.RAW_BASE_URL}/{self.REF}/guides-catalog.json", _mod.MAX_CATALOG_BYTES
        )
        return result

    def test_published_child_only(self):
        """Do not inherit publication status from a published parent."""
        _, guides = self.load(self.catalog())
        assert [g["slug"] for g in guides] == ["README-child", "README-parent"]

    @pytest.mark.parametrize(
        "mutation",
        [
            lambda d: d.update(version=2),
            lambda d: d.update(guides=[]),
            lambda d: d.update(base_url="https://example.com"),
            lambda d: d["ingestion"].update(include=["published", "wip"]),
            lambda d: d["guides"].append(copy.deepcopy(d["guides"][0])),
            lambda d: d["guides"][0].update(status="draft"),
            lambda d: d["guides"][0].update(path="../README-parent.md"),
            lambda d: d["guides"][0].update(url="https://example.com/README-parent"),
            lambda d: d.update(
                guides=[
                    {
                        "slug": "README-only",
                        "status": "wip",
                        "path": "README-only.md",
                        "url": _mod.SOLUTION_GUIDES_WEB_PAGE + "README-only",
                    }
                ]
            ),
        ],
    )
    def test_invalid_catalog_fails_closed(self, mutation):
        """Reject malformed entries, policy drift, duplicates and empty selections."""
        catalog = self.catalog()
        mutation(catalog)
        with pytest.raises(ValueError):
            self.load(catalog)

    @pytest.mark.parametrize("ref", ["main", "a" * 39, "../../main"])
    def test_unpinned_ref_rejected(self, ref):
        """Require a complete commit SHA, not a mutable branch name."""
        with pytest.raises(ValueError, match="commit SHA"):
            _mod.load_catalog(ref)

    def test_cli_passes_pinned_ref_and_operator_paths(self, monkeypatch, tmp_path):
        """The CLI defaults to the checked-in pin, but permits explicit output paths."""
        out = tmp_path / "prepared"
        monkeypatch.setattr(_mod.sys, "argv", ["parser", "-o", str(out), "--skip-download"])
        with patch.object(_mod, "prepare") as prepare:
            _mod.main()
        prepare.assert_called_once_with(
            "b77de26689a9540b2ffa9464a2be45108ef89b17",
            "solution-guides",
            str(out),
            True,
        )

    def test_cli_ref_override(self, monkeypatch):
        """The explicit immutable revision is passed through for reviewable refreshes."""
        monkeypatch.setattr(_mod.sys, "argv", ["parser", "--ref", self.REF])
        with patch.object(_mod, "prepare") as prepare:
            _mod.main()
        prepare.assert_called_once_with(
            self.REF, "solution-guides", "solution-guides-plaintext", False
        )

    def test_output_path_rejects_relative_escape(self, tmp_path, monkeypatch):
        """Reject relative path traversal before touching the output parent."""
        monkeypatch.chdir(tmp_path)
        with patch.object(_mod, "load_catalog", return_value=(self.catalog(), [])):
            with pytest.raises(ValueError, match="outside|escap"):
                _mod.prepare(self.REF, str(tmp_path / "source"), "../outside")
        assert not (tmp_path.parent / "outside").exists()

    def test_output_path_rejects_symlink(self, tmp_path):
        """Never replace a symlinked output directory or follow its contents."""
        real = tmp_path / "real"
        real.mkdir()
        (real / "README-keep.md").write_text("keep", encoding="utf-8")
        linked = tmp_path / "linked"
        linked.symlink_to(real, target_is_directory=True)
        with patch.object(_mod, "load_catalog", return_value=(self.catalog(), [])):
            with pytest.raises(ValueError, match="symlinked"):
                _mod.prepare(self.REF, str(tmp_path / "source"), str(linked))
        assert (real / "README-keep.md").read_text(encoding="utf-8") == "keep"

    def test_output_path_rejects_symlinked_guide(self, tmp_path):
        """A guide file symlink cannot be discarded during a corpus refresh."""
        out = tmp_path / "out"
        out.mkdir()
        (out / "README-guide.md").symlink_to(tmp_path / "other.md")
        with pytest.raises(ValueError, match="Unexpected file"):
            _mod.validate_output_dir(str(out))

    def test_output_path_rejects_symlinked_metadata(self, tmp_path):
        """A metadata symlink cannot be traversed or replaced."""
        out = tmp_path / "out"
        meta = out / _mod.METADATA_DIR
        meta.mkdir(parents=True)
        (meta / "README-guide.json").symlink_to(tmp_path / "other.json")
        with pytest.raises(ValueError, match="Unexpected metadata"):
            _mod.validate_output_dir(str(out))

    def test_missing_source_preserves_old_output(self, tmp_path):
        """Do not touch output if any selected guide is missing."""
        out = tmp_path / "out"
        out.mkdir()
        (out / "README-old.md").write_text("old", encoding="utf-8")
        source = tmp_path / "source"
        source.mkdir()
        guides = self.catalog()["guides"][:2]
        (source / "README-parent.md").write_text("# Parent\n", encoding="utf-8")
        with patch.object(_mod, "load_catalog", return_value=(self.catalog(), guides)):
            with pytest.raises(FileNotFoundError, match="README-child"):
                _mod.prepare(self.REF, str(source), str(out), skip_download=True)
        assert (out / "README-old.md").read_text(encoding="utf-8") == "old"

    def test_unreachable_citation_preserves_old_output(self, tmp_path):
        """Do not replace output when even one citation fails verification."""
        out = tmp_path / "out"
        out.mkdir()
        (out / "README-old.md").write_text("old", encoding="utf-8")
        source = tmp_path / "source"
        source.mkdir()
        guides = self.catalog()["guides"][:2]
        for guide in guides:
            (source / guide["path"]).write_text("# Title\nBody\n", encoding="utf-8")
        with (
            patch.object(_mod, "load_catalog", return_value=(self.catalog(), guides)),
            patch.object(SolutionGuidesParser, "_check_url", return_value="HTTP 404"),
        ):
            with pytest.raises(SystemExit):
                _mod.prepare(self.REF, str(source), str(out), skip_download=True)
        assert (out / "README-old.md").read_text(encoding="utf-8") == "old"

    def test_replaces_stale_files_and_records_pin(self, tmp_path):
        """Old guide text and metadata leave the corpus together."""
        out = tmp_path / "out"
        meta = out / ".metadata"
        meta.mkdir(parents=True)
        (out / "README-old.md").write_text("old", encoding="utf-8")
        (meta / "README-old.json").write_text("{}", encoding="utf-8")
        source = tmp_path / "source"
        source.mkdir()
        guides = self.catalog()["guides"][:2]
        for guide in guides:
            (source / guide["path"]).write_text("# Title\nBody\n", encoding="utf-8")
        with (
            patch.object(_mod, "load_catalog", return_value=(self.catalog(), guides)),
            patch.object(SolutionGuidesParser, "_check_url", return_value=None),
        ):
            _mod.prepare(self.REF, str(source), str(out), skip_download=True)
        assert {p.name for p in out.glob("*.md")} == {g["path"] for g in guides}
        assert {p.name for p in meta.glob("*.json")} == {g["slug"] + ".json" for g in guides}
        assert json.loads((out / "catalog-source.json").read_text())["ref"] == self.REF

    def test_refuses_to_delete_unrelated_files(self, tmp_path):
        """Never replace a directory containing unexpected user data."""
        out = tmp_path / "out"
        out.mkdir()
        (out / "notes.txt").write_text("keep", encoding="utf-8")
        with patch.object(_mod, "load_catalog", return_value=(self.catalog(), [])):
            with pytest.raises(ValueError, match="Unexpected file"):
                _mod.prepare(self.REF, str(tmp_path / "source"), str(out))
        assert (out / "notes.txt").read_text(encoding="utf-8") == "keep"

    def test_final_swap_failure_restores_old_output(self, tmp_path):
        """Even a failure after validation restores the previous corpus."""
        out = tmp_path / "out"
        out.mkdir()
        (out / "README-old.md").write_text("old", encoding="utf-8")
        source = tmp_path / "source"
        source.mkdir()
        guides = self.catalog()["guides"][:2]
        for guide in guides:
            (source / guide["path"]).write_text("# Title\nBody\n", encoding="utf-8")
        real_replace = _mod.os.replace

        def fail_second_swap(src, dest):
            """Simulate a rename failure after the old directory moves to backup."""
            if str(src).endswith("/output") and str(dest) == str(out):
                raise OSError("simulated rename failure")
            return real_replace(src, dest)

        with (
            patch.object(_mod, "load_catalog", return_value=(self.catalog(), guides)),
            patch.object(SolutionGuidesParser, "_check_url", return_value=None),
            patch.object(_mod.os, "replace", side_effect=fail_second_swap),
        ):
            with pytest.raises(OSError, match="rename failure"):
                _mod.prepare(self.REF, str(source), str(out), skip_download=True)
        assert (out / "README-old.md").read_text(encoding="utf-8") == "old"

    def test_missing_title_fails(self, tmp_path):
        """The build requires a title in every guide's metadata."""
        repo = tmp_path / "repo"
        repo.mkdir()
        (repo / "README-untitled.md").write_text("No heading here", encoding="utf-8")
        parser = SolutionGuidesParser(str(repo), str(tmp_path / "out"))
        with pytest.raises(ValueError, match="Missing title"):
            parser._parse_file("README-untitled.md")

    def test_validate_entry_rejects_non_mapping(self):
        """A non-object catalog entry is rejected before any key is read."""
        with pytest.raises(ValueError, match="Invalid catalog entry"):
            _mod.validate_catalog_entry("README-parent", set())

    def test_empty_published_guide_fails(self, tmp_path):
        """A guide with only a title has no text to ingest."""
        repo = tmp_path / "repo"
        repo.mkdir()
        (repo / "README-empty.md").write_text("<div><h1>Title</h1></div>\n", encoding="utf-8")
        parser = SolutionGuidesParser(str(repo), str(tmp_path / "out"))
        with pytest.raises(ValueError, match="Empty published guide"):
            parser._parse_file("README-empty.md")

    def test_missing_metadata_file_fails(self, tmp_path):
        """Citation verification cannot pass without generated metadata."""
        parser = SolutionGuidesParser(str(tmp_path / "repo"), str(tmp_path / "out"))
        with pytest.raises(FileNotFoundError, match="README-missing.json"):
            parser._verify_metadata_urls([{"path": "README-missing.md"}])

    def test_output_dir_may_not_exist_but_must_be_a_directory(self, tmp_path):
        """A missing target is created later, but a plain file is refused."""
        assert _mod.validate_output_dir(str(tmp_path / "missing")) is None
        not_a_dir = tmp_path / "not-a-dir"
        not_a_dir.write_text("x", encoding="utf-8")
        with pytest.raises(ValueError, match="not a directory"):
            _mod.validate_output_dir(str(not_a_dir))

    def test_prepare_downloads_unless_skipped(self, tmp_path):
        """The default path downloads the selected guides from the pinned ref."""
        guides = []
        with (
            patch.object(_mod, "load_catalog", return_value=(self.catalog(), guides)),
            patch.object(SolutionGuidesParser, "download_files") as download,
        ):
            _mod.prepare(self.REF, str(tmp_path / "source"), str(tmp_path / "out"))
        download.assert_called_once_with(self.REF, guides)

    def test_download_response_size_and_redirect(self):
        """Reject unbounded downloads and redirects to untrusted hosts."""
        with patch.object(_mod.urllib.request, "build_opener") as opener:
            response = opener.return_value.open.return_value.__enter__.return_value
            response.read.return_value = b"12345"
            with pytest.raises(ValueError, match="exceeds"):
                _mod.fetch_bytes("https://raw.githubusercontent.com/safe", 4)
        handler = _mod.NoRedirect()
        request = _mod.urllib.request.Request("https://raw.githubusercontent.com/safe")
        with pytest.raises(ValueError, match="Unexpected redirect"):
            handler.redirect_request(request, None, 302, "", {}, "http://127.0.0.1/")
