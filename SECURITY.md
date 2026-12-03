# Security Policy

## Supported Versions

Only the latest main branch is supported with security updates.

## Reporting a Vulnerability

Please do not open a public issue for security problems.

Use GitHub's private vulnerability reporting:

1. Open the repository's Security tab.
2. Choose Report a vulnerability.
3. Include affected version, reproduction steps, and impact.

If private reporting is unavailable, contact the maintainer through the GitHub profile linked in the repository and ask for a private channel.

## Scope

Examples of in-scope reports:

- leakage of API keys, database DSNs, or server credentials;
- authentication or authorization bypass in the Gateway;
- prompt injection that causes unauthorized data access;
- SQL injection or remote code execution;
- path traversal in ingestion or file handling.

## Out of Scope

- quality of generated answers without a security impact;
- benchmark or evaluation disputes;
- denial of service caused by intentionally oversized local input;
- issues in third-party model providers.

## Disclosure

We aim to acknowledge reports within 7 days and to publish a fix or mitigation before public disclosure. Please give us reasonable time to respond.
