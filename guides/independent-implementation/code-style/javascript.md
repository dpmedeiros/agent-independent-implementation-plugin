# JavaScript and TypeScript

Use function declarations for reusable logic. Keep arrow functions for short inline callbacks and established framework idioms such as React components, custom hooks or Vue composition functions. Respect the project's lint rules.

Prefer destructured object parameters when swapping adjacent arguments would silently produce a plausible wrong result, as with two path strings. Named arguments make the distinction visible at the call site. Keep positional arguments where a swap fails clearly, regardless of argument count. Preserve existing public signatures unless a change is authorized.
