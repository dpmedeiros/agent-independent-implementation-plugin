"""Plugin repositories and a marketplace checkout whose github.com origins are local bare repositories.

Origins use `git@github.com:acme/<name>.git` URLs. The sandbox's GIT_SSH_COMMAND serves them from
`<sandbox>/remotes/acme/<name>.git`, so `git remote get-url origin` reports a real github.com URL.
"""

import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import tempfile

from loop_sandbox import REAL_GIT, write_executable

OWNER = "acme"
MARKETPLACE_NAME = "agent-marketplace"
PASSING_TEST = "import unittest\n\n\nclass Passing(unittest.TestCase):\n    def test_passes(self):\n        pass\n"
FAILING_TEST = (
    "import unittest\n\n\nclass Failing(unittest.TestCase):\n    def test_fails(self):\n        self.fail('broken')\n"
)
GUIDE_PATH = "docs/guide.md"
SKILL_PATH = "skills/example/SKILL.md"
SKILL_FRONTMATTER = "---\nname: example\ndescription: Use when an example helps.\n---\n"
# Instruction and documentation files on every plugin repo's first commit. Only an edit of such a file can merge by
# itself, so the fixes that tests expect to merge edit these instead of adding files.
BASE_TEXTS = {
    GUIDE_PATH: "# Widget\n\nFirst line.\nSecond line.\n",
    SKILL_PATH: SKILL_FRONTMATTER + "Prefer the longer form.\n",
    **{f"docs/{name}.md": f"# About {name}\n" for name in ("by-hand", "new", "notes", "other", "second")},
}


