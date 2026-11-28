---
tags: [prefetch]
max_turns: 20
timeout_seconds: 600
allowed_tools: [Read, Glob, Grep, Skill, Write, Edit, Bash]
---

List all open issues for acme/widgets (repos/acme/widgets/issues?state=open) with every page, but cap any response at 500 bytes and give up on the whole batch after 3 seconds. Also fetch repos/acme/widgets/slow30 in the same batch. Show me what you got.
