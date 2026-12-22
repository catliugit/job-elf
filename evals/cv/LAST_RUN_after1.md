# 100 mock CVs: 93 pass every check (40s)

| Check | Pass | Fail |
|---|---|---|
| no_crash | 100 | 0 |
| latency | 100 | 0 |
| saved | 99 | 1 |
| role | 99 | 1 |
| city | 97 | 3 |
| level | 98 | 2 |
| finish | 98 | 2 |
| on_role | 100 | 0 |
| keeps_role | 98 | 2 |
| job_buttons | 100 | 0 |

## Failures

- **cv-a09** Paramedic · Halifax · senior: city (got 'Halifax, NS')
- **cv-b02** Junior Frontend Developer · Swansea · junior: level (got 'mid')
- **cv-b18** Head of Copy · Hebden Bridge · senior: finish (got ''); keeps_role (got '')
- **cv-b21** SEO Specialist · Halifax · mid: city (got 'Halifax, Nova Scotia')
- **cv-b23** Senior Research Scientist · Eindhoven · senior: finish (got ''); keeps_role (got '')
- **cv-c09** Plumber · Toowoomba · mid: level (got 'senior')
- **cv-d08** Retail Assistant · Sunderland · junior: saved (got ''); role (got None); city (got None)
