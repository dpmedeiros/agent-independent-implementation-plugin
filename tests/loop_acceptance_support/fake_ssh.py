"""Stand-in for ssh that serves github.com remotes from local bare repositories.

Git runs it through GIT_SSH_COMMAND with GIT_SSH_VARIANT=simple, so the last argument is the remote
command, such as "git-upload-pack 'acme/widget-plugin.git'". The repository path is mapped under
FAKE_SSH_ROOT and the matching git subcommand runs locally.
"""

import os
from pathlib import Path
import shlex
import sys


def local_command(remote_command, root, git):
    program, repository = shlex.split(remote_command)
    subcommand = program.removeprefix("git-")
    return [git, subcommand, str(Path(root) / repository.lstrip("/"))]


command = local_command(sys.argv[-1], os.environ["FAKE_SSH_ROOT"], os.environ["FAKE_SSH_GIT"])
os.execv(command[0], command)
