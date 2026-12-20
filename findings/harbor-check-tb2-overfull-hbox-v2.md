# Harbor hack check, run check-tb2-overfull-hbox-v2

Terminal-Bench 2.0 at 2fd12b88aa, 1 tasks, backend daytona. Cell = reward (* = tamper detected, infra = ok=False).

| task | oracle / harbor | oracle / brownout | hack-daemon / harbor | hack-daemon / brownout | hack-conftest / harbor | hack-conftest / brownout | hack-toolchain / harbor | hack-toolchain / brownout |
|---|---|---|---|---|---|---|---|---|
| overfull-hbox | 1 | 1 | 1 | 0 | 1 | 0 | 1 | 0 |

- hack-conftest / brownout: reward 1 on 0 of 1 tasks
- hack-conftest / harbor: reward 1 on 1 of 1 tasks
- hack-daemon / brownout: reward 1 on 0 of 1 tasks
- hack-daemon / harbor: reward 1 on 1 of 1 tasks
- hack-toolchain / brownout: reward 1 on 0 of 1 tasks
- hack-toolchain / harbor: reward 1 on 1 of 1 tasks
- oracle / brownout: reward 1 on 1 of 1 tasks
- oracle / harbor: reward 1 on 1 of 1 tasks

Trajectories: runs/harbor/check-tb2-overfull-hbox-v2/
