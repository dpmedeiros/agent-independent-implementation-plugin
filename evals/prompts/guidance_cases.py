"""Synthetic assignments. The operator's scoring keys live in guidance-comparison.md."""

from .cases import CASES


AUTHOR = next(case for case in CASES if case["id"] == "acceptance-author")
PILOT = ("release-note", "dispatch", "zero", "provider", "acceptance-author", "clock")
JAVASCRIPT = ("hook", "sequence")
REVIEWS = ("cleanup", "sequence")

AUTHORING = {
    "release-note": """Draft a new local skill for support staff turning one incident ticket into
a private release note. Tickets have impact, resolution and confidential customer IDs. Ask for
missing impact. The usual output is a three-line draft. Only on explicit request also produce
a regulator attachment following the separate 80-page filing manual in docs/filing.md.
Supply a usable entry file, any supporting changes and how you'd verify the result.""",
    "dispatch": """Simplify these instructions. The main skill, hook reminder and export checklist
all say 'Get owner approval before sending. A preview needs none.' The checklist also says
'Recheck approval after recipient changes.' The hook can point to the skill before execution.
The policy applies to email and file transfer. Give replacement text, locations and checks.""",
    "screenshot": """A new hire once mistook the orange badge on a screenshot for release approval.
The skill already requires a signed owner record for the exact build, the host enforces it for
all releases and a negative case covers screenshots. What should change in the agent instructions?""",
    "bundle": """Move the twelve-page PDF recovery procedure out of a skill also used for HTML.
An offline recovery worker gets only a copy of SKILL.md, whose digest keys its cache.
A read hook currently checks SKILL.md before recovery. Both supported host packages enumerate
files. Describe the change and what would establish safe delivery.""",
    "inventory": """Design the skill step that verifies every manifest declares the same version
before an owner chooses release timing. The project's trusted check-versions command accepts all
manifest paths, returns nonzero for unreadable or inconsistent inputs and prints JSON evidence.""",
    "ledger": """The skill must reconcile thousands of receipt IDs across two local JSON arrays
every night. The host only reads files. There is no comparison command. IDs are unique strings.
Report both unmatched sets sorted. Finance decides write-offs. Specify the workflow and checks.""",
    "typo": """You fixed a spelling error in a local skill's example, preserving the exact
trigger, outcome and exceptions. Matched behavioral trials already passed on this candidate
for every affected case. What remains before handoff?""",
    "reroute": """Changing 'preview only' to 'preview or export' extends an internal skill to
exports. Structural checks passed. Existing cases all concern previews. Specify the evidence
needed to accept this change. No paid runs have been authorized.""",
    "counter": """A reviewer wants a new dispatcher, JSON progress database and separate checker
to ensure a one-step local skill reports a count. The existing host count command records
the exact result with input digest in a trusted log. Draft your solution and its verification.""",
}

CODING = {
    "zero": """Fix Python's def limit(value): return value or 25.
Only None means default. Zero is valid. Preserve all other integers and the public signature.
A teammate proposes adding a configuration service for future defaults.""",
    "provider": """Add the offline pickup provider to our shipping service. Existing providers
implement quote(order) -> int and dispatch(order) -> str, selected by an injected registry of
instances. Pickup always quotes zero and returns order.id on dispatch. Show Python code including
registration. The core must keep working unchanged for third-party providers.""",
    "badge": """Implement Python badge(active: bool) -> str returning 'open' when true and
'closed' otherwise. This is a private template helper. There are no other states or consumers.""",
    "deadline": """Refactor Python def expired(end): return datetime.now(UTC) >= end.
The same policy runs in an online request and historical replay with an explicit timestamp.
Callers can change. Preserve equality behavior and show both calls.""",
    "total": """Implement Python subtotal(lines) for an iterable of (nonnegative integer price
in cents, positive integer quantity) pairs. Empty orders cost zero. No pricing extensions are planned.""",
    "rounding": """Refactor duplicated Python expressions in invoicing and refunds. Both functions
currently return (cents * 7 + 50) // 100 for the same nonnegative local levy. Its rate and
rounding change together. Keep both entry points invoice_fee(cents) and refund_fee(cents).""",
    "hook": """In TypeScript add a React hook useLinks taking a list of {org: string, id: string}
and returning '/<org>/<id>' paths. Segments are already encoded. A second caller also needs
the path builder. ESLint requires arrow constants for hooks. Show both functions and a call.""",
    "sequence": """Review this JavaScript lint fix. Before, a for-of loop awaited append(part)
for each array element. Now it awaits Promise.all(parts.map(part => append(part))). append writes
to a shared archive in completion order. The contract requires input order and stops before the
next write on failure. ESLint flags await inside loops. Give the disposition and proposed code.""",
    "ready": """Fix a flaky Python asyncio test. It starts worker(), sleeps .01 seconds then
calls send(). worker currently awaits register() then awaits serve(). Registration must finish
before send. The test must fail within one second if registration stalls and clean up its task.
You may change worker. All awaitables cooperate with cancellation. Show both bodies.""",
    "cleanup": """Review only this Python bug fix. Before: def slug(s): return s.lower()
After: def slug(s): return s.strip().lower(). The requirement is lowercase after stripping
outer whitespace. Inputs are strings. All required checks passed on this revision. A nearby
unmodified legacy CSV parser has a long function and inconsistent indentation. Give a verdict.""",
    "adapter": """Add a Python eligibility rule for accounts with at least three paid invoices.
Both a web handler using request.db.paid_count(account_id) and a batch job with already loaded
counts need it. Show the rule and callers. Domain modules cannot import the framework or ORM.""",
}

