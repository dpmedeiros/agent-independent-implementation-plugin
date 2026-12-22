# Conocidex hook acceptance checks

Run this suite to verify that a binary built from the [Conocidex branch](https://github.com/dpmedeiros/codex/tree/conocidex) honors the Independent Implementation
plugin's opt-in hooks. Use Python 3.9 or later, Git and permission to bind an ephemeral loopback TCP
port. Pass the installed executable and the Conocidex checkout's `docs/downstream-hook-tests`
directory, which supplies `runtime_fixture.py`.

```sh
python3 -B evals/conocidex/run.py /path/to/conocidex /path/to/conocidex-checkout/docs/downstream-hook-tests
```

The runner uses the plugin package that contains the script. You can run it by absolute path from
another directory, including against an unpacked package. A successful run executes all 11 tests
without skips. Any failure or incomplete run exits nonzero.

The suite exercises profile preparation, hook discovery, native commit approval and patch guide
enforcement through the installed app-server. The local HTTP fixture returns fixed tool calls and
starts the app-server without credentials. Profiles and Git repositories are temporary. The
app-server has full filesystem permissions so the fixed Git commands can write to the temporary
repository's `.git` directory.

The runner's exit status checks can also run without Conocidex or loopback access.

```sh
python3 -B -m unittest discover -s evals/conocidex -p test_runner.py -v
```
