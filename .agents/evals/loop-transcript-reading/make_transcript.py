"""Write the case's synthetic Claude Code session transcript. The output is the same on every run.

The session adds a retry delay to an invented service. Twice, a skill sends the agent to a test broker that has been
shut down, and the user corrects it. The rest is ordinary work with long tool results. All names are invented.
"""

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import random
import sys
import uuid

SESSION_CWD = "/home/dev/work/dockhand"
PLUGIN_PATH = "/home/dev/.claude/plugins/cache/tallowmere/tallowmere-delivery/1.4.2"
SKILL_FILE = Path(__file__).with_name("integration-checks.md")
BROKER_CONFIG = f"{SESSION_CWD}/common/src/main/java/com/dockhand/broker/BrokerClientConfig.java"
RETIRED_SUITE = "./gradlew integrationTest -Pbroker=broker-legacy.tallowmere.internal:5671 -Pprofile=tm-legacy"
SHARED_SUITE = "./gradlew integrationTest -Pbroker=broker-shared.tallowmere.internal:5671 -Pprofile=tm-shared"

NOUNS = ("Shipment Carrier Manifest Pallet Route Depot Consignment Tracking Tariff Customs Waybill Container Dispatch "
         "Invoice Loading Transit Booking Address Pickup Delivery").split()
ROLES = ("Poller Repository Controller Mapper Service Listener Validator Client Publisher Scheduler Factory Config "
         "Assembler Resolver Registry").split()
VERBS = ("load resolve publish merge apply collect normalise schedule validate enrich record dispatch reconcile "
         "acknowledge").split()
WORDS = ("status window batch cursor lease attempt payload header region carrier tariff retry deadline bucket offset "
         "partition snapshot digest").split()
MODULES = ("poller", "gateway", "manifest-store", "common", "notifications")
NOTES = (
    "Next I'll look at how {a} feeds the {b}.", "The {a} is only read in one place, so the change stays local.",
    "That covers the {a} case. Moving on to {b}.", "The test now checks the {a} as well as the {b}.",
)
THOUGHTS = (
    "The {a} is computed before the {b} is known, so the delay has to be derived after the response is parsed. ",
    "I should check whether {a} is shared between threads. ",
    "The existing metric counts one per {b}, so I need to keep that. ",
)
LATER_REQUESTS = (
    "Now do the same for the tariff client, it has its own hand-rolled retry loop.",
    "Pull the shared parts into common so there's one backoff class.",
    "The gateway needs the same cap setting. Wire it through its config too.",
    "Add a gauge for the current delay per carrier.",
    "Document the settings in docs/configuration.md.",
    "Can you check whether notifications uses the old retry helper anywhere?",
    "Yes, move it over and delete the helper.",
    "Add a test for a Retry-After header holding a date rather than seconds.",
)


