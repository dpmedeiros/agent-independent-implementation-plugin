// The improvement loop's read-only pane: a row above the prompt with the counts, and a pane that lists the items.
// It runs three commands (`improve --json`, `improve pause`, `improve resume`) and does nothing until the loop is
// installed. Everything in the JSON is data: it is checked here and drawn only as text, or as an https link.
import type { Register } from "claude-code"

const PANE = "improvement-loop"
const TITLE = "Improvement loop"
const NOT_INSTALLED = "The improvement loop isn't installed."
const MAX_ROWS = 100 // A tree past the engine's limits draws nothing.
const LABELS = ["finding", "fix"]
const STATES = ["open", "waiting", "blocked", "merged"]
// The reasons a listed item can have, worded as `improve` prints them.
const REASONS = new Map([
  ["ready-to-ship", "ready to ship"], ["pull-request-open", "pull request open"], ["privacy", "contains private text"],
  ["ci-config", "changes CI or git configuration"], ["too-large", "too large to check"],
  ["marketplace-not-updated", "merged; marketplace not updated"],
])
const NAME = /^[A-Za-z0-9._-]{1,100}$/
const PLUGIN_ID = /^[A-Za-z0-9._-]{1,100}@[A-Za-z0-9._-]{1,100}$/
const DATE = /^\d{4}-\d{2}-\d{2}$/
const HTTPS = /^https:\/\/[A-Za-z0-9._\/-]{1,300}$/

const count = (value: unknown) => (Number.isSafeInteger(value) && (value as number) > 0 ? (value as number) : 0)
const matching = (pattern: RegExp, value: unknown) =>
  typeof value === "string" && pattern.test(value) ? value : null
const list = (value: unknown): any[] => (Array.isArray(value) ? value.filter(entry => entry && typeof entry === "object") : [])
const plural = (number: number, one: string, many: string) => (number ? [`${number} ${number === 1 ? one : many}`] : [])

// The counts the SessionStart hook prints, from the same fields.
function counts(data: any, items: any[]) {
  const labelled = (label: string) => items.filter(item => item.label === label).length
  const waiting = items.filter(item => item.label === "fix" && item.state === "waiting")
  const open = waiting.filter(item => item.reason === REASONS.get("pull-request-open")).length
  const warnings = data.warnings ?? {}
  const unconfigured = waiting.filter(item => !item.repo_configured && item.reason !== REASONS.get("pull-request-open"))
    .length
  const parts = [
    ...plural(waiting.length - open - unconfigured, "fix ready to ship", "fixes ready to ship"),
    ...plural(unconfigured, "fix waits for a repo to be added", "fixes wait for a repo to be added"),
    ...plural(open, "pull request open", "pull requests open"),
    ...plural(labelled("finding"), "finding", "findings"),
    ...plural(count(data.expired), "finding expired", "findings expired"),
    ...plural(count(warnings.failed_runs), "failed run", "failed runs"),
    ...plural(count(warnings.skipped_repos), "repo skipped", "repos skipped"),
    ...(Array.isArray(warnings.messages) && warnings.messages.includes("repo-unreadable")
      ? ["can't read every configured repo"] : []),
    ...(data.paused ? [] : plural(count(warnings.waiting_sessions),
      "session waits for a review", "sessions wait for a review")),
    ...plural(count(warnings.unreadable_sessions), "session couldn't be read", "sessions couldn't be read"),
    ...(data.paused ? ["automatic reviews are paused"] : []),
  ]
  return parts.join(", ") || "no items"
}

// The document `improve --json` printed, with only the values that have their expected form; null when it isn't one.
function parse(text: string, started: number) {
  let data: any
  try {
    data = JSON.parse(text)
  } catch {
    return null
  }
  if (data?.schema !== 1 || typeof data.paused !== "boolean" || !Array.isArray(data.items)) {
    return null
  }
  const items = list(data.items)
    // An earlier version's `improve` labels a waiting fix `approval`.
    .map(item => (item.label === "approval" ? { ...item, label: "fix" } : item))
    .filter(item => count(item.id) && LABELS.includes(item.label) && STATES.includes(item.state))
    .map(item => ({
      id: item.id as number, label: item.label as string, state: item.state as string,
      repo: matching(NAME, item.repo), date: matching(DATE, item.date), reason: REASONS.get(item.reason) ?? null,
      number: count(item.pr?.number), url: matching(HTTPS, item.pr?.url),
      repo_configured: item.repo_configured !== false, // An earlier version's `improve` doesn't say.
    }))
  const upgrades = list(data.upgrades)
    .filter(entry => matching(PLUGIN_ID, entry.plugin) && matching(NAME, entry.version) && count(entry.improvements)
      && Date.parse(entry.at) > started)
    .map(entry => `${entry.plugin} ${entry.version} is installed (${entry.improvements} improvements). `
      + "Restart this session to use it.")
  return { paused: data.paused as boolean, counts: counts(data, items), items, upgrades }
}

type View = { problem: string } | NonNullable<ReturnType<typeof parse>>

