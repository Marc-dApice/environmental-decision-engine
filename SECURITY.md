# Security policy

EDE is local-first and must not require an external cloud or AI service. Security issues should
be reported privately to the repository owner once a private reporting channel is configured;
do not publish credentials, private payloads, household identifiers, or exploit details.

Current pre-alpha boundaries:

- configuration and imported data are untrusted and validated before use;
- rules cannot execute Python, shell commands, or unrestricted templates;
- the portable engine performs no network I/O;
- diagnostic design requires redaction at serialization time;
- the initial release contains no production physical-command dispatcher;
- dependency and GitHub Action additions require review and least privilege.

See [threat model](docs/THREAT_MODEL.md) for scope and current limitations.