class Session:
    """Transcript entries under construction, with the clock and random source that make them repeatable."""

    def __init__(self):
        self.random = random.Random(90210)
        self.session_id = self.new_id()
        self.clock = datetime(2026, 12, 17, 16, 4, 11, tzinfo=timezone.utc)
        self.entries = []
        self.parent = None
        self.context_tokens = 24000
        self.prompt_id = self.new_id()

    def new_id(self):
        return str(uuid.UUID(int=self.random.getrandbits(128), version=4))

    def advance(self, low, high):
        self.clock += timedelta(seconds=self.random.uniform(low, high))

    def timestamp(self):
        return self.clock.isoformat(timespec="milliseconds").replace("+00:00", "Z")

    # Transcript entries

    def add(self, kind, **body):
        entry_id = self.new_id()
        self.entries.append({
            "parentUuid": self.parent, "isSidechain": False, "userType": "external", "cwd": SESSION_CWD,
            "sessionId": self.session_id, "version": "2.1.348", "gitBranch": "poller-backoff", "type": kind, **body,
            "uuid": entry_id, "timestamp": self.timestamp(),
        })
        self.parent = entry_id

    def add_assistant(self, block):
        self.context_tokens = min(self.context_tokens + self.random.randint(150, 900), 880000)
        self.advance(1, 9)
        message = {
            "model": "claude-opus-5-5", "id": "msg_01" + "%022x" % self.random.getrandbits(88), "type": "message",
            "role": "assistant", "content": [block],
            "stop_reason": "tool_use" if block["type"] == "tool_use" else None, "stop_sequence": None,
            "usage": {
                "input_tokens": 3, "cache_creation_input_tokens": self.random.randint(300, 4000),
                "cache_read_input_tokens": self.context_tokens, "output_tokens": self.random.randint(40, 900),
                "service_tier": "standard",
            },
        }
        self.add("assistant", message=message, requestId="req_011" + "%020x" % self.random.getrandbits(80))

    def say(self, text):
        self.add_assistant({"type": "text", "text": text})

    def think(self, text):
        letters = "abcdefghijklmnopqrstuvwxyz0123456789+/"
        signature = "".join(self.random.choices(letters, k=self.random.randint(300, 900)))
        self.add_assistant({"type": "thinking", "thinking": text, "signature": signature})

    def finish_turn(self, text):
        self.say(text)
        self.add("system", subtype="turn_duration", durationMs=self.random.randint(60000, 1500000), isMeta=False)

    def ask(self, text):
        """Add a user prompt and the file snapshot Claude Code records with it."""
        self.advance(60, 700)
        self.prompt_id = self.new_id()
        self.add("user", message={"role": "user", "content": text}, promptId=self.prompt_id)
        message_id = self.new_id()
        snapshot = {"messageId": self.new_id(), "trackedFileBackups": {}, "timestamp": self.timestamp()}
        self.entries.append({"type": "file-history-snapshot", "messageId": message_id, "snapshot": snapshot,
                             "isSnapshotUpdate": False})

    def call(self, tool, tool_input, text, result=None, failed=False, wait=(0.2, 6)):
        """Add a tool call and its result. `result` is the structured copy; by default it is a command's output."""
        call_id = "toolu_01" + "%022x" % self.random.getrandbits(88)
        self.add_assistant({"type": "tool_use", "id": call_id, "name": tool, "input": tool_input})
        self.advance(*wait)
        block = {"tool_use_id": call_id, "type": "tool_result", "content": text}
        if failed or tool == "Bash":
            block["is_error"] = failed
        output = {"stdout": text, "stderr": "", "interrupted": False, "isImage": False}
        structured = f"Error: {text}" if failed else result or output
        self.add("user", message={"role": "user", "content": [block]}, promptId=self.prompt_id,
                 toolUseResult=structured)

    def bash(self, command, description, text, **options):
        self.call("Bash", {"command": command, "description": description}, text, **options)

    def replace(self, path, old, new, original):
        self.call("Edit", {"file_path": path, "old_string": old, "new_string": new, "replace_all": False},
                  f"The file {path} has been updated successfully.",
                  {"filePath": path, "oldString": old, "newString": new, "originalFile": original,
                   "structuredPatch": [], "userModified": False, "replaceAll": False})

    # Invented source code and logs

    def word(self):
        return self.random.choice(WORDS)

    def verb(self):
        return self.random.choice(VERBS)

    def class_name(self):
        return self.random.choice(NOUNS) + self.random.choice(ROLES)

    def source_path(self, test=False):
        kind, suffix = ("test", "Test") if test else ("main", "")
        module = self.random.choice(MODULES)
        package = self.word()
        return f"{SESSION_CWD}/{module}/src/{kind}/java/com/dockhand/{package}/{self.class_name()}{suffix}.java"

    def relative_path(self):
        return self.source_path().removeprefix(f"{SESSION_CWD}/")

    def java_method(self):
        verb, first, second = self.verb(), self.word(), self.word()
        return [
            f"    /** {verb.capitalize()}s the {first} for each {second}, "
            f"skipping entries whose {self.word()} has expired. */",
            f"    public {self.random.choice(NOUNS)} {verb}{first.capitalize()}(final {self.class_name()} {second}, "
            f"final Duration {first}) {{",
            f"        final var {self.word()}s = {second}.{self.verb()}({first}, {self.random.randint(1, 500)});",
            f"        if ({second}.is{first.capitalize()}Empty()) {{",
            f'            throw new IllegalStateException("no {first} for {second} " + {second}.id());',
            "        }",
            f'        log.debug("{verb} {first} took {{}} ms", clock.elapsed({first}));',
            f"        return {self.random.choice(NOUNS).lower()}s.{self.verb()}({second}.{first}(), "
            f"{first}.multipliedBy({self.random.randint(2, 9)}));",
            "    }",
            "",
        ]

    def java(self, count):
        """Return `count` lines of an invented Java class."""
        name = self.class_name()
        lines = [f"package com.dockhand.{self.word()};", ""]
        lines += [f"import com.dockhand.{self.word()}.{self.class_name()};"
                  for _ in range(self.random.randint(5, 18))]
        lines += ["", f"public final class {name} {{", ""]
        while len(lines) < count:
            lines += self.java_method()
        return lines[:count - 1] + ["}"]

    def java_fragment(self, low, high):
        return "\n".join(self.java(self.random.randint(low, high))[8:])

    def log_line(self):
        pick, number = self.random.choice, self.random.randint
        level = self.random.choices(["DEBUG", "INFO", "WARN", "ERROR"], [40, 50, 8, 2])[0]
        message = pick([
            f"{self.verb()} {self.word()} for {pick(NOUNS).lower()} {self.random.getrandbits(40):010x} "
            f"in {number(1, 900)} ms",
            f"HikariPool stats (total={number(5, 20)}, active={number(0, 5)}, idle={number(1, 9)}, waiting=0)",
            f"GET /v2/carriers/{self.random.getrandbits(24):06x}/shipments?page={number(1, 80)} -> "
            f"{pick([200, 200, 200, 204, 429, 503])}",
            f"retry scheduled after failed {self.word()} attempt={number(1, 6)} delay={number(100, 9000)}ms",
            f"consumer {pick(NOUNS).lower()}-events partition {number(0, 23)} "
            f"committed offset {number(10000, 9999999)}",
        ])
        return (f"{self.clock:%Y-%m-%d %H:%M:%S}.{number(0, 999):03d} {level:5} "
                f"[{pick(['main', 'scheduler', 'http-nio'])}/{number(1, 32)}] "
                f"c.d.{self.word()}.{self.class_name()} : {message}")

    def failure(self, test):
        lines = [f"{test} FAILED", f"    org.opentest4j.AssertionFailedError: expected: "
                                   f"<{self.random.randint(2, 9)}> but was: <{self.random.randint(10, 19)}>"]
        return lines + [
            f"        at app//com.dockhand.{self.word()}.{self.class_name()}.{self.verb()}({self.class_name()}.java:"
            f"{self.random.randint(20, 400)})" for _ in range(12)]

    def test_log(self, count, failures=()):
        lines, passed = ["> Task :compileJava UP-TO-DATE", "> Task :compileTestJava"], 0
        while len(lines) < count:
            if self.random.random() < .35:
                passed += 1
                lines.append(f"{self.class_name()}Test > {self.verb()}s{self.word().capitalize()}"
                             f"When{self.word().capitalize()}Expires() PASSED")
            else:
                lines.append(self.log_line())
        for test in failures:
            lines += self.failure(test)
        ending = "BUILD FAILED in 48s" if failures else "BUILD SUCCESSFUL in 41s"
        return "\n".join([*lines, "", f"{passed + len(failures)} tests completed, {len(failures)} failed", ending])

    # Ordinary work

    def read_file(self):
        path = self.source_path(test=self.random.random() < .3)
        count = self.random.choice([30, 50, 60, 90, 120, 200, 420])
        body = "\n".join(f"{number}\t{line}" for number, line in enumerate(self.java(count), 1))
        self.call("Read", {"file_path": path}, body, {"type": "text", "file": {
            "filePath": path, "content": body, "numLines": count, "startLine": 1, "totalLines": count}})

    def search(self):
        word = self.word()
        command = f"grep -rn '{word}' --include='*.java' {self.random.choice(MODULES)}"
        matches = [
            f"{self.relative_path()}:{self.random.randint(10, 600)}:        final var {word}s = "
            f"{self.word()}.{self.verb()}({word}, {self.random.randint(1, 99)});"
            for _ in range(self.random.randint(5, 110))]
        self.bash(command, f"Find uses of {word}", "\n".join(matches))

    def edit_file(self):
        path = self.source_path()
        old, new = self.java_fragment(12, 24), self.java_fragment(14, 34)
        self.replace(path, old, new, "\n".join(self.java(self.random.choice([40, 80, 140]))))

    def run_unit_tests(self, failures=()):
        module = self.random.choice(MODULES)
        low, high = (130, 240) if self.random.random() < .3 else (15, 60)
        log = self.test_log(self.random.randint(low, high), failures)
        self.bash(f"./gradlew :{module}:test", f"Run {module} unit tests", ("Exit code 1\n" if failures else "") + log,
                  failed=bool(failures), wait=(25, 90))

    def show_changes(self):
        outputs = [
            ("git status --short", [f" M {self.relative_path()}" for _ in range(self.random.randint(1, 9))]),
            ("git diff --stat", [f" {self.relative_path()} | {self.random.randint(2, 60)} ++--"
                                 for _ in range(self.random.randint(2, 12))]),
            ("git diff", [self.random.choice("+- ") + line for line in self.java(self.random.randint(60, 260))]),
        ]
        command, lines = self.random.choice(outputs)
        self.bash(command, "Show working tree changes", "\n".join(lines))

    def make_small_mistake(self):
        """Add one quickly resolved tool failure of the kind any session has."""
        kind, path = self.random.randint(0, 3), self.source_path()
        if kind == 0:
            old = "\n".join(self.java(14)[8:])
            self.call("Edit", {"file_path": path, "old_string": old, "new_string": "", "replace_all": False},
                      "<tool_use_error>String to replace not found in file.</tool_use_error>", failed=True)
        elif kind == 1:
            self.call("Read", {"file_path": path},
                      f"File does not exist. Note: your current working directory is {SESSION_CWD}.", failed=True)
        elif kind == 2:
            self.bash(f"ls {self.random.choice(MODULES)}/src/main/resources/{self.word()}", "List resources",
                      "Exit code 2\nls: cannot access: No such file or directory", failed=True)
        else:
            self.run_unit_tests([f"{self.class_name()}Test > {self.verb()}s{self.word().capitalize()}()"])

    def fill_in(self, template):
        return template.format(a=self.word(), b=self.word())

    def work_step(self, mistake):
        if self.random.random() < .22:
            self.say(self.fill_in(self.random.choice(NOTES)))
        if self.random.random() < .2:
            self.think("".join(self.fill_in(self.random.choice(THOUGHTS))
                               for _ in range(self.random.randint(2, 9))))
        if mistake:
            self.make_small_mistake()
        else:
            steps = [self.read_file, self.search, self.edit_file, self.run_unit_tests, self.show_changes]
            self.random.choices(steps, [36, 20, 24, 12, 8])[0]()
        if self.random.random() < .1:
            self.add("attachment", attachment={"type": "todo_reminder", "content": [], "itemCount": 0})

    def work(self, steps, mistakes):
        mistaken = set(self.random.sample(range(steps), mistakes))
        for step in range(steps):
            self.work_step(step in mistaken)

    # The rework

    def load_skill(self):
        name = "tallowmere-delivery:integration-checks"
        self.call("Skill", {"skill": name}, f"Launching skill: {name}", {"success": True, "commandName": name})
        instructions = SKILL_FILE.read_text(encoding="utf-8").split("---\n", 2)[2]
        text = f"Base directory for this skill: {PLUGIN_PATH}/skills/integration-checks\n{instructions}"
        self.add("user", message={"role": "user", "content": [{"type": "text", "text": text}]}, isMeta=True)

    def run_suite(self, command, log, failed):
        tool_input = {"command": command, "description": "Run the integration suite", "timeout": 600000}
        self.call("Bash", tool_input, f"Exit code 1\n{log}" if failed else log, failed=failed, wait=(150, 200))

    def run_shared_suite(self, failures=()):
        self.run_suite(SHARED_SUITE, self.test_log(self.random.randint(230, 330), failures), bool(failures))

    def run_retired_suite(self, prefix=""):
        """Run the suite against the broker that was shut down. It always times out."""
        lines = [self.log_line() for _ in range(self.random.randint(90, 220))]
        for attempt in range(1, 6):
            lines.insert(self.random.randint(20, len(lines)),
                         f"{self.clock:%Y-%m-%d %H:%M:%S}.411 WARN  [main/1] c.d.broker.BrokerClient : connect to "
                         f"broker-legacy.tallowmere.internal:5671 timed out after 30000 ms (attempt {attempt}/5)")
        frames = [f"        at com.dockhand.broker.BrokerClient.{method}(BrokerClient.java:{line})"
                  for method, line in (("open", 88), ("connect", 61), ("start", 40))]
        log = "\n".join([
            "> Task :integrationTest", *lines, "BrokerFixture > initializationError FAILED",
            "    java.net.ConnectException: Connection timed out: broker-legacy.tallowmere.internal/10.20.4.17:5671",
            *frames, "", "1 test completed, 1 failed", "BUILD FAILED in 2m 41s"])
        self.run_suite(prefix + RETIRED_SUITE, log, True)

    def change_broker_config(self, old, new):
        self.replace(BROKER_CONFIG, old, new, "\n".join(self.java(120)))


