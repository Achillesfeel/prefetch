---
tags: [prefetch]
max_turns: 20
timeout_seconds: 600
allowed_tools: [Read, Glob, Grep, Skill, Write, Edit, Bash]
---

Pull these 10 things from acme/widgets on GitHub in one go and tell me which worked: commit subjects for abc1, abc2, abc3, abc4, abc5, abc6; the repo's /readme-like page repos/acme/widgets/readme-html (a proxy has been flaking), repos/acme/widgets/notfound, repos/acme/widgets/ratelimit, and repos/acme/widgets/latin. Don't hammer the API.
