import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree

import profile


def pull(number, state="OPEN", repo="org/project", visibility="PUBLIC"):
    return {
        "number": number, "state": state,
        "repository": {"nameWithOwner": repo, "visibility": visibility,
                       "owner": {"avatarUrl": "https://avatars.githubusercontent.com/u/1"}},
    }


def page(*prs, more=False):
    connection = {"nodes": list(prs), "pageInfo": {"hasNextPage": more}}
    return {"data": {"user": {"pullRequests": connection}}}


class ProfileTests(unittest.TestCase):
    def test_public_contributions_across_pages(self):
        pages = [
            page(pull(1), pull(2, "CLOSED"), pull(3, visibility="PRIVATE"), more=True),
            page(pull(4, repo="qIW9/foo"), pull(5, "MERGED"), pull(1), pull(1, repo="another/project")),
        ]
        groups = profile.public_pulls(pages)
        self.assertEqual(set(groups), {"org/project", "another/project"})
        self.assertEqual(set(groups["org/project"]), {1, 5})
        self.assertEqual(profile.counts(groups["org/project"]), (1, 1))

    def test_incomplete_data_does_not_replace_the_profile(self):
        for pages in [[], [page()], [page(pull(1), more=True)], [{"errors": ["incomplete"]}]]:
            with self.assertRaises(ValueError):
                profile.public_pulls(pages)

    def test_refresh_only_updates_charts(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(profile, "ROOT", Path(temp)):
            root = Path(temp)
            (root / ".github").mkdir()
            readme = root / "README.md"
            readme.write_text("Personal introduction")
            data = json.dumps([page(pull(1))])
            with patch.object(profile.subprocess, "check_output", return_value=data), patch.object(profile, "avatars", return_value={}):
                profile.main()
                self.assertEqual(readme.read_text(), "Personal introduction")
                folder = root / ".github/readme"
                self.assertEqual({p.name for p in folder.iterdir()}, {"pull-requests-light.svg", "pull-requests-dark.svg"})
                readme.unlink()
                with patch.object(Path, "write_text") as write:
                    profile.main()
                    write.assert_not_called()

    def test_chart_reflects_new_merged_and_closed_prs(self):
        for prs, expected in [
            ([pull(1)], (0, 1)),
            ([pull(1, "MERGED"), pull(2)], (1, 1)),
            ([pull(1, "MERGED"), pull(2, "CLOSED")], (1, 0)),
        ]:
            rows = profile.chart_rows(profile.public_pulls([page(*prs)]))
            self.assertEqual(rows[0][2:], expected)

    def test_chart_preserves_labels_and_tie_order(self):
        prs = [pull(1, repo=name) for name in ("org/new", "vllm-project/vllm", "sgl-project/sglang")]
        rows = profile.chart_rows(profile.public_pulls([page(*prs)]))
        self.assertEqual([row[0] for row in rows], ["SGLang", "vLLM", "new"])

    def test_both_charts_count_every_pr_and_use_cached_icons(self):
        prs = [pull(1, repo=f"org/project-{i}") for i in range(12)] + [pull(2, "MERGED", repo="org/project-1")]
        rows = profile.chart_rows(profile.public_pulls([page(*prs)]))
        self.assertEqual(rows[0][0], "project-1")
        self.assertEqual(sum(m + o for _, _, m, o in rows), 13)
        self.assertLess(len(rows), len(prs) - 1)
        icons = {rows[0][1]: "data:image/png;base64,QQ=="}
        with tempfile.TemporaryDirectory() as temp, patch.object(profile, "urlopen") as fetch:
            path = Path(temp) / "chart.svg"
            for dark in (False, True):
                svg = profile.render_chart(rows, icons, dark)
                self.assertIn("1 merged · 12 open", ElementTree.fromstring(svg).find("{*}title").text)
                path.write_text(svg)
                self.assertEqual(profile.avatars(rows, path), icons)
            fetch.assert_not_called()

    def test_unavailable_avatar(self):
        rows = profile.chart_rows(profile.public_pulls([page(pull(1))]))
        with tempfile.TemporaryDirectory() as temp, patch.object(profile, "urlopen", side_effect=OSError):
            icons = profile.avatars(rows, Path(temp) / "chart.svg")
        self.assertNotIn("<image", profile.render_chart(rows, icons, False))


if __name__ == "__main__":
    unittest.main()