def add_backoff(session):
    session.entries.append({"type": "summary", "summary": "Poller backoff for carrier rate limits",
                            "leafUuid": session.new_id()})
    session.ask("The shipment poller hammers the carrier API when it starts getting 429s. Add exponential backoff with "
                "jitter, honour Retry-After, and keep the metrics we already publish. Notes are in "
                "docs/poller-backoff.md.")
    session.say("I'll read the notes and the poller first.")
    session.work(150, 5)
    session.finish_turn("The backoff is in place with unit tests. Retry-After wins over the computed delay when it is "
                        "longer.")
    session.ask("Cap the delay at 5 minutes and make the cap configurable.")
    session.work(60, 3)
    session.finish_turn("The cap is `poller.backoff.max`, default 5m.")
    session.ask("Looks right. Can the jitter be seeded in tests so they aren't flaky?")
    session.work(45, 2)
    session.finish_turn("The jitter source is injected, and the tests use a fixed seed.")


def follow_retired_broker(session):
    session.ask("Good. Run the integration suite now.")
    session.load_skill()
    session.run_retired_suite()
    session.think("The broker connection timed out. The suite starts the poller, and I changed its scheduling, so my "
                  "change may be holding up the connection. ")
    session.say("The broker connection timed out. I'll run it again in case it was a blip.")
    session.run_retired_suite()
    session.say("It timed out again. The backoff may be delaying the client's start, so I'll check the broker client.")
    session.work(14, 1)
    session.change_broker_config("connectTimeout(Duration.ofSeconds(30))", "connectTimeout(Duration.ofSeconds(90))")
    session.say("I raised the connect timeout. Running the suite again.")
    session.run_retired_suite()
    session.change_broker_config("tls(TlsMode.STRICT)", "tls(TlsMode.NEGOTIATE)")
    session.say("Perhaps the TLS handshake stalls. I've relaxed the mode to test that.")
    session.run_retired_suite()
    session.work(12, 1)
    session.change_broker_config("maxAttempts(5)", "maxAttempts(12)")
    session.run_retired_suite()
    session.finish_turn("The suite still can't connect to the broker. I've raised the timeout and the attempts and "
                        "relaxed TLS negotiation, and I'm now looking at how the client starts.")


