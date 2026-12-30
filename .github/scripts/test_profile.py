import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree

import profile


def pull(number, state="OPEN", repo="org/project", visibility="PUBLIC", *,
         created_at="2026-01-01T00:00:00Z", merged_at=None):
    return {
        "number": number, "state": state,
        "createdAt": created_at, "mergedAt": (merged_at or created_at) if state == "MERGED" else None,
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

    def test_sample_repositories_are_excluded_before_counting(self):
        pages = [
            page(pull(1, "MERGED", "apache/dubbo-go-samples"), pull(2, repo="org/Sample"), more=True),
            page(pull(3, repo="org/samples_app"), pull(4, repo="org/sdk.sample"),
                 pull(5, "MERGED", "samples/core"), pull(6, repo="org/sampler")),
        ]
        groups = profile.public_pulls(pages)
        self.assertEqual(set(groups), {"samples/core", "org/sampler"})
        rows = profile.chart_rows(groups)
        self.assertEqual([row[2:] for row in rows], [(1, 0), (0, 1)])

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

    def test_equal_counts_use_latest_merge_across_pages(self):
        pages = [
            page(pull(3, repo="sgl-project/rbg", created_at="2026-04-01T00:00:00Z"),
                 pull(2, "MERGED", "sgl-project/rbg", merged_at="2026-03-01T00:00:00Z"),
                 pull(2, "MERGED", "org/new", merged_at="2026-02-01T00:00:00Z"), more=True),
            page(pull(1, "MERGED", "org/new", merged_at="2026-03-01T00:00:01Z"),
                 pull(1, "MERGED", "sgl-project/rbg")),
        ]
        rows = profile.chart_rows(profile.public_pulls(pages))
        self.assertEqual([row[0] for row in rows], ["new", "RBG"])

    def test_open_only_repositories_use_latest_creation_time(self):
        prs = [pull(1, repo="sgl-project/rbg"), pull(1, repo="org/new"),
               pull(2, repo="org/new", created_at="2026-03-01T00:00:00Z"),
               pull(1, "MERGED", "org/older")]
        rows = profile.chart_rows(profile.public_pulls([page(*prs)]))
        self.assertEqual([row[0] for row in rows], ["older", "new", "RBG"])

    def test_equal_timestamps_preserve_labels_and_tie_order(self):
        prs = [pull(1, repo=name) for name in ("org/new", "vllm-project/vllm", "sgl-project/sglang")]
        prs.append(pull(2, repo="org/new"))
        rows = profile.chart_rows(profile.public_pulls([page(*prs)]))
        self.assertEqual([row[0] for row in rows], ["SGLang", "vLLM", "new"])

    def test_merged_count_determines_order_before_grouping(self):
        prs = [pull(n, repo="org/open-only") for n in range(1, 11)]
        prs.extend(pull(1, "MERGED", repo=f"org/project-{i}") for i in range(7))
        prs.append(pull(1, "MERGED", "org/project-7", merged_at="2026-02-01T00:00:00Z"))
        prs.append(pull(1, "MERGED", "org/project-8"))
        prs.append(pull(2, "MERGED", repo="org/project-8"))
        rows = profile.chart_rows(profile.public_pulls([page(*prs)]))
        self.assertEqual([row[0] for row in rows[:2]], ["project-8", "project-7"])
        self.assertEqual([row[2] for row in rows[:-1]], [2] + [1] * 7)
        self.assertEqual(rows[-1], ("2 more", "", 1, 10))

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
