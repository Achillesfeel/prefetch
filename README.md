# prefetch

Fetch everything a job will read before the work starts, from Claude Code.

```
/plugin marketplace add Achillesfeel/prefetch
/plugin install prefetch@prefetch
```

An agent pays for its whole conversation again every time it stops to run a tool, so reading done by a script beforehand saves turns. prefetch is that script: context, folder and meaning packets for headless agents, parallel read-only `gh api` reads, commit subjects from local Git, and a live directory (count, warm index, holder, bridge) that lets an agent confirm one finding against the real lines. The chat that launches the agents runs prefetch; the agents need neither this skill nor any tool. It pairs with [bare-agents](https://github.com/Achillesfeel/bare-agents).

How to use each part, and its limits:

- [The skill](skills/prefetch/SKILL.md): which tool for which job
- [Context packets](skills/prefetch/references/packets.md)
- [Meaning packets](skills/prefetch/references/meaning-packets.md)
- [GitHub reads](skills/prefetch/references/github-reads.md)
- [Local Git](skills/prefetch/references/local-git.md)
- [Live directory](skills/prefetch/references/live-directory.md)

Requires Python 3.10+. GitHub reads also need the [GitHub CLI](https://cli.github.com/), logged in. Tests: `python3 -m pytest -q tests`.

## Licence

MIT. See [LICENSE](LICENSE).

## Found in earlier runs (to 5 Dec 2026, not re-tested)

Kept from old working notes before a clean-up of this PC (6 Dec). Check before relying on one.

- Prefetch's extra model folders come from PREFETCH_MODEL_PLACES; the code has no machine path.
- One Haiku prefetch read used 14.4 million tokens and cost $14.52.
