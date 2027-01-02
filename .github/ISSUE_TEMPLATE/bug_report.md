---
name: Bug Report
about: Report a bug to help us improve
title: "[Bug]: "
labels: bug
assignees: ''
---

## Describe the bug

A clear and concise description of what the bug is.

## To Reproduce

Steps to reproduce the behavior:

1. Go to '...'
2. Click on '...'
3. Scroll down to '...'
4. See error

## Expected behavior

A clear and concise description of what you expected to happen.

## Screenshots

If applicable, add screenshots to help explain your problem.

## Environment

- Home Assistant version: [e.g. 2024.1.0]
- MiGo Integration version: [e.g. 0.23.0]
- Installation method: [HACS / Manual]
- Browser (if UI issue): [e.g. Chrome, Safari]

## Logs

Before you paste a log, search it for your account email and remove it. Home Assistant writes it when the integration cannot start. Never share logs from the `api.raw` logger.

<details>
<summary>Home Assistant logs</summary>

```
Paste relevant logs here. Enable debug logging first:
logger:
  logs:
    custom_components.migo_netatmo: debug
```

</details>

## Additional context

Add any other context about the problem here.
