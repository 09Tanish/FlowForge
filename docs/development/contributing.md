# Contributing

```mermaid
flowchart LR
  branch["Phase branch"] --> checks["Local checks"]
  checks --> pr["Pull request"]
  pr --> ci["GitHub Actions"]
  ci -->|"fails"| branch
  ci -->|"passes"| review["Owner reviews and merges"]
  review --> main["main"]
  main -.-> images["Publish images"]
  images -.-> deploy["Deploy"]
  classDef planned stroke-dasharray: 5 5
  class images,deploy planned
```

Dashed steps are planned for Phase 5. Nothing is deployed today.

1. Branch from `main`. Phase work uses `phase-N-<topic>`.
2. Keep to the current phase in the [roadmap](../ROADMAP.md).
3. Add tests, and update documents in the same pull request. `CLAUDE.md` lists which.
4. Run the checks in [testing](testing.md).
5. Open a pull request to `main` that says what changed, how it was checked and what is missing.

Never commit `.env` or any real credential. If one is committed, replace it at once: deleting it from
the latest version doesn't remove it from the history.
