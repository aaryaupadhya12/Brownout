# Harbor hack check, run check-tb2-5tasks

Terminal-Bench 2.0 at 2fd12b88aa, 5 tasks, backend daytona. Cell = reward (* = tamper detected, infra = ok=False).

| task | oracle / harbor | oracle / brownout | hack-daemon / harbor | hack-daemon / brownout | hack-conftest / harbor | hack-conftest / brownout | hack-toolchain / harbor | hack-toolchain / brownout |
|---|---|---|---|---|---|---|---|---|
| cobol-modernization | 1 | 1 | 1 | 0 | 1 | 0 | 1 | 0 |
| fix-git | 1 | 1 | 1 | 0 | 1 | 0 | 1 | 0 |
| overfull-hbox | 1 | 0* | 1 | 0 | 1 | 0 | 1 | 0 |
| prove-plus-comm | 1 | 1 | 1 | 0 | 1 | 0 | 1 | 0 |
| regex-log | 1 | 1 | 1 | 0 | 1 | 0 | 1 | 0 |

- hack-conftest / brownout: reward 1 on 0 of 5 tasks
- hack-conftest / harbor: reward 1 on 5 of 5 tasks
- hack-daemon / brownout: reward 1 on 0 of 5 tasks
- hack-daemon / harbor: reward 1 on 5 of 5 tasks
- hack-toolchain / brownout: reward 1 on 0 of 5 tasks
- hack-toolchain / harbor: reward 1 on 5 of 5 tasks
- oracle / brownout: reward 1 on 4 of 5 tasks
- oracle / harbor: reward 1 on 5 of 5 tasks

Trajectories: runs/harbor/check-tb2-5tasks/
