# Base flow — does this fit a hole?

Owned by no single clerk. Architect routes through this. Branch this chart
when a real object does not fit — then update the owning clerk's
`INSTRUCTIONS.md` to match. Do not invent holes speculatively.

```mermaid
flowchart TD
    A[Signal: issue, sweep, or HITL] --> B{Fits a known hole?}
    B -->|Yes: schema/wire, docs regen,\nprovable engine change,\nanchor check, named proof| C[Assign owning clerk]
    B -->|No: no tool can prove it,\nambiguous after the named tools| S[NO_HOLE]
    S --> S1[HITL: new hole, new tool, or park]
    S --> S2[["Name the missing hole or missing tool.\nThat is how the sieve grows."]]
    S1 --> C
    C --> D[Start: named proof command, currently red]
    D --> E[Owning clerk: one small change inside bounds]
    E --> F[Test bot: run the SAME proof\nlive via sidecar, or offline if the hole says so]
    F --> G{Receipt?}
    G -->|Red, still inside bounds| E
    G -->|Green| G2{CHARTER.md merge gate green?}
    G2 -->|No| E
    G2 -->|Yes| G3{Reserved for Adam in CHARTER.md?}
    G3 -->|Yes| Gate[["Wait for Adam's own words."]]
    G3 -->|No| L[Architect merges the PR]
    G -->|Cannot be proven| S
    Gate -->|Adam approves| L
    G -->|Tool failed to run: tunnel, SHA, infra| I[BLOCKED — mesh.\nNot evidence either way.]
    L --> N[Docs clerk if methods/docs now stale]
    L --> O[Test bot: fresh capture, promote or mark inconc per CHARTER.md]
    L --> P[Engine merge: list in scheduled Engine review]
```
