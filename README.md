# gh cost

Find which GitHub Actions workflows use the most minutes, how much time cancelled jobs consumed, and how many jobs actually ran together. Get a local cost estimate for standard Linux jobs using your GitHub CLI login. No Skipbox account required.

## Try it

Install [GitHub CLI](https://cli.github.com/) and Python 3.9+ on macOS or Linux. The extension uses the Python standard library.

```sh
gh extension install skipbox-dev/gh-cost
gh cost --demo
```

The offline demo models a private repository with 720 runs in 30 days. Each starts four 12-minute jobs together. Here's how the example changes with the number of included Linux minutes available to this repository.

| Included minutes | Rounded minutes | GitHub estimate | Skipbox at the observed peak |
| ---: | ---: | ---: | ---: |
| 0 | 34,560 | $207.36 | $149/month |
| 3,000 | 34,560 | $189.36 | $149/month |
| 34,560 | 34,560 | $0 | $149/month |

Run `gh cost --demo --included-minutes 3000` to reproduce the second row. These are synthetic data. The estimate assumes equal runtimes, a peak of four jobs, and jobs that fit 4 vCPU and 16 GB each.

[Try the demo in the matrix calculator](https://skipbox.dev/guides/skipbox-pricing-matrix-jobs?ref=gh-cost-matrix&cpu=4&jobs=4&duration=12&target=12#calculator). Change **Target minutes** from 12 to 24 to compare monthly prices for running four jobs at once or two at a time. Allow extra time for startup and queues.

## What if the peak only lasts a few seconds?

For a complete 30-day private or internal sample eligible for comparison, the CLI also checks the smallest number of slots that covers at least 95% of active time. When that number is below the peak, the report shows both prices and the number of seconds above the smaller capacity.

For example, two standard Linux jobs overlap for 10 seconds out of 200 active seconds. Two slots cost $78 per month. One costs $39 and covers 190 of those seconds. A job may have to wait. The 10 seconds measure the original overlap. Actual wait times depend on job order and duration. Try one workflow and measure the time to your last required check.

This calculation counts each second with at least one eligible job once, omits idle gaps, and treats simultaneous starts and finishes as a handoff. JSON includes the breakdown in `skipbox.active_p95`. Only the synthetic demo pre-fills the calculator. Links from real reports send no job counts, durations, or repository names.

## Read your own workflows

Sign in with `gh auth login` if needed. Run `gh cost` in a local checkout, or give it the repository name.

```sh
gh cost
gh cost --repo cli/cli --days 7 --max-runs 10
gh cost --included-minutes 3000 --json
gh cost --markdown > report.md
```

For a recurring report, [add the GitHub Action](ACTION.md). To ask your coding agent about the results, see the [cost audit skill](https://github.com/skipbox-dev/skills/tree/main/skills/github-actions-cost-audit).

The CLI asks GitHub for repository visibility and Actions run and job metadata. It needs read access to Actions and repository metadata. It never fetches job logs or source files, writes to your repository, or uploads a report to Skipbox. Its optional links have a fixed source tag. Inspect the report before sharing it, as it includes your repository and workflow names.

### Sample size

- `--days` covers completed runs created in the last 1–90 days. The default is 30. The report includes earlier attempts of those runs.
- `--max-runs` limits the number of recent runs to inspect. The default is 100. A filtered GitHub search returns at most 1,000 runs.
- `--max-jobs-pages` limits job requests across all runs to 150 by default, up to 2,000. Each run needs at least one request, plus one for each additional 100 jobs. Allow for repository and run list requests in your [API budget](https://docs.github.com/en/rest/using-the-rest-api/rate-limits-for-the-rest-api).
- If the sample is partial, narrow the window or raise both limits. The tool never projects a partial sample into a monthly invoice. A busy repository can exceed even the maximum sample. For total spend, use [GitHub's usage report](https://skipbox.dev/tools/github-actions-cost?ref=gh-cost) for the billing period.

### How to interpret the numbers

1. The report groups jobs by workflow name. It rounds each timed job up to a whole minute, including cancelled jobs. It skips jobs without a positive duration. Peak concurrency counts overlapping job intervals, excluding time spent in the queue. A job ending as the next starts uses one slot.
2. Pricing covers the GitHub Actions runner group with a single standard label of `ubuntu-latest`, `ubuntu-22.04`, `ubuntu-24.04`, or `ubuntu-26.04`. Other jobs contribute to total time and peak concurrency only. Check the excluded count.
3. For private and internal repositories, the estimate uses [GitHub's listed Linux x64 rate](https://docs.github.com/en/billing/reference/actions-runner-pricing) of $0.006 per minute. Standard jobs on public repositories cost $0. Use `--included-minutes` for the allowance available to this sample after other repositories' usage. It defaults to zero. Storage, network, negotiated discounts, and other charges are outside this estimate.
4. For a complete 30-day private or internal sample, the report compares just those standard jobs with [Skipbox monthly pricing](https://skipbox.dev/pricing?ref=gh-cost). It fits the observed Linux peak with four 4-vCPU slots per L ($149) and one per S ($39). For this job size, two S plans cost $78 and one M costs $79. Jobs over six hours suppress the comparison. Prices checked December 14, 2026.
5. Check the busiest workflow first. Look for pushes that supersede older test runs, then compare the same commit on each runner before switching. Peak concurrency can miss waiting demand. Toolchains, RAM, CPU, caches, other repositories, and startup time can all change the outcome.

JSON includes all workflow rows. A positive `skipbox.difference_usd` means the estimated GitHub compute price is higher. A negative value favors GitHub. An unavailable comparison is `null`. Treat workflow names in JSON as untrusted input.

## Development

```sh
python3 -m unittest test_cost
./gh-cost --demo --json
```

Built by [Skipbox](https://skipbox.dev/?ref=gh-cost). See [LICENSE](LICENSE).
