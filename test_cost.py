import io
import json
import unittest
from contextlib import redirect_stdout
from types import SimpleNamespace
from unittest.mock import patch

import cost


def job(start=0, end=65, **overrides):
    def timestamp(n):
        return cost.datetime.fromtimestamp(n, cost.timezone.utc).isoformat()

    record = dict(
        started_at=timestamp(start),
        completed_at=timestamp(end),
        conclusion="success",
        runner_group_name="GitHub Actions",
        labels=["ubuntu-latest"],
        id=start,
    )
    record.update(overrides)
    return record


def calculate(*jobs, visibility="private", partial=False, days=30, allowance=0):
    return cost.summary(
        ("org/repo", visibility, 1, 1, partial, [("CI", j) for j in jobs]),
        days,
        allowance,
    )


def config():
    return SimpleNamespace(repo="org/repo", days=7, max_runs=3, max_jobs_pages=3)


class CostTest(unittest.TestCase):
    def test_plan_resources(self):
        with redirect_stdout(io.StringIO()) as output:
            self.assertEqual(cost.main(["--demo", "--markdown"]), 0)
        self.assertIn("4-vCPU / 16-GB", output.getvalue())

    def test_demo_is_offline(self):
        with (
            patch.object(cost, "gh", side_effect=AssertionError),
            redirect_stdout(io.StringIO()) as output,
        ):
            self.assertEqual(
                cost.main(["--demo", "--json", "--included-minutes", "3000"]), 0
            )
        data = json.loads(output.getvalue())
        self.assertEqual(data["minutes"], 34560)
        self.assertEqual(data["github_usd"], 189.36)
        self.assertEqual(data["skipbox"]["monthly_usd"], 149)
        self.assertEqual(data["skipbox"]["difference_usd"], 40.36)

    def test_cancellations_rounding_skips_and_ties(self):
        report = calculate(
            job(0, 61),
            job(61, 90, conclusion="cancelled"),
            job(30, 61),
            job(conclusion="skipped"),
            job(started_at=None),
        )
        self.assertEqual(report["minutes"], 4)
        self.assertEqual(report["ignored_jobs"], 2)
        self.assertEqual(report["cancelled_minutes"], 1)
        self.assertEqual(report["peak_jobs"], 2)
        self.assertEqual(report["github_usd"], 0.024)
        self.assertLess(report["skipbox"]["difference_usd"], 0)
        self.assertEqual(report["skipbox"]["monthly_usd"], 78)

    def test_unsupported_jobs_do_not_enter_pricing(self):
        report = calculate(
            job(labels=["self-hosted"]),
            job(labels=["windows-latest"]),
            job(labels=["ubuntu-latest", "foo"]),
            job(runner_group_name=None),
        )
        self.assertEqual(report["excluded_jobs"], 4)
        self.assertIsNone(report["github_usd"])
        self.assertIsNone(report["skipbox"])
        mixed = calculate(job(), job(labels=["unknown"]))
        self.assertEqual(mixed["priced_peak_jobs"], 1)
        self.assertEqual(mixed["peak_jobs"], 2)
        self.assertEqual(mixed["github_usd"], 0.012)

    def test_no_unsupported_monthly_projections(self):
        for r in [
            calculate(job(), partial=True),
            calculate(job(), days=7),
            calculate(job(), visibility="public"),
            calculate(job(end=21601)),
            calculate(job(), visibility="unknown"),
            calculate(),
        ]:
            self.assertIsNone(r["skipbox"])
            self.assertNotIn("costs less", cost.render(r))
        self.assertEqual(calculate(job(), visibility="public")["github_usd"], 0)

    def test_workflow_text_is_inert(self):
        name = "\x1b\n::notice:: [x](evil) | @dev <img> \u202e"
        r = cost.summary(("org/repo", "public", 1, 1, False, [(name, job())]), 30, 0)
        md = cost.render(r, markdown=True)
        for fragment in ("\x1b", "::notice::", "](evil)", "@dev", "<img>", "\u202e"):
            self.assertNotIn(fragment, md)

    def test_pagination_and_api_budget(self):
        args = config()
        responses = [
            {"visibility": "private"},
            {"total_count": 4, "workflow_runs": [dict(id=i) for i in range(4)]},
            {"total_count": 101, "jobs": [job(i, i + 1) for i in range(100)]},
            {"total_count": 101, "jobs": [job(101, 102)]},
            {"total_count": 1, "jobs": [job(102, 103)]},
        ]
        with patch.object(cost, "api", side_effect=responses) as api:
            r = cost.summary(cost.collect(args), 30, 0)
        self.assertEqual(api.call_count, 5)
        self.assertEqual(api.call_args_list[3].kwargs["page"], 2)
        self.assertEqual(api.call_args_list[3].kwargs["filter"], "all")
        self.assertEqual(r["runs_scanned"], 2)
        self.assertTrue(r["partial"])
        self.assertEqual(r["jobs"], 102)

    def test_repo_validation(self):
        args = config()
        args.repo = "org/repo?per_page=5"
        with patch.object(cost, "api", side_effect=AssertionError):
            with self.assertRaises(cost.ReadError):
                cost.collect(args)


if __name__ == "__main__":
    unittest.main()
