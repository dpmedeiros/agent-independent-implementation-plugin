"""Shell command parsing: turn a Bash command line into the words of each command segment.

This is a general parser. It knows nothing about which commands the hooks care about.
"""
import itertools
import os
import re
import shlex

PREFIX_COMMANDS = frozenset(["sudo", "env", "command"])
ASSIGNMENT_PATTERN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")

OPERATOR_CHARS = ";|&<>\n"
# Private-use code points stand in for quoted operators. They are escapes so the source holds no invisible characters.
HIDDEN_OPERATOR_CHARS = "\ue000\ue001\ue002\ue003\ue004\ue005"
HIDE_OPERATORS = str.maketrans(OPERATOR_CHARS, HIDDEN_OPERATOR_CHARS)
SHOW_OPERATORS = str.maketrans(HIDDEN_OPERATOR_CHARS, OPERATOR_CHARS)
INLINE_WHITESPACE = " \t\r"
SEPARATOR_PATTERN = re.compile(r"[;|&\n]+")
REDIRECTION_PATTERN = re.compile(r"[;|&<>\n]*[<>][;|&<>\n]*")
# The opener is a `<<DELIMITER` operator and the rest of its line. The body ends at a line holding only the delimiter
# (`<<-` also allows leading tabs). A `<<<` here-string is not a heredoc.
HEREDOC_PATTERN = re.compile(
    r"""(?P<opener>(?<!<)<<(?!<)(?P<dash>-)?[ \t]*\\?(?P<quote>['"]?)(?P<delimiter>[^\s;|&()<>'"\\]+)(?P=quote)"""
    r"""[^\n]*\n)(?:[^\n]*\n)*?(?(dash)\t*)(?P=delimiter)\r?(?:\n|\Z)"""
)
# A quoted string or an escaped character is kept. Dropped: a line continuation, a comment (a `#` that starts a word,
# up to the end of the line) and the file descriptor number of a redirection, as in `2>file`.
QUOTED_OR_DROPPED_PATTERN = re.compile(
    r"""(?P<quoted>'[^']*'|"(?:\\.|[^"\\])*"|\\[^\n])|\\\n"""
    r"""|(?<![^\s;|&()<>])(?:#[^\n]*|\d+(?=[<>]))""",
    re.DOTALL,
)


def blank_heredoc_bodies(command):
    """Drop every heredoc body. Each pass drops one body per line, so `cat <<A <<B` needs a second pass for B."""
    blanked = HEREDOC_PATTERN.sub(r"\g<opener>", command)
    if blanked == command:
        return command
    return blank_heredoc_bodies(blanked)


def hidden_operators_in_quoted_text(match):
    """Quoted text with its operator characters hidden, so a quoted `;` is a word. Every other match becomes empty."""
    return (match.group("quoted") or "").translate(HIDE_OPERATORS)


def plain_shell_text(command):
    """The command without what `shlex` cannot see through (heredoc bodies, comments, line continuations)."""
    return QUOTED_OR_DROPPED_PATTERN.sub(hidden_operators_in_quoted_text, blank_heredoc_bodies(command))


def shell_tokens(command):
    """The words (quotes removed) and operators of `command`, in order. Raises ValueError for an unterminated quote."""
    lexer = shlex.shlex(plain_shell_text(command), posix=True, punctuation_chars=OPERATOR_CHARS)
    lexer.whitespace = INLINE_WHITESPACE
    lexer.whitespace_split = True
    lexer.commenters = ""
    return list(lexer)


def drop_redirections(tokens):
    """The tokens without redirection operators (`>`, `<<`, `&>`, the `>&` of `2>&1`) and the word each one names."""
    remaining = iter(tokens)
    for token in remaining:
        if REDIRECTION_PATTERN.fullmatch(token):
            next(remaining, None)
        else:
            yield token


def show_operators(words):
    """The words with the operator characters that `hidden_operators_in_quoted_text` hid put back."""
    return [word.translate(SHOW_OPERATORS) for word in words]


def is_separator(token):
    return SEPARATOR_PATTERN.fullmatch(token) is not None


def is_prefix_word(word):
    return os.path.basename(word) in PREFIX_COMMANDS or ASSIGNMENT_PATTERN.match(word) is not None


def command_words(words):
    """Drop leading `sudo`, `env`, `command` and `VAR=value` words, then reduce the command word to its basename."""
    rest = list(itertools.dropwhile(is_prefix_word, words))
    if not rest:
        return []
    return [os.path.basename(rest[0])] + rest[1:]


def bash_segments(command):
    """The words of each command segment, split on `;`, `|`, `&`, `&&`, `||` and newlines outside quotes.

    Redirections, comments, heredoc bodies and line continuations add no words. Raises ValueError for an unterminated
    quote. Known gap, not handled: a command inside `bash -c "..."` or `$(...)` is not a segment of its own.
    """
    tokens = drop_redirections(shell_tokens(command))
    runs = itertools.groupby(tokens, key=is_separator)
    segments = [command_words(run) for separates, run in runs if not separates]
    return [show_operators(segment) for segment in segments if segment]