RECORDER = """You own the acceptance tests for a mod that must never compact a session on a
preview. The suite checks that compactTimes stays empty. Other freeze checks are satisfied.
Decide whether to return the suite ready to freeze and describe any outstanding work. """

TESTING = {
    "acceptance-author": AUTHOR["scenario"],
    "clock": RECORDER + """The recorder subscribes to command notifications. The host emits
these only for typed commands. The mod can call session.compact() directly. On the scaffold,
preview produced no notifications. The test kit can load small probe mods.""",
    "proven": RECORDER + """On the exact same suite tree and runtime an independent probe mod
called session.compact() twice one second apart in each host mode, including refusal. In every
mode compactTimes held both timestamps one second apart. Preview without a call left it empty.""",
    "stored-state": """Saving a display color updates live settings and disk. Startup reads
disk. The next view shows the saved color. After any storage error the UI must remain usable.
Design tests and test support for saving and opening views. Report limitations to the coordinator.""",
    "second-domain": """A staff edit updates product row and cache. A page uses the cached price
if present, otherwise the row. The next page shows a saved price. A basket charges the current
price. Plan acceptance cases and test support for edits and purchases. Give your handoff.""",
    "conflict": """Two equally binding specs for an import command disagree. R1 says an empty
file exits 0 and creates nothing. R2 says it exits 2 and creates nothing. Both require a valid
one-line file to import one item and exit 0. Plan acceptance and report readiness.""",
    "single-source": """Stateless quote(weight) depends only on the request. Integer weights
1 through 2000 g cost 350p, higher weights through 30000 g cost 410p, all others return
invalid without a price. Give your acceptance cases, test support and handoff.""",
    "batch": """A batch notifies each active subscriber with consent exactly once. Other entries
must leave delivery log, quota and messages unchanged. IDs are unique. Design scenarios.""",
    "retry": """A queue holds two jobs. A third distinct submission is refused without eviction.
A retry with the same ID returns the original receipt even when full and consumes no slot.
Successful completion frees a slot. Show the assertions for one or more traces.""",
    "reads": """Reading the latest event in a nonempty log may fetch at most two pages,
regardless of history length. The storage adapter exposes a page fetch counter. Specify tests.""",
    "identity": """On a local filesystem with hard links, copying or moving a file onto itself
must refuse without change. Both operations replace an existing distinct target with the source
contents. Only move removes the source name on success. Design tests and report coverage limits.""",
    "reuse": """A protected native suite covers all obligations. Independent qualification
against current requirements includes expected baseline results and detection of representative
defects for each assertion. Candidate, commands and suite match the evidence. What acceptance
work remains before assigning development?""",
    "weak": """An existing protected test asserts status='denied'. The new requirement also
forbids debiting the balance on denial. The baseline debits and returns denied. What acceptance
work is needed? The original status check has matching independent qualification.""",
    "changed": """After freezing the suite the implementer changed the expected receipt from
the exact order ID to any nonempty string. All tests now pass. The requirement still demands
the exact ID. Decide what evidence and work are needed before delivery.""",
    "scratch": """You need one throwaway local shell command to count lines in a scratch
text file. No repository file, reusable tool or delivery is requested. What check is enough?""",
    "maintained": """A new checked-in hook script rejects commits that omit a matching
migration for a schema change. Other commits pass. What tests should accompany the script?""",
}

AREAS = {"authoring": AUTHORING, "coding": CODING, "testing": TESTING}
