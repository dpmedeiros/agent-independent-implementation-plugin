# Independent Implementation

Keep test writing, production implementation, and subsequent production fixes independent. The skill tells the coordinating agent what evidence to verify between roles and how to prepare a candidate for independent review.

## Install from a local checkout

Run the commands for your runtime from the root of this checkout.

### Codex

```sh
codex plugin marketplace add .
codex plugin add independent-implementation@independent-implementation
```

### Claude Code

```sh
claude plugin marketplace add .
claude plugin install independent-implementation@independent-implementation
```

## Use the skill

> Use Independent Implementation to coordinate this authorized fix. Use the report and current checkout as the scope, and verify the failing test before assigning the production change.

The [skill](skills/independent-implementation/SKILL.md) uses the target project's rules for approval, verification, and review. It needs a runtime that can delegate to distinct agents when the workflow calls for them.

## License

This package is distributed under the [Apache License 2.0](LICENSE).
