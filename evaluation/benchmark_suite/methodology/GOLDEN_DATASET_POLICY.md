# Golden Dataset Policy

- Never edit Golden labels in response to benchmark output.
- Keep train/dev/test identities and frozen hashes unchanged.
- Tune models, prompts, thresholds and matchers only on an explicitly separate DEV set.
- A candidate becomes Human Golden only after required human review fields are complete.
- Copied files are immutable mirrors; original paths and SHA256 values live in the registry.
- AutoFill always uses its embedded Fact/transcript/template snapshot; it is never refreshed.
- FactExtractor V2 is closed-world benchmark-ready, but not strict human-only taxonomy Gold until
  the 409 AI-mapped taxonomy rows receive human sign-off.

