# Floor plan

A live architecture drawing of the app, so progress on the code can be followed at a glance.
Live page: https://claude.ai/artifact/PidKu1DhRQANC8CRrqvWUa

```
python tools/floorplan/floorplan.py            # from git only
python tools/floorplan/floorplan.py --github   # + open pull requests (needs gh)
python tools/floorplan/floorplan.py --tests    # + runs the test command and shows the result
```

Output in `build/floorplan/` (git-ignored):
- `stm-lab-floorplan.html`: offline file (open in any browser).
- `stm-lab-floorplan.embed.html`: page body to publish to the Claude artifact (same URL every time).
- `stm-lab-floorplan.json`: the data behind the drawing.

## What is on the drawing
| Item | Source |
|---|---|
| Rooms (modules), zones, room notes | `plan.json` (hand-written) |
| Files, lines, last change, commits in 30 days | git |
| Owner agent, agent group, crew | `plan.json` owner + `AGENTS.md` table + `.claude/agents/*.md` |
| Links between rooms | Python imports, file names used in code, plus `links` in `plan.json` |
| Hatched rooms (open work) | open pull requests and the files they touch (`--github`) |
| Revision clouds | rooms changed by the latest merged pull request |
| Revisions | merged pull requests on the branch (`git log --merges`) |
| Feature schedule | `features` in `plan.json` |
| Hand-calc document status | the Status table in `docs/verification/README.md` |
| Drawing notes | files in no room, missing owners, ownership not in AGENTS.md |

## Keeping it current
- A PR that adds a file in a new place or a new module adds it to a room in `plan.json`
  (`tests/test_floorplan.py` fails otherwise). A PR that finishes a feature sets its status to `done` with the PR number.
- When a PR opens and after it merges, regenerate with `--github` and republish the embed file to the same artifact URL.

## Floor plan for another application
`floorplan.py` and `template.html` hold nothing app-specific. For a new app:
1. Copy this folder into the app's repo (`tools/floorplan/`).
2. Rewrite `plan.json`: `app` (name, repo, version file and regex), `zones`, `rooms` (`paths` are files, folders
   ending in `/`, or globs), `links`, `features`, optional `status_tables`, `test_command`, and `agents_md` /
   `agents_dir` if the app has an agent team.
3. Run the script, publish the embed file as a new artifact, and record its URL in `plan.json` (`plan_url`),
   the app's AGENTS.md or README, and project memory. Republish to that URL after every change.
