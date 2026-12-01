"""Select exact prior test results for the isolated two-stage CI experiment."""

import hashlib
import io
import json
import os
import subprocess
import sys
import zipfile
from pathlib import Path

WORKFLOW = "6383-fork-receipts.yml"
TARGET = "main"
LAB_HEAD = "lab/6383-ci-receipts-pr"
TITLE = "Lab: two-stage CI receipt handoff"
CONTRACTS = {
    "core": "ci_receipt_fixtures/router_test.go",
    "cli-unit": "ci_receipt_fixtures/test_cli.py",
}
JOB_NAMES = {"core": "Router Contracts", "cli-unit": "CLI Unit Tests"}
MAX_BYTES = 1024 * 1024


def plan_reuse(plan: dict, handoff: dict | None) -> list[str]:
    if (
        not isinstance(handoff, dict)
        or handoff.get("identity") != plan["identity"]
        or handoff.get("from_attempt") != plan["attempt"] - 1
        or handoff.get("to_attempt") != plan["attempt"]
        or not isinstance(handoff.get("receipts"), list)
    ):
        return []

    reused = []
    for contract, digest in sorted(plan["contracts"].items()):
        matches = [
            receipt for receipt in handoff["receipts"]
            if isinstance(receipt, dict) and receipt.get("contract") == contract
        ]
        if matches == [{
            "identity": plan["identity"],
            "attempt": plan["attempt"] - 1,
            "contract": contract,
            "digest": digest,
            "result": "success",
        }]:
            reused.append(contract)
    return reused

def gate_verdict(reused, core, cli, heavy):
    for contract, outcome in (("core", core), ("cli-unit", cli)):
        expected = "skipped" if contract in reused else "success"
        if outcome != expected:
            return "failure"
    if heavy == "skipped":
        return "waiting"
    return "success" if heavy == "success" else "failure"


def api(path, *, method="GET", raw=False):
    repo = os.environ["GITHUB_REPOSITORY"]
    result = subprocess.run(
        ["gh", "api", "--method", method, f"repos/{repo}/{path}"],
        capture_output=True, check=True, timeout=30,
    )
    return result.stdout if raw else json.loads(result.stdout or b"null")


def artifact(name, run):
    records = api(f"actions/runs/{run}/artifacts?name={name}")["artifacts"]
    records = [
        record for record in records
        if record["name"] == name and not record["expired"]
        and record["workflow_run"]["id"] == run
    ]
    if len(records) != 1 or not 0 < records[0]["size_in_bytes"] <= MAX_BYTES:
        return None
    data = api(f"actions/artifacts/{records[0]['id']}/zip", raw=True)
    if len(data) > MAX_BYTES:
        return None
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        entries = archive.infolist()
        if (
            len(entries) != 1 or entries[0].filename != "data.json"
            or entries[0].file_size > MAX_BYTES
        ):
            return None
        return json.loads(archive.read(entries[0]))


def emit(name, data):
    path = Path("out", name, "data.json")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, sort_keys=True), encoding="utf-8")


def output(**values):
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as stream:
        for name, value in values.items():
            stream.write(f"{name}={value}\n")


def action_event():
    return json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text(encoding="utf-8"))


def current_plan():
    pr = action_event()["pull_request"]
    repo = os.environ["GITHUB_REPOSITORY"]
    assert pr["base"]["repo"]["full_name"] == repo
    assert pr["base"]["ref"] == TARGET and pr["title"] == TITLE
    assert pr["head"]["repo"]["full_name"] == repo and pr["head"]["ref"] == LAB_HEAD
    return {
        "identity": {
            "repository": repo,
            "pr": pr["number"],
            "head": pr["head"]["sha"],
            "base": pr["base"]["sha"],
            "source": os.environ["GITHUB_SHA"],
            "run": int(os.environ["GITHUB_RUN_ID"]),
        },
        "attempt": int(os.environ["GITHUB_RUN_ATTEMPT"]),
        "contracts": {
            contract: hashlib.sha256(Path(path).read_bytes()).hexdigest()
            for contract, path in CONTRACTS.items()
        },
    }


def requested_attempt(pr):
    assert pr["base"]["ref"] == TARGET and pr["title"] == TITLE
    assert pr["head"]["repo"]["full_name"] == os.environ["GITHUB_REPOSITORY"]
    assert pr["head"]["ref"] == LAB_HEAD
    records = api(
        f"actions/workflows/{WORKFLOW}/runs?event=pull_request"
        f"&head_sha={pr['head']['sha']}"
    )["workflow_runs"]
    runs = [
        run for run in records
        if run["head_repository"]["id"] == pr["head"]["repo"]["id"]
        and run["head_branch"] == pr["head"]["ref"]
    ]
    assert len(runs) == 1, "Expected one workflow run for this lab PR head"
    run = runs[0]
    assert run["status"] == "completed", "Previous attempt must finish before approval"
    assert run["run_attempt"] in (1, 2, 3), "All lab approvals have already run"
    return run["id"], run["run_attempt"]