// Module variables, reset when the plugin reloads.
let view: View | null = null // null until the loop is known to be installed.
let failure = "" // How the last Pause or Resume failed.
let started: number | undefined
let latest = 0

// The launcher's path when the loop is installed, else null.
async function launcher($: any) {
  let home
  try {
    home = await $.env.get("HOME")
    if (!home) {
      return null
    }
    const state = (await $.env.get("XDG_STATE_HOME")) || `${home}/.local/state`
    await $.fs.stat(`${state}/improvement-loop/config.toml`)
  } catch {
    return null
  }
  return `${home}/.local/bin/improve`
}

async function load($: any): Promise<View | null> {
  const improve = await launcher($)
  if (!improve) {
    return null
  }
  try {
    await $.fs.stat(improve)
  } catch {
    return { problem: "improve wasn't found at ~/.local/bin/improve." }
  }
  let result
  try {
    result = await $.process.run([improve, "--json"], { env: { CLAUDECODE: "" }, timeoutMs: 60000 })
  } catch {
    return { problem: "improve --json couldn't be run or didn't finish in 60 seconds." }
  }
  if (result.exitCode !== 0) {
    return { problem: `improve --json failed with exit ${result.exitCode}; run improve in a terminal.` }
  }
  return parse(result.stdout, started ?? 0) ?? { problem: "improve --json didn't print the loop's JSON." }
}

async function refresh($: any) {
  const mine = ++latest
  let next: View | null
  try {
    next = await load($)
  } catch {
    next = { problem: "The improvement loop couldn't be checked." }
  }
  if (mine === latest && (next || view)) { // Nothing to redraw while not installed.
    view = next
    $.ui.invalidate("ui.render")
  }
}

async function press($: any, command: "pause" | "resume") {
  const improve = await launcher($)
  failure = ""
  if (improve) {
    try {
      const result = await $.process.run([improve, command], { env: { CLAUDECODE: "" }, timeoutMs: 60000 })
      failure = result.exitCode === 0 ? "" : `improve ${command} failed with exit ${result.exitCode}.`
    } catch {
      failure = `improve ${command} couldn't be run or didn't finish in 60 seconds.`
    }
  }
  await refresh($)
}

export const register: Register = on => {
  on("session.start", async ($, e, next) => {
    const result = await next(e)
    // A review's own session shows nothing, as in the SessionStart hook.
    try {
      if ((await $.env.get("IMPROVEMENT_LOOP_WORKER")) === "1") {
        return result
      }
    } catch {
      return result // Without the environment, the loop can't be found either.
    }
    try {
      started ??= await $.clock.now()
    } catch {
      started ??= Infinity // No clock: no upgrade can be said to be newer than the session.
    }
    void refresh($) // The session doesn't wait for it.
    return result
  })

  on("ui.render", { component: "AbovePrompt" }, ($, e, next) => {
    if (!view || e.props.hasSurvey) {
      return next(e)
    }
    const { Box, Text, Button } = $.ui.resolve(e)
    const open = async () => {
      await $.ui.open({ id: PANE, title: TITLE })
      await refresh($)
    }
    return (
      <Box gap={1}>
        <Text wrap="truncate-end">{`${TITLE}: ${"problem" in view ? view.problem : view.counts}`}</Text>
        <Button key="list" hotkey="l" onPress={open}>List</Button>
      </Box>
    )
  })

  on("ui.render", { component: "Pane", requestId: PANE }, ($, e) => {
    const { Box, Text, Button, Link } = $.ui.resolve(e)
    if (!view || "problem" in view) {
      return <Text>{view ? view.problem : NOT_INSTALLED}</Text>
    }
    const command = view.paused ? "resume" : "pause"
    return (
      <Box flexDirection="column">
        <Text>{view.counts}</Text>
        {view.upgrades.slice(0, MAX_ROWS).map(line => <Text>{line}</Text>)}
        {view.items.slice(0, MAX_ROWS).map(item => (
          <Box flexDirection="column">
            <Box columnGap={1} flexWrap="wrap">
              <Text>{[`#${item.id}`, item.label,
                item.reason && (item.repo_configured || item.reason !== REASONS.get("ready-to-ship"))
                  ? `${item.state}: ${item.reason}` : item.state,
                item.repo, item.date].filter(Boolean).join("  ")}</Text>
              {item.url ? <Link href={item.url}>{`pull request #${item.number}`}</Link> : null}
            </Box>
            {!item.repo_configured
              ? <Box paddingLeft={4}><Text>{"repo not added to the loop; run improve repos add <path>"}</Text></Box>
              : item.reason === REASONS.get("ready-to-ship")
                ? <Box paddingLeft={4}><Text>{`improve show ${item.id}`}</Text></Box> : null}
          </Box>
        ))}
        {view.items.length > MAX_ROWS
          ? <Text>{`${view.items.length - MAX_ROWS} more; run improve to see them`}</Text> : null}
        {failure ? <Text>{failure}</Text> : null}
        <Button key="pause" hotkey="p" onPress={() => press($, command)}>
          {command === "pause" ? "Pause" : "Resume"}
        </Button>
      </Box>
    )
  })
}
