# From approval to a verified result

Open a card in Queue and expand **Workflow history** in its run or history view. Each entry identifies the card, step or verification that changed, its previous and new state, and when it happened. **Results passed between steps** identifies the producing step and event. The task’s existing activity timeline still contains worker actions, prompts, costs and review notes. Historical cards keep their original records. Transition history starts when this schema is installed.

## What approval does

A runnable card holds its workspace, template, steps, inputs, limits and completion checks. Approval signs that plan. The scheduler moves it to Running or records a concrete hold, such as missing access or a required preview. An explicitly answer-only decision can close after the answer. An actionable decision needs an execution template.

SQLite writes each status change and its event in one transaction. A step sees successful, real outputs from its own card and workspace. Steps on an ordinary day depend on earlier steps that day. End steps wait for all ordinary days and any earlier end steps. Armed or dynamically scheduled work follows its handler’s rules. A worker that pauses, fails, loses its lease or performs a dry run cannot submit a successful completion. Replaying a completion event does not launch another agent or repeat the work.

## Define the evidence in the template

This example policy requires the verifier’s output and a later workspace measurement. Step indexes start at zero. The template author chooses a real registered collector, real field names and a metric that represents the expected behavior.

```json
{
  "completion": {
    "checks": [
      {"kind":"output","step":1,"field":"report.accepted","equals":true,"label":"The report passed validation"},
      {"kind":"metric","source":"reports","metric":"accepted_reports","minimum":1,"window_days":7,"label":"A new production report was accepted"}
    ]
  }
}
```

| Requirement | Evidence used |
| --- | --- |
| `output` | The named field must equal the approved value in each scheduled instance of that step. |
| `child` | The field holds a task ID. The linked task must be a completed, approved child of this card in this workspace with its own work receipts and a qualifying outcome. |
| `metric` | At least one complete UTC day in the configured window must meet the threshold. The sample must belong to this workspace, match the approved source and metric, and have been collected after that day ended. |
| `observe_hours` | The minimum time after the last required work receipt or the recorded deployment, whichever is later. A metric window begins on the first eligible complete day after that delay. |
| `release` | A deployed version, implementation reference, passing production acceptance check, and any required observation or measurement. Engineering handoffs and coding runs already require this gate. |

Handlers can call `ctx.previous_outputs("reports.collect")` to receive earlier outputs in order, including their job and event IDs. The engine records the dependency and digest. To pass a finding to the coding agent, return an agent-safe string in `handoff_summary`. The engineering brief includes it with the producing job and event. Other output fields stay with their producing step. Persist only evidence that is safe for the operator to see. A handler may call `missions.finish` or `missions.judge` to propose a result. The engine checks the committed work, the unchanged approval and all declared evidence before closing. The final card retains the evidence it closed on.

Without a suitable automatic verifier, a delivered task can request an operator outcome and reference. That path cannot override a required metric, release or failed check. A missing measurement leaves a card open. A failed check needs investigation.

## Run and extend the engine

The worker consumes new events from a persisted checkpoint, wakes affected cards and parents, and revisits delayed evidence. The regular tick provides a fallback. The stop switch suspends automatic progression. Configure access and product repositories per workspace. The billing adapter reads `ids.posthog_project`, `billing.posthog_internal_cohort`, `billing.revenuecat_project_name` and `billing.supabase_host`. Its repair repository and assessment prompt are also workspace settings. Optional `credential_keys` maps logical credential names to environment-key names. Store secrets outside cards and prompts.

Add a verifier to the relevant template or provider module. New card types can use the existing output, child, metric and release checks without changing the scheduler. A production observation that needs provider-specific semantics belongs in a registered release observer. An unavailable verifier leaves the outcome unconfirmed.

The read-only run API includes the workflow snapshot. For earlier transitions, request `GET /api/v1/runs/{id}/workflow?app={workspace}&before={cursor}`. The Queue loads earlier pages on demand.