def stage():
    event = action_event()
    assert event["comment"]["user"]["login"] == os.environ["LAB_OWNER"]
    assert event["comment"]["body"].strip() == "/ci run"
    pr = api(f"pulls/{event['issue']['number']}")
    run, attempt = requested_attempt(pr)
    previous = artifact(f"6383-plan-a{attempt}", run)
    identity = previous["identity"]
    assert (identity["pr"], identity["head"], identity["base"], identity["run"]) == (
        pr["number"], pr["head"]["sha"], pr["base"]["sha"], run,
    )
    assert previous["attempt"] == attempt
    next_attempt = attempt + 1
    approval = {
        "identity": identity,
        "from_attempt": attempt,
        "to_attempt": next_attempt,
        "controller_run": int(os.environ["GITHUB_RUN_ID"]),
        "comment": event["comment"]["id"],
    }
    emit("approval", approval)

    receipts = []
    # Attempt 3 has approval and intentionally lacks a handoff artifact.
    if next_attempt != 3:
        try:
            jobs = api(f"actions/runs/{run}/attempts/{attempt}/jobs")["jobs"]
            passed = {job["name"] for job in jobs if job["conclusion"] == "success"}
            receipts = [
                receipt for contract, job_name in JOB_NAMES.items()
                if job_name in passed
                if (receipt := artifact(f"6383-{contract}-a{attempt}", run)) is not None
            ]
        except (KeyError, ValueError, OSError, zipfile.BadZipFile, subprocess.SubprocessError):
            print("Could not copy prior receipts. Authorized checks will run with fresh results.")
        if receipts:
            emit("handoff", {**approval, "receipts": receipts})
    output(run=run, attempt=next_attempt, has_handoff=str(bool(receipts)).lower())


def rerun():
    approval = json.loads(Path("out/approval/data.json").read_text(encoding="utf-8"))
    identity = approval["identity"]
    pr = api(f"pulls/{identity['pr']}")
    assert (pr["head"]["sha"], pr["base"]["sha"]) == (identity["head"], identity["base"])
    assert requested_attempt(pr) == (identity["run"], approval["from_attempt"])
    api(f"actions/runs/{identity['run']}/rerun", method="POST")


def read_approval(plan):
    identity = plan["identity"]
    run, attempt = identity["run"], plan["attempt"]
    name = f"6383-approval-{run}-a{attempt}"
    listed = api(f"actions/artifacts?name={name}")["artifacts"]
    workflow = api(f"actions/workflows/{WORKFLOW}")
    candidates = []
    for controller_id in {
        item["workflow_run"]["id"] for item in listed
        if item["name"] == name and not item["expired"]
    }:
        controller = api(f"actions/runs/{controller_id}")
        if (
            controller["workflow_id"] != workflow["id"]
            or controller["event"] != "issue_comment"
            or controller["head_branch"] != os.environ["LAB_DEFAULT_BRANCH"]
            or controller["head_repository"]["full_name"] != identity["repository"]
            or controller["actor"]["login"] != os.environ["LAB_OWNER"]
        ):
            continue
        approval = artifact(name, controller_id)
        if approval and (
            approval["identity"] == identity
            and approval["from_attempt"] == attempt - 1
            and approval["to_attempt"] == attempt
            and approval["controller_run"] == controller_id
        ):
            candidates.append(approval)
    return candidates[0] if len(candidates) == 1 else None


def plan():
    data = current_plan()
    approval = read_approval(data) if data["attempt"] > 1 else None
    handoff = None
    if approval:
        name = f"6383-handoff-{data['identity']['run']}-a{data['attempt']}"
        try:
            handoff = artifact(name, approval["controller_run"])
            if isinstance(handoff, dict) and any(
                handoff.get(key) != value for key, value in approval.items()
            ):
                handoff = None
        except (KeyError, ValueError, OSError, zipfile.BadZipFile, subprocess.SubprocessError):
            print("Handoff unavailable. Re-running automatic contracts.")
    reused = plan_reuse(data, handoff)
    emit("plan", {**data, "reused": reused})
    print(json.dumps({"attempt": data["attempt"], "approved": bool(approval), "reused": reused}))
    output(
        approved=str(bool(approval)).lower(),
        core=str("core" in reused).lower(),
        cli=str("cli-unit" in reused).lower(),
    )


def receipt(contract):
    data = current_plan()
    emit(contract, {
        "identity": data["identity"], "attempt": data["attempt"], "contract": contract,
        "digest": data["contracts"][contract], "result": "success",
    })


if __name__ == "__main__":
    command, *args = sys.argv[1:]
    if command == "receipt":
        receipt(*args)
    else:
        {"stage": stage, "rerun": rerun, "plan": plan}[command]()
