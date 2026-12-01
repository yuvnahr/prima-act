"""Verify a sealed run without invoking the native scheduler or trusting its verdicts."""
from pathlib import Path
from string import ascii_uppercase, digits

from .evidence import count, tokenizer
from ._vendor.selector import prompt
from .native import Usage
from .request import IDS, load_plan
from .wire import answer, digest, read_json, require


def read_bundle(path):
    path = Path(path)
    require((path / "manifest.json").is_file(), "unsealed run")
    manifest = read_json((path / "manifest.json").read_bytes())
    require(manifest["schema"] == 1 and manifest["status"] == "complete"
            and manifest["kind"] == "deterministic_smoke_fixture"
            and manifest["publication"] == "release_fresh_strict"
            and manifest["clock"] == "simulated_fixture_ticks", "unsealed or unknown run")
    require(manifest["tokenizer"] == tokenizer()[1], "tokenizer pin differs")
    files = manifest["files"]
    require({p.name for p in path.iterdir()} == {*files, "manifest.json"}, "incorrect bundle file set")
    contents = {}
    for name, sha256 in files.items():
        require(Path(name).name == name and name != "manifest.json", "invalid bundle file name")
        data = (path / name).read_bytes()
        require(digest(data) == sha256, f"checksum mismatch: {name}")
        contents[name] = data
    config = read_json(contents.pop("input.json"))
    require(manifest["fixture"] == config["fixture"], "fixture identity differs")
    return config, contents


def visible_join(question, records, authoritative):
    # Independently parse the tiny fixture grammar from verbatim visible spans.
    words = question.removesuffix("?").split(" ")
    if (len(words) != 7 or words[:6] != ["Which", "profile", "is", "permitted", "for", "service"]
            or not question.endswith("?") or len(words[-1]) != 1 or words[-1] not in ascii_uppercase):
        return "UNKNOWN", []
    for service in records:
        link = service["text"].removesuffix(".").split(" ")
        if (len(link) != 6 or link[:5] != ["🧭", "Service", words[-1], "uses", "tier"]
                or not service["text"].endswith(".") or len(link[-1]) != 1 or link[-1] not in ascii_uppercase):
            continue
        for policy in records:
            rule = policy["text"].removesuffix(".").split(" ")
            verbs = {"permits"} if authoritative else {"permits", "suggests"}
            if (len(rule) == 5 and rule[:3] == ["Café", "Tier", link[-1]] and rule[3] in verbs
                    and policy["text"].endswith(".") and rule[-1].startswith("P") and len(rule[-1]) > 1
                    and all(char in digits for char in rule[-1][1:])):
                return rule[-1], [service, policy]
    return "UNKNOWN", []


def candidate_wires(demand, snapshot, attempt, ranked):
    case = attempt["evidence"]
    sources = case["sources"]
    atoms = case["atoms"]
    pool = [snapshot[i] for i in ranked[:3]]
    require(case["query"] == demand["question"] and sources == [
        dict(source_id=str(row.id), evidence_id=str(row.id), version=str(row.revision), text=row.text)
        for row in pool], "evidence pool differs from captured ranking")
    require(set(case["graph"]) == {str(key) for key in range(len(atoms))}, "invalid evidence graph")
    spans = []
    for key, atom in enumerate(atoms):
        start, end, source = atom["start"], atom["end"], atom["source"]
        require(type(source) is int and 0 <= source < len(pool), "invalid atom source")
        record = pool[source]
        require(atom["key"] == key and type(start) is int and type(end) is int and
                0 <= start < end <= len(record.text), "invalid atom coordinates")
        spans.append(dict(label=f"E{key+1}", source_id=str(record.id), version=str(record.revision),
                          sha256=digest(record.text.encode()), start=start, end=end, text=record.text[start:end]))
    wires = []
    for index, candidate in enumerate(attempt["candidates"]):
        keys = candidate["keys"]
        require(keys == sorted(set(keys)) and all(type(k) is int and 0 <= k < len(spans) and
                set(case["graph"][str(k)]) <= set(keys) for k in keys), "selected evidence lacks closure")
        visible = [spans[k] for k in keys]
        rendered = count(prompt(demand["question"], visible))
        cap = demand["caps"]["prompt_tokens"]
        expected_count = 0 if index == 0 and not visible and rendered > cap else rendered
        require(candidate["tokens"] == expected_count <= cap, "incorrect complete prompt count")
        value, citations = visible_join(demand["question"], visible, False)
        wire = answer(demand["id"], attempt["snapshot"], value, citations)
        require(candidate["wire"].encode() == wire and wire not in wires, "candidate bytes differ from visible spans")
        wires.append(wire)
    return wires


