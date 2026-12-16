"""Owner-side Google Cloud setup and harmless identity checks. Never creates compute."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from uuid import uuid4

ROLES = ("A", "B", "verifier")
DRIVE = "https://www.googleapis.com/drive/v3/files"
STORAGE = "https://storage.googleapis.com"
SCOPES = ["https://www.googleapis.com/auth/" + s for s in ("drive.readonly", "devstorage.read_write")]


def check(condition, reason):
    if not condition:
        raise ValueError(reason)


def layout(project, tag):
    check(re.fullmatch("[a-z][a-z0-9-]{4,28}[a-z0-9]", project), "use the exact Google project ID")
    check(re.fullmatch("[a-z0-9]{8,12}", tag), "use a fresh 8-12 character lowercase alphanumeric release tag")
    emails = {r: f"prima-{tag}-{r.lower()}@{project}.iam.gserviceaccount.com" for r in ROLES}
    buckets = {kind + side: f"{project}-pa-{tag}-{kind}-{side.lower()}"
               for kind in ("ready", "return") for side in "AB"}
    return emails, buckets


def grants(role, target):
    if role == target[-1]:
        return {"objectViewer", "objectCreator"}
    if (role == "verifier") == target.startswith("return"):
        return {"objectViewer"}
    return set()


def provision(project, tag, region, apply):
    emails, buckets = layout(project, tag)
    check(re.fullmatch("[a-z]+-[a-z]+[0-9]", region), "specify one approved region")

    def run(*args):
        cmd = ["gcloud", *args, "--project=" + project]
        if apply:
            subprocess.run(cmd, check=True)
        else:
            print(" ".join(cmd))

    run("services", "enable", "iam.googleapis.com", "iamcredentials.googleapis.com",
        "drive.googleapis.com", "storage.googleapis.com")
    for email in emails.values():
        run("iam", "service-accounts", "create", email.split("@")[0])
    for target, bucket in buckets.items():
        run("storage", "buckets", "create", "gs://" + bucket, "--location=" + region,
            "--uniform-bucket-level-access", "--public-access-prevention")
        for role, email in emails.items():
            for grant in sorted(grants(role, target)):
                run("storage", "buckets", "add-iam-policy-binding", "gs://" + bucket,
                    "--member=serviceAccount:" + email, "--role=roles/storage." + grant)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def request(url, token, data=None):
    opener = build_opener(ProxyHandler({}), NoRedirect())
    headers = {"Authorization": "Bearer " + token, "Content-Type": "application/json"}
    with opener.open(Request(url, data=data, headers=headers), timeout=30) as response:
        raw = response.read(65537)
    check(len(raw) <= 65536, "oversized probe response")
    return raw


def tokens(emails):
    owner = subprocess.check_output(["gcloud", "auth", "print-access-token"], text=True).strip()
    result = {}
    for role, email in emails.items():
        url = "https://iamcredentials.googleapis.com/v1/projects/-/serviceAccounts/" + email + ":generateAccessToken"
        raw = request(url, owner, json.dumps({"scope": SCOPES, "lifetime": "600s"}).encode())
        result[role] = json.loads(raw)["accessToken"]
    return result


def probe(project, tag, folders):
    emails, buckets = layout(project, tag)
    check(set(folders) == set(ROLES) | {"steward"} and len(set(folders.values())) == 4
          and all(re.fullmatch("[a-zA-Z0-9_-]{10,256}", f) for f in folders.values()), "four distinct folder IDs required")
    credentials = tokens(emails)
    for role, token in credentials.items():
        for target, folder in folders.items():
            try:
                url = DRIVE + "/" + folder + "?fields=id,mimeType,trashed,capabilities(canEdit,canAddChildren)"
                info = json.loads(request(url, token))
            except HTTPError as error:
                if target != role and error.code == 404:
                    continue
                raise
            check(target == role and info["id"] == folder and not info["trashed"]
                  and info["mimeType"] == "application/vnd.google-apps.folder"
                  and info["capabilities"]["canEdit"] is False and info["capabilities"]["canAddChildren"] is False,
                  f"Drive isolation failed for {role} on {target}")
        body = ("PRIMA-ACT read probe " + role + "\n").encode()
        key = sha256(body).hexdigest()
        query = urlencode(dict(q=f"'{folders[role]}' in parents and name = '{key}' and trashed = false",
                               fields="files(id,parents),nextPageToken,incompleteSearch", pageSize=2))
        page = json.loads(request(DRIVE + "?" + query, token))
        check(not page.get("nextPageToken") and not page.get("incompleteSearch")
              and len(page["files"]) == 1, "missing or ambiguous Drive probe")
        row = page["files"][0]
        check(row["parents"] == [folders[role]] and re.fullmatch("[a-zA-Z0-9_-]+", row["id"]), "wrong probe folder")
        check(request(DRIVE + "/" + row["id"] + "?alt=media", token) == body, "Drive probe bytes differ")
        print(role, "Drive isolation and download verified")

    key = "probe-" + uuid4().hex
    for target, bucket in buckets.items():
        path = "/storage/v1/b/" + bucket
        payload = json.dumps({"test": key, "purpose": target}).encode()
        post = STORAGE + "/upload" + path + "/o?uploadType=media&ifGenerationMatch=0&name=" + key
        request(post, credentials[target[-1]], payload)
        for role, token in credentials.items():
            expected = grants(role, target)
            try:
                actual = request(STORAGE + path + "/o/" + key + "?alt=media", token)
            except HTTPError as error:
                if error.code != 403 or expected:
                    raise
            else:
                check(expected and actual == payload, f"unexpected read on {target} by {role}")
            permissions = ["storage.objects." + name for name in ("create", "delete", "update", "setIamPolicy")]
            url = STORAGE + path + "/iam/testPermissions?" + urlencode({"permissions": permissions}, doseq=True)
            allowed = set(json.loads(request(url, token)).get("permissions", []))
            check(allowed == ({"storage.objects.create"} if role == target[-1] else set()),
                  f"unexpected writes on {target} by {role}")
        print(target, "GCS exchange verified")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project")
    parser.add_argument("tag")
    parser.add_argument("region")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--create", action="store_true")
    mode.add_argument("--probe", type=Path, help="private JSON map of A, B, verifier and steward folder IDs")
    args = parser.parse_args()
    if args.probe:
        probe(args.project, args.tag, json.loads(args.probe.read_bytes()))
    else:
        provision(args.project, args.tag, args.region, args.create)


if __name__ == "__main__":
    main()
