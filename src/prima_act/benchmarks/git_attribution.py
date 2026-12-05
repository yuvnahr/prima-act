"""Apply explicit co-author trailers and audit commits before publication."""

import argparse
from pathlib import Path
import re
import subprocess


def git(root, *args, message=None):
    return subprocess.run(["git", *args], cwd=root, input=message, capture_output=True,
                          check=True, encoding="utf-8").stdout


def coauthors(path):
    lines = Path(path).read_text(encoding="utf-8").splitlines()
    if (not lines or len(set(lines)) != len(lines) or any(not re.fullmatch(
            r"Co-authored-by: [^<>\x00-\x1f]+ <[^<>\s@]+@[^<>\s@]+>", line) for line in lines)):
        raise ValueError("invalid co-author manifest")
    return tuple(lines)


def verify_message(root, message, expected):
    if not expected:
        return
    parsed = tuple(line for line in git(root, "interpret-trailers", "--parse", message=message).splitlines()
                   if line.partition(":")[0].lower() == "co-authored-by")
    lines = message.rstrip("\n").splitlines()
    if (parsed != expected or len(lines) <= len(expected) or tuple(lines[-len(expected):]) != expected
            or lines[-len(expected) - 1] != ""):
        raise ValueError("commit must end with the exact configured co-author trailer block")


def commit_message(root, body, expected):
    message = body.rstrip() + "\n"
    if expected:
        message += "\n" + "\n".join(expected) + "\n"
    verify_message(root, message, expected)
    return message


def audit_commit(root, revision, expected):
    verify_message(root, git(root, "show", "-s", "--format=%B", revision), expected)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--manifest", type=Path, required=True)
    command = parser.add_mutually_exclusive_group(required=True)
    command.add_argument("--commit", help="commit the staged files with this message")
    command.add_argument("--audit", help="audit each commit in this range")
    args = parser.parse_args()
    expected = coauthors(args.manifest)
    if args.commit:
        message = commit_message(args.root, args.commit, expected)
        print(git(args.root, "commit", "--cleanup=verbatim", "--file=-", message=message), end="")
        audit_commit(args.root, "HEAD", expected)
    else:
        revisions = git(args.root, "rev-list", "--reverse", args.audit).splitlines()
        if not revisions:
            parser.error("audit range is empty")
        for revision in revisions:
            audit_commit(args.root, revision, expected)
        print(f"Verified {len(revisions)} commits")


if __name__ == "__main__":
    main()