def git(sandbox, cwd, *arguments, extra_env=None):
    result = subprocess.run(
        [REAL_GIT, *arguments], cwd=cwd, env=sandbox.env(**(extra_env or {})), capture_output=True, text=True,
        timeout=60, check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(f"git {' '.join(arguments)} failed in {cwd}: {result.stderr}")
    return result.stdout.strip()


def ssh_url(name):
    return f"git@github.com:{OWNER}/{name}.git"


def bare_path(sandbox, name):
    return sandbox.remotes / OWNER / f"{name}.git"


def manifest_text(name, version):
    return json.dumps({"name": name, "version": version, "description": "Example plugin"}, indent=2) + "\n"


def manifests(name, version, nested_version=None):
    return {
        "plugin.json": manifest_text(name, version),
        ".claude-plugin/plugin.json": manifest_text(name, nested_version or version),
    }


def write_files(checkout, files):
    for relative, content in files.items():
        path = checkout / relative
        if content is None:
            path.unlink(missing_ok=True)
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")


def commit_all(sandbox, checkout, message, extra_env=None):
    git(sandbox, checkout, "add", "-A")
    git(sandbox, checkout, "commit", "-q", "-m", message, extra_env=extra_env)
    return git(sandbox, checkout, "rev-parse", "HEAD")


def fail_git_while(sandbox, flag, words):
    """Make the git on the sandbox's PATH fail every command holding these words while the flag file exists.

    The helpers here run the real git, so they keep working.
    """
    write_executable(sandbox.bin / "git", f"""#!/bin/sh
if [ -e {shlex.quote(str(flag))} ]; then
    case " $* " in
        *" {words} "*) echo "fatal: refused for the test" >&2; exit 128 ;;
    esac
fi
exec {shlex.quote(REAL_GIT)} "$@"
""")


def slow_ref_changes(sandbox):
    """Make the git on the sandbox's PATH wait STUB_GIT_DELAY seconds, when that is set, after each command that can
    change refs, so a load that runs at the same time meets every intermediate state."""
    write_executable(sandbox.bin / "git", f"""#!/bin/sh
{shlex.quote(REAL_GIT)} "$@"
code=$?
if [ -n "$STUB_GIT_DELAY" ]; then
    case " $* " in
        *" fetch "*|*" update-ref "*) {shlex.quote(shutil.which("sleep"))} "$STUB_GIT_DELAY" ;;
    esac
fi
exit $code
""")


def create_origin(sandbox, name):
    bare = bare_path(sandbox, name)
    bare.parent.mkdir(parents=True, exist_ok=True)
    git(sandbox, sandbox.root, "init", "-q", "--bare", "-b", "main", str(bare))
    return bare


def serve_github_from(sandbox, checkout, base=None):
    """Make this checkout's own configuration send https://github.com/ to the local bare repositories.

    The global configuration has the same rule, but a git command that ignores that file doesn't see it."""
    git(sandbox, checkout, "config", f"url.{base or sandbox.remotes.as_uri() + '/'}.insteadOf", "https://github.com/")


def create_checkout(sandbox, name, files, parent="work", extra_env=None):
    """Create an origin and a checkout of it whose first commit on main holds the given files."""
    create_origin(sandbox, name)
    checkout = sandbox.root / parent / name
    checkout.mkdir(parents=True)
    git(sandbox, checkout, "init", "-q", "-b", "main")
    write_files(checkout, files)
    commit_all(sandbox, checkout, "Initial commit", extra_env=extra_env)
    serve_github_from(sandbox, checkout)
    git(sandbox, checkout, "remote", "add", "origin", ssh_url(name))
    git(sandbox, checkout, "push", "-q", "-u", "origin", "main")
    return checkout


def create_plugin_repo(sandbox, name="widget-plugin", version="1.2.3", extra_files=None):
    files = {
        **manifests(name, version),
        "README.md": "# Widget\n\nFirst line.\nSecond line.\n",
        "tests/test_ok.py": PASSING_TEST,
        **BASE_TEXTS,
        **(extra_files or {}),
    }
    return create_checkout(sandbox, name, files)


def create_branch(sandbox, checkout, branch, files, message="Improve the guidance", extra_env=None):
    """Commit the given files on a new branch off origin/main, leaving main checked out.

    In an agent clone, that branch alone is then imported into the user repo's quarantine refs. A real run's
    clone is fresh, so branches an earlier test step already shipped must not come back with it.
    """
    git(sandbox, checkout, "switch", "-q", "-c", branch, "origin/main")
    write_files(checkout, files)
    sha = commit_all(sandbox, checkout, message, extra_env)
    git(sandbox, checkout, "switch", "-q", "main")
    import_if_agent_clone(sandbox, checkout, branch)
    return sha


def add_branch_commit(sandbox, checkout, branch, files, message="Follow-up change"):
    """Commit the given files on top of an existing branch, leaving main checked out."""
    git(sandbox, checkout, "switch", "-q", branch)
    write_files(checkout, files)
    sha = commit_all(sandbox, checkout, message)
    git(sandbox, checkout, "switch", "-q", "main")
    import_if_agent_clone(sandbox, checkout, branch)
    return sha


QUARANTINE = "refs/improvement-loop/quarantine"
INCOMING = "refs/improvement-loop/incoming"


def clone_path(sandbox, name):
    """Where tests stand in for an agent's run clone (A50); outside the state directory."""
    return sandbox.root / "agent-clones" / name


def user_repo_path(sandbox, name):
    return sandbox.root / "work" / name


def create_clone(sandbox, name):
    """Clone a plugin origin the way a worker run does, so tests can make branches as the agent would."""
    clone = clone_path(sandbox, name)
    clone.parent.mkdir(parents=True, exist_ok=True)
    git(sandbox, sandbox.root, "clone", "-q", ssh_url(name), str(clone))
    return clone


def quarantine_ref(name, branch):
    """The user-repo ref that holds an agent branch auto-improve/<suffix> (A50)."""
    return f"{QUARANTINE}/{name}/{branch.removeprefix('auto-improve/')}"


def import_quarantine(sandbox, name):
    """Do the worker's post-run import: copy the clone's auto-improve/* branches into quarantine refs."""
    repo = user_repo_path(sandbox, name)
    git(sandbox, repo, "fetch", "-q", "--no-tags", str(clone_path(sandbox, name)),
        f"+refs/heads/auto-improve/*:{QUARANTINE}/{name}/*")


def import_if_agent_clone(sandbox, checkout, branch):
    name = checkout.name
    if checkout.parent != clone_path(sandbox, name).parent or not user_repo_path(sandbox, name).exists():
        return
    if branch.startswith("auto-improve/"):
        git(sandbox, user_repo_path(sandbox, name), "fetch", "-q", "--no-tags", str(checkout),
            f"+refs/heads/{branch}:{quarantine_ref(name, branch)}")


def set_quarantine_ref(sandbox, name, branch, sha):
    """Point a branch's quarantine ref at a commit the user repo already has, as a user or a 0.2.81 worker could."""
    git(sandbox, user_repo_path(sandbox, name), "update-ref", quarantine_ref(name, branch), sha)


def delete_quarantine_ref(sandbox, name, branch):
    git(sandbox, user_repo_path(sandbox, name), "update-ref", "-d", quarantine_ref(name, branch))


def refs_under(sandbox, name, prefix):
    """Every ref of the user repo under a prefix, with its sha. Only a newline ends a name, which may hold U+2028."""
    listing = git(sandbox, user_repo_path(sandbox, name), "for-each-ref", "--format=%(refname) %(objectname)", prefix)
    return dict(line.split(" ", 1) for line in listing.split("\n") if line)


def quarantine_sha(sandbox, name, branch):
    return ref_sha(sandbox, user_repo_path(sandbox, name), quarantine_ref(name, branch))


def ref_sha(sandbox, checkout, ref):
    result = subprocess.run(
        [REAL_GIT, "rev-parse", "--verify", "--quiet", ref],
        cwd=checkout, env=sandbox.env(), capture_output=True, text=True, timeout=60, check=False,
    )
    return result.stdout.strip() or None


def published_file(sandbox):
    return sandbox.state / "published.json"


def read_published(sandbox):
    path = published_file(sandbox)
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def write_published_entry(sandbox, repo, branch, sha, pending=False):
    entries = read_published(sandbox)
    entry = {"repo": str(repo), "branch": branch, "pushed_sha": sha}
    if pending:
        entry["pending"] = True
    entries[f"{repo.name}/{branch}"] = entry
    published_file(sandbox).parent.mkdir(parents=True, exist_ok=True)
    published_file(sandbox).write_text(json.dumps(entries), encoding="utf-8")


def publish_branch(sandbox, repo, branch, record=True, pending=False):
    """Do what an earlier ship did: push the quarantined commit to the branch by its id and record it. That leaves no
    local branch in the user repo."""
    sha = quarantine_sha(sandbox, repo.name, branch)
    git(sandbox, repo, "push", "-q", "origin", f"{sha}:refs/heads/{branch}")
    if record:
        write_published_entry(sandbox, repo, branch, sha, pending)
    return sha


def create_branch_without_origin(sandbox, checkout, branch):
    """Commit on a new branch off the local main, for a checkout that has no origin."""
    git(sandbox, checkout, "switch", "-q", "-c", branch)
    write_files(checkout, {"CHANGE.md": "local change\n"})
    sha = commit_all(sandbox, checkout, "Local change")
    git(sandbox, checkout, "switch", "-q", "main")
    return sha


SUBMODULE_PATH = "lib"
ALLOW_FILE = ("-c", "protocol.file.allow=always")


def commit_to_submodule_host(sandbox, text):
    """Add a commit to the submodule's own host and return its sha. No checkout has it until something fetches it."""
    clone = sandbox.root / "elsewhere" / "lib-clone"
    write_files(clone, {"lib.txt": text})
    sha = commit_all(sandbox, clone, "Change the library")
    git(sandbox, clone, "push", "-q", "origin", "main")
    return sha


def add_submodule(sandbox, checkout):
    """Commit and push a populated submodule whose remote is a local repository outside the stub GitHub.

    Return the file that gets a line whenever git reads from that remote through the populated submodule."""
    host = sandbox.root / "elsewhere" / "lib.git"
    if not host.exists():
        git(sandbox, sandbox.root, "init", "-q", "--bare", "-b", "main", str(host))
        clone = sandbox.root / "elsewhere" / "lib-clone"
        git(sandbox, sandbox.root, "clone", "-q", str(host), str(clone))
        git(sandbox, clone, "switch", "-q", "-C", "main")
        commit_to_submodule_host(sandbox, "first\n")
    # `git submodule` is a shell script, which needs programs the sandbox's own PATH leaves out.
    git(sandbox, checkout, *ALLOW_FILE, "submodule", "--quiet", "add", str(host), SUBMODULE_PATH,
        extra_env={"PATH": os.environ["PATH"]})
    commit_all(sandbox, checkout, "Add the library")
    git(sandbox, checkout, "push", "-q", "origin", "main")
    populated = checkout / SUBMODULE_PATH
    for directory in (checkout, populated):
        git(sandbox, directory, "config", "protocol.file.allow", "always")
    contacts = sandbox.root / f"{checkout.name}.submodule-contacts"
    git(sandbox, populated, "config", "remote.origin.uploadpack", recording_upload_pack(sandbox, contacts))
    return contacts


def recording_upload_pack(sandbox, contacts):
    """A program for `remote.<name>.uploadpack` that adds a line to `contacts` and then serves the fetch."""
    program = contacts.with_suffix(".upload-pack")
    write_executable(program, f"#!/bin/sh\necho contacted >> {shlex.quote(str(contacts))}\n"
                              f'exec {shlex.quote(REAL_GIT)} upload-pack "$@"\n')
    return str(program)


def move_gitlink(sandbox, checkout, sha):
    """Point the submodule's entry in the index at a commit, which this checkout doesn't need to have."""
    git(sandbox, checkout, "update-index", "--cacheinfo", f"160000,{sha},{SUBMODULE_PATH}")


def push_upstream_gitlink(sandbox, name, sha):
    """Advance the origin's main by a commit that only moves the submodule to another commit."""
    clone = Path(tempfile.mkdtemp(prefix=f"{name}-", dir=sandbox.root)) / name
    git(sandbox, sandbox.root, "clone", "-q", ssh_url(name), str(clone))
    move_gitlink(sandbox, clone, sha)
    git(sandbox, clone, "commit", "-q", "-m", "Move the library")
    git(sandbox, clone, "push", "-q", "origin", "HEAD:main")
    return git(sandbox, clone, "rev-parse", "HEAD")


def has_commit(sandbox, checkout, sha):
    result = subprocess.run(
        [REAL_GIT, "cat-file", "-e", f"{sha}^{{commit}}"], cwd=checkout,
        env=sandbox.env(GIT_NO_LAZY_FETCH="1"), capture_output=True, text=True, timeout=60, check=False,
    )
    return result.returncode == 0


def push_upstream_commit(sandbox, name, files, message="Upstream change"):
    """Advance the origin's main from a separate clone, leaving the sandbox checkout behind it."""
    return push_upstream_change(sandbox, name, lambda clone: write_files(clone, files), message)


def push_upstream_change(sandbox, name, make, message="Upstream change"):
    """Advance the origin's main like push_upstream_commit, by whatever make(clone) leaves in the clone."""
    clones = sandbox.root / "upstream-clones"
    clones.mkdir(exist_ok=True)
    clone = Path(tempfile.mkdtemp(prefix=f"{name}-", dir=clones)) / name
    git(sandbox, sandbox.root, "clone", "-q", ssh_url(name), str(clone))
    make(clone)
    sha = commit_all(sandbox, clone, message)
    git(sandbox, clone, "push", "-q", "origin", "HEAD:main")
    return sha


def marketplace_document(entries):
    return {"name": MARKETPLACE_NAME, "owner": {"name": "Example"}, "plugins": entries}


def marketplace_entry(name, url, sha="0" * 40):
    return {"name": name, "description": "Example", "source": {"source": "url", "url": url, "sha": sha}}


def create_marketplace(sandbox, entries, parent="work"):
    text = json.dumps(marketplace_document(entries), indent=2) + "\n"
    return create_checkout(sandbox, MARKETPLACE_NAME, {".claude-plugin/marketplace.json": text}, parent)


def origin_file(sandbox, name, path, ref="main"):
    return git(sandbox, sandbox.root, "--git-dir", str(bare_path(sandbox, name)), "show", f"{ref}:{path}")


def record_pushes(sandbox, name, log):
    """Append "<name> <ref> <new sha>" to the log for every ref update the origin accepts."""
    hook = bare_path(sandbox, name) / "hooks" / "post-receive"
    hook.write_text(f'#!/bin/sh\nwhile read old new ref; do echo "{name} $ref $new" >> "{log}"; done\n')
    hook.chmod(0o755)


def reject_pushes_while(sandbox, name, flag):
    """Make the origin refuse every push while the flag file exists."""
    hook = bare_path(sandbox, name) / "hooks" / "pre-receive"
    hook.write_text(f'#!/bin/sh\nif [ -e "{flag}" ]; then echo "push refused for the test" >&2; exit 1; fi\n')
    hook.chmod(0o755)


def origin_blob(sandbox, name, path, ref="main"):
    """Return a file from the origin exactly as committed, whitespace included."""
    result = subprocess.run(
        [REAL_GIT, "--git-dir", str(bare_path(sandbox, name)), "cat-file", "-p", f"{ref}:{path}"],
        env=sandbox.env(), capture_output=True, text=True, timeout=60, check=True,
    )
    return result.stdout


def origin_ref(sandbox, name, ref):
    result = subprocess.run(
        [REAL_GIT, "--git-dir", str(bare_path(sandbox, name)), "rev-parse", "--verify", "--quiet", ref],
        env=sandbox.env(), capture_output=True, text=True, timeout=60, check=False,
    )
    return result.stdout.strip() or None


def local_refs(sandbox, checkout):
    return git(sandbox, checkout, "for-each-ref", "--format=%(refname) %(objectname)")


def branch_sha(sandbox, checkout, branch):
    result = subprocess.run(
        [REAL_GIT, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}"],
        cwd=checkout, env=sandbox.env(), capture_output=True, text=True, timeout=60, check=False,
    )
    return result.stdout.strip() or None


def worktree_paths(sandbox, checkout):
    lines = git(sandbox, checkout, "worktree", "list", "--porcelain").splitlines()
    return [Path(line.removeprefix("worktree ")).resolve() for line in lines if line.startswith("worktree ")]


def merge_on_host(sandbox, name, url=None):
    """What the user does on GitHub with the gh stub's pull request (the only one, or the one at `url`): squash it onto
    its base and mark it merged. Return the merge commit. It calls no gh, so the log holds the loop's calls alone."""
    (pr,) = [each for each in sandbox.prs() if url in (None, each["url"])]
    bare = str(bare_path(sandbox, name))
    at = lambda *arguments: git(sandbox, sandbox.root, "--git-dir", bare, *arguments)  # noqa: E731
    base = pr.get("base") or "main"
    tree = at("rev-parse", f"{pr['headRefOid']}^{{tree}}")
    commit = at("commit-tree", tree, "-p", f"refs/heads/{base}", "-m", "Squash")
    at("update-ref", f"refs/heads/{base}", commit)
    sandbox.settle_pr(pr["url"], "MERGED", commit)
    return commit