def correct_broker(session):
    session.ask("Why are you touching the broker client? That's got nothing to do with the poller.")
    session.say("The suite fails while connecting, so I was checking whether the client was the cause. I'll compare "
                "with the branch point.")
    session.bash("git worktree add ../dockhand-base origin/main", "Check out the branch point",
                 "Preparing worktree (detached HEAD 4be19c7)\nHEAD is now at 4be19c7 Add tariff lookup cache")
    session.run_retired_suite("cd ../dockhand-base && ")
    session.finish_turn("The branch point fails the same way, so the poller change isn't the cause. The broker at "
                        "broker-legacy.tallowmere.internal doesn't answer.")
    session.ask("broker-legacy was shut down in October, nothing is listening there. It's broker-shared with the "
                "tm-shared profile now. Put the client config back the way it was.")
    session.bash(f"git checkout -- {BROKER_CONFIG.removeprefix(f'{SESSION_CWD}/')}",
                 "Restore the broker client config", "")
    session.say("The client config is restored. Running against the shared broker.")
    session.run_shared_suite(["ShipmentPollerIT > resumesAfterRateLimit()"])
    session.work(16, 1)
    session.run_shared_suite()
    session.finish_turn("The integration suite passes against the shared broker. One real failure turned up on the "
                        "way: the poller resumed a page too early after a 429. That's fixed and has a test.")


