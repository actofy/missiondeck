# Production verification

A checked draft PR is ready for review. Once the reviewer confirms the merge and the signed implementation steps finish, the card waits for a production release and an acceptance result for the feature. Command Center never merges, deploys, or starts another coding agent during these checks.

The Queue accepts a deployed version or build ID, the implementation PR or full commit, and the repository checks. The agent supplies its own PR, commit and check command when available. A production acceptance record names the feature scenario exercised, the result on that version, and a direct HTTPS link to the specific test run or report. It records who supplied the evidence. The app does not fetch or independently authenticate external links.

The worker checks for evidence once per minute while running. The scheduled tick also checks while the worker is offline. The global stop switch suspends these checks. A failed or missing acceptance result leaves the card open. A later failure supersedes a prior pass while the observation is open.

* For an engineering task with no signed business metric, completion requires a passing production check and 24 hours since deployment.
* For a task with a signed business metric, completion requires a passing feature check and the configured measurement. It uses 14 complete UTC calendar days starting the day after deployment. The signed decision date can extend either observation window. Missing metric data keeps the task open. A small sample can yield an inconclusive business verdict even when the feature passed.
* Previously closed cards keep their original result. Without a saved production acceptance record they are displayed as historical. Existing approved plans and their signatures are unchanged.

## Connecting an existing CI system

A trusted local deployment integration can deliver the release and production check together. After its check, have it atomically replace `release-checks/<mission-id>.json` under the directory containing the Command Center database. The default is `data/release-checks/`. Keep this directory private and outside the product worktree. Only the local account or trusted CI deployment process should be able to write it.

Use actual job, release and CI values in place of the example below. The commit must be the exact source commit checked by the coding worker, including when a merge or squash produces a separate deployment commit. The deployment system must attest that the deployed build includes that source. The feature criterion is the approved card's `result`, shown in the task's verification details. Copy the approved plan signature from the task. Each new result must carry its own UTC timestamp.

```json
{
  "app": "demo",
  "mission_id": "m_0123456789",
  "plan_signature": "<approved card signature>",
  "criterion": "<exact requested result from the approved card>",
  "environment": "production",
  "version": "1.8.0+473",
  "pr_url": "https://github.com/example/app/pull/42",
  "commit": "<full checked Git commit SHA>",
  "shipped_at": "2026-12-07T12:00:00Z",
  "checked_at": "2026-12-07T12:04:00Z",
  "passed": true,
  "summary": "On the deployed build, the completed checkout emitted one matching purchase event.",
  "reference": "https://ci.example.com/runs/9942/artifacts/purchase-test"
}
```

The importer requires a completed, reviewed agent job with saved passing checks, commit and PR. It will never clear a pending PR review. Invalid and mismatched receipts are reported on the task and cannot close it. Historical jobs without a recorded commit and manual coding handoffs can use owner-attested release and acceptance records instead. Keep secrets and raw customer identifiers out of both the summary and the linked report.

This integration consumes evidence. It does not provision a CI runner, infer a deployment from a push, or execute remote smoke tests. Until a deployment pipeline writes these receipts, use the scoped production check form in the Queue.
