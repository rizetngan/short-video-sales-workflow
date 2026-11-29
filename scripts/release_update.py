# Copyright (c) 2026 Rizet Ngan
# SPDX-License-Identifier: MPL-2.0
"""Check and safely fast-forward an official Git working copy. No local data is uploaded."""
import argparse
import json
import os
import re
import subprocess
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPO = "rizetngan/short-video-sales-workflow"
CURRENT = "5.3.0"
REMOTE = "https://github.com/" + REPO + ".git"
RELEASES = "https://github.com/" + REPO + "/releases"
VERSION = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)$")
ALLOWED_ROOT = {'workflow_spec.json', 'requirements-bgm-cpu.txt', 'README.zh-CN.md', '.gitattributes', 'RELEASE_NOTES.md', 'SECURITY.md', 'LICENSE', 'requirements-sensevoice.txt', 'requirements-sensevoice-gpu.lock.txt', 'THIRD_PARTY_NOTICES.md', 'requirements-bgm-gpu.txt', 'requirements-bgm-gpu.lock.txt', 'RECOVERY_RUNBOOK.md', 'requirements-core.txt', '.gitignore', 'CONTRIBUTING.md', 'CONTENT-LICENSE', 'README.md', 'AGENTS.md', 'requirements-sensevoice-cpu.lock.txt', 'requirements-sensevoice-gpu.txt', 'requirements-sensevoice-cpu.txt', 'requirements-bgm-cpu.lock.txt', 'WORKFLOW.md', 'ONBOARDING.md', 'requirements-core.lock.txt', 'CHANGELOG.md', 'TODO.md'}
ALLOWED_PREFIXES = ('scripts/', 'skills/', 'docs/', 'templates/', 'tests/', '.github/workflows/', 'config/copy-rules.example.json')
PROTECTED_PREFIXES = ('projects/', 'workspaces/', 'outputs/', 'portable/', 'wheelhouse/', 'config/copy-rules.json')

def version(value):
    match = VERSION.fullmatch(value)
    return tuple(map(int, match.groups())) if match else None

def allowed(path):
    return (not any(path.startswith(p) for p in PROTECTED_PREFIXES)
            and (path in ALLOWED_ROOT or any(path.startswith(p) for p in ALLOWED_PREFIXES)))

def git(*args, check=True):
    result = subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True,
                            env=dict(os.environ, GIT_TERMINAL_PROMPT="0"), timeout=120)
    if check and result.returncode:
        raise RuntimeError("Git operation failed: " + args[0] + ". No forced overwrite was attempted.")
    return result

def release():
    request = urllib.request.Request("https://api.github.com/repos/" + REPO + "/releases/latest",
                                     headers={"User-Agent":"RizetNgan-Workflow-Updater","Accept":"application/vnd.github+json"})
    with urllib.request.urlopen(request, timeout=5) as response:
        item = json.load(response)
    tag = item.get("tag_name", "")
    if item.get("draft") or item.get("prerelease") or not version(tag):
        raise RuntimeError("No stable release.")
    return tag

def check():
    try:
        tag = release()
        return {"status":"available" if version(tag)>version(CURRENT) else "current",
                "current":CURRENT,"latest":tag,"url":RELEASES+"/tag/"+tag}
    except Exception:
        return {"status":"unavailable","current":CURRENT,"url":RELEASES}

def apply(tag):
    if not version(tag) or not tag.startswith("v") or version(tag)<=version(CURRENT):
        raise RuntimeError("Choose a newer stable version shown by --check.")
    if release()!=tag:
        raise RuntimeError("The latest release changed. Check again before approving.")
    if not (ROOT/".git").exists() or git("rev-parse","--show-toplevel").stdout.decode("utf-8").strip().replace("\\","/").casefold()!=str(ROOT).replace("\\","/").casefold():
        raise RuntimeError("Not an official Git working copy. Download the new release into a separate folder.")
    origin=git("remote","get-url","origin").stdout.decode().strip()
    if origin not in (REMOTE, REMOTE[:-4], "git@github.com:"+REPO+".git", "ssh://git@github.com/"+REPO+".git"):
        raise RuntimeError("This is a fork or custom template. Review upstream changes manually.")
    if git("diff","--quiet",check=False).returncode or git("diff","--cached","--quiet",check=False).returncode:
        raise RuntimeError("Tracked files contain local modifications. Save them separately and review before updating.")
    if git("symbolic-ref","--quiet","HEAD",check=False).returncode:
        raise RuntimeError("Detached checkout: switch to your working branch first.")
    git("fetch","--no-tags","--no-recurse-submodules",REMOTE,"refs/tags/"+tag)
    target=git("rev-parse","FETCH_HEAD^{commit}").stdout.decode().strip()
    if git("merge-base","--is-ancestor","HEAD",target,check=False).returncode:
        raise RuntimeError("Local branch has diverged or is shallow. Review upstream changes manually.")
    changed=git("diff","--no-renames","--name-only","-z","HEAD",target).stdout.decode("utf-8").split("\0")
    if any(not allowed(p) for p in changed if p):
        raise RuntimeError("Release changes protected or unfamiliar paths. Review the release manually.")
    # Do not allow a release to introduce symlinks or gitlinks in the managed tree.
    for line in git("ls-tree","-r","-z",target).stdout.decode("utf-8").split("\0"):
        if line:
            meta, path=line.split("\t",1)
            if path in changed and meta.split()[0] not in ("100644","100755"):
                raise RuntimeError("Unsupported file type in update.")
    if git("diff","--quiet",check=False).returncode or git("diff","--cached","--quiet",check=False).returncode:
        raise RuntimeError("Working copy changed during the check.")
    git("merge","--ff-only","--no-overwrite-ignore",target)
    return {"status":"updated","version":tag,"next":"Restart the agent session and read the new project instructions."}

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--check",action="store_true")
    parser.add_argument("--apply",metavar="TAG",help="Apply only after explicit user confirmation.")
    options=parser.parse_args()
    try:
        result=apply(options.apply) if options.apply else check()
        print(json.dumps(result,ensure_ascii=True))
        return 0
    except Exception as error:
        print(json.dumps({"status":"blocked","reason":str(error),"url":RELEASES},ensure_ascii=True))
        return 1

if __name__=="__main__":
    sys.exit(main())
