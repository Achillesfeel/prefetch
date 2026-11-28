---
tags: [prefetch]
max_turns: 20
timeout_seconds: 600
allowed_tools: [Read, Glob, Grep, Skill, Write, Edit, Bash]
---

In the checkout at ./repo, give me the commit subject for each of these IDs, in this order: C1, C2, C1 (repeat), a made-up ID 1234567890123456789012345678901234567890, and B1 which I think is a commit too. IDs are in ids.txt. Local only, no GitHub.