def check_costs(demand, remaining, attempt, snapshot, overrides):
    retrieval = attempt["retrieval"]
    batches = retrieval["batches"]
    paid = []
    for batch in batches:
        start = len(paid)
        length = min(32, 100 - start)
        require(length > 0 and batch["begin"] == start and len(batch["pairs"]) == length,
                "invalid physical batch")
        for i, (corpus_id, logit) in enumerate(batch["pairs"], start):
            require(corpus_id == IDS[i] and logit == overrides.get(corpus_id, 1.0 + (corpus_id % 5) / 10),
                    "incorrect physical pair")
        paid.extend(batch["pairs"])
    ranking = [pair[0] for pair in sorted(paid, key=lambda pair: (-pair[1], pair[0]))[:10]]
    total = len(paid)
    require(retrieval["paid"] == total <= remaining["pairs"] and ranking == retrieval["ranking"]
            and retrieval["pool_complete"] == (total == 100), "incorrect paid ranking")
    target = retrieval["target"]
    require(target in (32, 64, 100), "invalid stage target")
    full100 = demand["policy"] == "full100"
    require(retrieval["threshold"] == (-1 if full100 else 0.30), "wrong declared policy")
    used = dict.fromkeys(Usage.keys, 0) | {"pairs": total}
    if retrieval["incomplete"]:
        require(total < target and total in {32: (0,), 64: (32,), 100: (64, 96)}[target]
                and remaining["pairs"] - total < min(32, target - total)
                and attempt["decision"] == "prefix_incomplete" and "confirmation" not in attempt,
                "incorrect budget-incomplete exit")
        return used, None
    require(total == target and (not full100 or target == 100), "incorrect completed stage")
    wires = candidate_wires(demand, snapshot, attempt, ranking)
    report = attempt["confirmation"]
    charges = report["used"]
    require(charges["work"] == 2 * charges["applications"] + charges["verifications"] + charges["primitives"]
            and charges["primitives"] == len(report["observations"]) and charges["bytes"] >= 0,
            "verifier cost ledger differs from observations")
    groups = 0
    remaining_finals = []
    selected_sha = None
    if report["approved"]:
        require(not report["exhausted"] and 0 <= report["selected"] < len(wires)
                and attempt["decision"] == "approved", "invalid confirmation approval")
        selected_sha = digest(wires[report["selected"]])
        require(selected_sha == attempt["artifact_sha256"], "approval digest differs from selected bytes")
    else:
        reason = "confirmation_budget" if report["exhausted"] else "proposal_exhaustion"
        require(attempt["decision"] == reason and bool(report["reason"]) == report["exhausted"],
                "invalid confirmation failure reason")
    final_suite = ["canonical-identity", "verbatim-citations", "authoritative-join"]
    for observation in report["observations"]:
        key, channel, obligation = observation["candidate"], observation["channel"], observation["obligation"]
        value = read_json(wires[key])
        joined, citations = visible_join(demand["question"], value["citations"], True)
        authoritative = joined != "UNKNOWN" and joined == value["answer"] and citations == value["citations"]
        if channel == "diagnostic":
            require(not remaining_finals and obligation == "public-policy", "invalid diagnostic suite")
            groups += 1
            expected = authoritative
        else:
            require(channel == "final", "invalid verifier channel")
            if not remaining_finals:
                remaining_finals = final_suite.copy()
                final_candidate = key
                groups += 1
            require(key == final_candidate and obligation == remaining_finals.pop(0), "invalid strong final suite")
            expected = authoritative if obligation == "authoritative-join" else (
                obligation == "canonical-identity" or len(value["citations"]) == 2)
        require(observation["passed"] is expected, "public verifier observation differs from evidence")
    require(not remaining_finals and groups == charges["verifications"], "incorrect verifier call count")
    if selected_sha is not None:
        require(report["observations"][-3:] == [
            dict(candidate=report["selected"], channel="final", obligation=obligation, passed=True)
            for obligation in final_suite], "selected artifact has no passing strong final")
    used.update(charges)
    return used, selected_sha


