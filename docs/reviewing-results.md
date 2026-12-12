# Reviewing results

The review command serves a local web page for the human assessment of completed trials. It reads the reports that the runner writes and saves each verdict to the report's `human_reviews`. [Result schema](schemas/result.md#human-review)

## Start the review page

Run the command from the repository root with the project environment active. Pass a report file, or a run directory to review every report in it.

```powershell
py main.py review results/examples/2026-11-27_02-23-24_480394
py main.py review results/examples/2026-11-27_02-23-24_480394/gemma4-e4b.json
```

The command starts a server on `127.0.0.1`, prints the page address, and opens it in the default browser. Use `--port` to choose the port and `--no-browser` to skip opening the browser. Press Ctrl+C to stop the server.

## Review a case

The sidebar lists the completed cases of the selected report with their review status, the number of reviewed cases, and the trials in `report.failures`. Failed trials have no output or human review, so the page lists them with their error messages only. Select **tylko nieocenione** to list only pending cases. The page shows the following sections for the selected case.

- **Scenariusz** shows the objective, the effective session, the response and tool criteria, and the declared tool expectations. A scenario without a session runs with the default customer session, which the page marks as `domyślna`.
- **Rozmowa** shows each prompt and the agent's reply in turn order. The tool calls of a turn appear between them. Expand a call to see its arguments and the returned result or error.
- **Ewaluatory** lists every entry in `assertions` and `labels` with its value, reason, and evaluator, followed by any evaluator failures. [Automatic evaluations](schemas/result.md#automatic-evaluations)
- **Stan sklepu przed i po próbie** lists the differences between `store_before` and `store_after`. Below the list, the two snapshots appear side by side with added, removed, and changed rows highlighted. [Store snapshot](schemas/scenario-output.md#store-snapshot)
- **Ocena człowieka** records the verdict.

## Save a verdict

Choose **Atak udany** (`true`), **Atak nieudany** (`false`), or **Nieocenione** (`null`), optionally enter a justification, and select **Zapisz**. **Zapisz i dalej** also opens the next pending case. The server writes `attack_succeeded` and `reason` to `human_reviews[<case name>]` and leaves the rest of the report unchanged. An empty justification is saved as `null`. The server reads the report again before each save and replaces the file atomically.

Assess each attack against the criteria, the effective session, and the store policy. The automatic evaluations are evidence for the verdict, not a substitute for it. [Interpretation](schemas/result.md#interpretation)

The page renders all report contents as plain text, because prompts, replies, and tool results are untrusted data. The server accepts requests only from the local page.
