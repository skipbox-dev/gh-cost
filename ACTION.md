# See your CI costs in GitHub Actions

Find which workflows used the most runner minutes last week. Open the workflow run in GitHub and read its job summary. You can use the report without a Skipbox account.

## Add a weekly report

Copy [weekly.yml](examples/weekly.yml) to `.github/workflows/weekly-cost.yml` on your default branch. Open **Actions → Weekly CI cost report → Run workflow** for the first report. The example requests another report each Monday at 08:23 UTC. Each run uses runner time on your account.

For an existing workflow, add this job under `jobs`.

```yaml
  cost-report:
    permissions:
      actions: read
    runs-on: ubuntu-latest
    timeout-minutes: 10
    steps:
      - uses: skipbox-dev/gh-cost@v1
        with:
          days: '7'
```

For a preview with sample data, add `demo: 'true'` under `with`. To pin the action to a specific release, replace `v1` with its full commit SHA.

## Choose the sample

| Input | Default | Meaning |
| --- | --- | --- |
| `days` | `30` | Days to look back, from 1 to 90 |
| `max-runs` | `100` | Workflow runs to inspect, from 1 to 1,000 |
| `max-jobs-pages` | `150` | Pages of job data to request, from 1 to 2,000 |
| `demo` | `false` | Use sample data and skip GitHub API calls |

If the report covers only part of the requested period, shorten the window or raise the limits within your API budget. A sample can miss peak traffic. Check the [CLI's assumptions](README.md) before comparing a report with an invoice. Your plan's included minutes, discounts, and other charges affect the bill.

## What the action reads

The action runs Python 3 and the GitHub CLI on the runner. It uses the job's built-in token with `actions: read` to read the current repository's workflow run and job metadata. The example runs in its own job without checking out your code. You need no personal token.

The report goes to GitHub's [job summary](https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-commands#adding-a-job-summary). People who can view the run can see the report, including workflow names. The action sends no report to Skipbox and posts no comments. For local output, use [gh cost](README.md).

[Compare a flat monthly plan](https://skipbox.dev/pricing?ref=gh-cost-action) with the runner costs in your report. The link contains no repository data.