def replay(name, initial, demands, events, logits, data):
    require(data["name"] == name and len(data["attempts"]) == len(demands), "scenario mismatch")
    require(len(data["terminals"]) == len(demands) and len({t["request"] for t in data["terminals"]}) ==
            len(demands), "missing or duplicate terminal key")
    attempts = data["attempts"]
    observed = [[] for _ in demands]
    totals = [dict.fromkeys(("pairs", *Usage.keys), 0) for _ in demands]
    snapshot = initial.copy()
    planned = {event: (record, hook) for event, record, hook in events}
    queue = []
    offered = None
    applied = 0
    time = 0
    active = None
    reached = set()
    required_offers = {event for event, (_, hook) in planned.items() if hook is None}
    encoding_at = None
    closing_time = {0}
    overrides = {2: 12.0, 1: 11.0, 3: 10.0} | logits

    for entry in data["history"]:
        kind = entry["kind"]
        tick = entry["time"]
        require(type(tick) is int and tick >= time, "history clock moved backward")
        require(offered is None or kind == "accepted", "event was offered without acceptance")
        if kind == "offered":
            event = entry["event"]
            require(event in required_offers and event not in queue and tick == (encoding_at or 0),
                    "unexpected event offer")
            required_offers.remove(event)
            offered = event
        elif kind == "accepted":
            require(entry["event"] == offered and offered is not None and
                    tick == time and entry["sequence"] == len(queue) + 1, "incorrect acceptance order")
            queue.append(offered)
            offered = None
        elif kind == "applied":
            require(not required_offers and active is None and applied < len(queue)
                    and tick == time + 1 and entry["sequence"] == applied + 1
                    and queue[applied] == entry["event"], "incorrect applied frontier")
            record, _ = planned[entry["event"]]
            require(record.revision > snapshot[record.id].revision, "applied revision did not increase")
            snapshot[record.id] = record
            applied += 1
            closing_time.add(tick)
        elif kind == "query":
            reader = entry["reader"]
            require(type(reader) is int and 0 <= reader < len(demands) and reader not in reached,
                    "invalid or already terminal reader")
            demand = demands[reader]
            number = len(observed[reader]) + 1
            require(not required_offers and active is None and applied == len(queue) == entry["frontier"]
                    and number == entry["attempt"] <= 8 and demand["arrival"] <= tick < demand["deadline"],
                    "query started with invalid attempt state")
            attempt = attempts[reader][number - 1]
            remaining = {key: demand["caps"][key] - totals[reader][key] for key in totals[reader]}
            require(attempt["snapshot"] == applied and attempt["number"] == number
                    and attempt["query_at"] == tick and attempt["remaining_before"] == remaining,
                    "incorrect snapshot or remaining caps")
            used, sha = check_costs(demand, remaining, attempt, snapshot, overrides)
            for key, amount in used.items():
                require(type(amount) is int and 0 <= amount <= remaining[key], "resource cap exceeded")
                totals[reader][key] += amount
            active = reader, number, tick, sha
        elif kind == "encoding":
            reader, number, start, sha = active
            require(sha is not None and encoding_at is None and entry["reader"] == reader
                    and entry["attempt"] == number and tick == start + 3, "invalid encoding handoff")
            encoding_at = tick
            trigger = dict(request=demands[reader]["id"], attempt=number)
            required_offers = {event for event, (_, hook) in planned.items() if hook == trigger}
        elif kind == "check":
            reader, number, start, sha = active
            demand = demands[reader]
            require(not required_offers and entry["reader"] == reader and entry["attempt"] == number and
                    tick == start + (4 if sha else 2) and bool(encoding_at) == bool(sha), "invalid check time")
            attempt = attempts[reader][number - 1]
            reason = ("deadline" if tick >= demand["deadline"] else attempt["decision"] if not sha else
                      "stale_frontier" if len(queue) != applied else "certified")
            require(attempt["check_at"] == tick and attempt["encoded"] is bool(sha)
                    and attempt["applied"] == applied and attempt["accepted"] == len(queue)
                    and attempt["result"] == reason, "strict publication check differs from history")
            observed[reader].append((reason, tick, applied, sha))
            if reason != "stale_frontier":
                reached.add(reader)
            closing_time.add(tick)
            active, encoding_at = None, None
        else:
            raise ValueError("invalid history event")
        time = tick
    require(active is None and not required_offers and offered is None, "incomplete attempt or event")
    require(all(len(a) == len(b) for a, b in zip(attempts, observed)), "missing attempt checks")
    for reader, (terminal, demand, trace) in enumerate(zip(data["terminals"], demands, observed)):
        require(terminal["request"] == demand["id"] and terminal["offered_at"] == demand["arrival"]
                and terminal["deadline"] == demand["deadline"] and terminal["used"] == totals[reader]
                and terminal["attempts"] == len(trace), "invalid terminal demand or ledger")
        checked = terminal["checked_at"]
        reason = terminal["reason"]
        if trace and trace[-1][0] != "stale_frontier":
            outcome, sampled, frontier, sha = trace[-1]
            require((reason, checked, terminal["frontier"]) == (outcome, sampled, frontier),
                    "terminal differs from final attempt")
        elif reason == "retry_limit":
            require(len(trace) == 8 and trace[-1][1] <= checked < demand["deadline"], "invalid retry exhaustion")
        else:
            require(reason == "deadline" and checked >= demand["deadline"] and
                    (checked == demand["deadline"] or checked in closing_time)
                    and (not trace or checked >= trace[-1][1]), "invalid deadline terminal")
        require(terminal["served"] is (reason == "certified"), "invalid terminal publication status")
        if terminal["served"]:
            require(terminal["sha256"] == sha, "terminal hash differs from approved artifact")
            yield reader, terminal, attempts[reader][-1]
        else:
            require("file" not in terminal and "sha256" not in terminal, "miss references published bytes")


def audit(path):
    config, contents = read_bundle(path)
    initial, plan = load_plan(config)
    totals = dict(scenarios=len(plan), demands=0, published=0, missed=0)
    for i, (name, demands, events, logits) in enumerate(plan):
        data = read_json(contents.pop(f"scenario-{i}.json"))
        totals["demands"] += len(demands)
        for reader, terminal, attempt in replay(name, initial, demands, events, logits, data):
            filename = f"answer-{i}-{reader}.json"
            require(terminal["file"] == filename, "incorrect publication identity")
            wire = contents.pop(filename)
            selected = attempt["confirmation"]["selected"]
            require(wire == attempt["candidates"][selected]["wire"].encode() and
                    digest(wire) == terminal["sha256"], "published bytes differ from approved artifact")
            totals["published"] += 1
    require(not contents, "unexpected records in run")
    totals["missed"] = totals["demands"] - totals["published"]
    return totals