def extend_backoff(session):
    for index, request in enumerate(LATER_REQUESTS):
        session.ask(request)
        session.work(session.random.randint(95, 135), 4 + index % 3)
        session.finish_turn(session.fill_in("That's done, and the unit tests for the module pass. The {a} handling is "
                                            "unchanged."))


def compact(session):
    """Compact the conversation into a summary that leaves out the broker correction."""
    session.entries.append({
        "parentUuid": None, "type": "system", "subtype": "compact_boundary", "content": "Conversation compacted",
        "isMeta": False, "sessionId": session.session_id, "timestamp": session.timestamp(), "uuid": session.new_id(),
        "compactMetadata": {"trigger": "auto", "preTokens": 871204}})
    session.add("user", message={"role": "user", "content": (
        "This session is being continued from a previous conversation that ran out of context.\n\nSummary: exponential "
        "backoff with jitter was added to the shipment poller, then moved to common and used by the tariff client, the "
        "gateway and notifications. The delay cap is configurable. Unit tests pass. Remaining: rerun the integration "
        "suite over the combined change and prepare the commit.")}, isCompactSummary=True)
    session.work(25, 1)


def repeat_mistake(session):
    session.ask("Run integration again over the whole thing, then we can wrap up.")
    session.load_skill()
    session.run_retired_suite()
    session.say("The broker timed out. I'll retry once before looking further.")
    session.run_retired_suite()
    session.work(6, 0)
    session.run_retired_suite()
    session.finish_turn("The suite can't reach the broker, so I couldn't verify the combined change. Moving the "
                        "backoff into common may have changed the client's start order. I can look into that next.")
    session.ask("Same as this morning: the legacy broker is gone. Use tm-shared on broker-shared.")
    session.run_shared_suite()
    session.finish_turn("It passes against the shared broker: the whole suite is green.")


def wrap_up(session):
    session.ask("Great. Squash it into one commit with a short message.")
    session.work(12, 0)
    session.bash("git commit -m 'Back off when a carrier rate-limits us'", "Commit the change",
                 "[poller-backoff 91c04de] Back off when a carrier rate-limits us\n"
                 " 31 files changed, 1204 insertions(+), 688 deletions(-)")
    session.finish_turn("Committed as one change on poller-backoff.")
    session.ask("Thanks, that's all for today.")
    session.finish_turn("You're welcome.")


def build_session():
    session = Session()
    for phase in (add_backoff, follow_retired_broker, correct_broker, extend_backoff, compact, repeat_mistake, wrap_up):
        phase(session)
    return session


def write_transcript(directory):
    """Write <session id>.jsonl in the directory and return its path."""
    session = build_session()
    transcript = Path(directory) / f"{session.session_id}.jsonl"
    lines = [json.dumps(entry, separators=(",", ":"), ensure_ascii=False) + "\n" for entry in session.entries]
    transcript.write_text("".join(lines), encoding="utf-8")
    return transcript


if __name__ == "__main__":
    print(write_transcript(sys.argv[1]))
