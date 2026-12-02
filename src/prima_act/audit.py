"""Verify a sealed run without invoking the native scheduler or trusting its verdicts."""
from dataclasses import asdict
from pathlib import Path
from string import ascii_uppercase, digits

from ._vendor.runtime import greedy
from ._vendor.selector import Source, atomize, closure, graph_for, prompt
from .evidence import DIAGNOSTICS, FINALS, PROFILE, SERVICE, confirmation_setup, count, tokenizer
from .native import Usage
from .prefix_replay import DEPTHS, prefix_exit
from .request import DENSE, IDS, load_plan, probe_tail
from .wire import COST_UNITS, answer, digest, encode, read_json, require

_TRACE_END = object()


def read_bundle(path):
    path = Path(path)
    require((path / "manifest.json").is_file(), "unsealed run")
    manifest = read_json((path / "manifest.json").read_bytes())
    require(type(manifest["schema"]) is int and manifest["schema"] in (1, 2) and manifest["status"] == "complete"
            and manifest["kind"] == "deterministic_smoke_fixture"
            and manifest["publication"] == "release_fresh_strict"
            and manifest["clock"] == "simulated_fixture_ticks", "unsealed or unknown run")
    require(manifest["tokenizer"] == tokenizer()[1], "tokenizer pin differs")
    require(manifest.get("costs") == COST_UNITS, "incorrect declared cost units")
    files = manifest["files"]
    require(isinstance(files, dict) and "input.json" in files, "bundle is missing its sealed input")
    require({p.name for p in path.iterdir()} == {*files, "manifest.json"}, "incorrect bundle file set")
    contents = {}
    for name, sha256 in files.items():
        require(Path(name).name == name and name != "manifest.json", "invalid bundle file name")
        data = (path / name).read_bytes()
        require(digest(data) == sha256, f"checksum mismatch: {name}")
        contents[name] = data
    config = read_json(contents.pop("input.json"))
    require(manifest["fixture"] == config["fixture"], "fixture identity differs")
    return manifest["schema"], config, contents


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


def candidate_wires(demand, snapshot, attempt, ranked, schema):
    case = attempt["evidence"]
    question, cap = demand["question"], demand["caps"]["prompt_tokens"]
    sources = [Source(str(i), str(i), str(snapshot[i].revision), snapshot[i].text) for i in ranked[:3]]
    require(case["query"] == question and case["sources"] == [asdict(source) for source in sources],
            "evidence pool differs from captured ranking")
    atoms = atomize(sources)
    require(len(atoms) <= 16 and encode(case["atoms"]) == encode([asdict(atom) for atom in atoms]),
            "evidence atoms differ from captured source spans")
    spans = [
        dict(label=f"E{atom.key + 1}", source_id=source.source_id, version=source.version,
             sha256=snapshot[int(source.source_id)].sha256, start=atom.start, end=atom.end,
             text=source.text[atom.start:atom.end])
        for atom in atoms for source in [sources[atom.source]]
    ]
    tiers = [(key, match[2]) for key, span in enumerate(spans) if (match := SERVICE.fullmatch(span["text"]))]
    declared = [(key, parent) for key, span in enumerate(spans) if (match := PROFILE.fullmatch(span["text"]))
                for parent, tier in tiers if tier == match[1]]
    graph = graph_for(sources, atoms, declared)
    require(encode(case["graph"]) == encode({str(k): sorted(deps) for k, deps in graph.items()}),
            "evidence graph differs from fixture dependencies")
    scores = [10 ** (2 - atom.source) for atom in atoms]
    require(encode(case["scores"]) == encode(scores), "evidence utility differs from fixture ranking")
    base = count(prompt(question, []))
    incumbent = greedy(question, sources, atoms, graph, scores, cap, count, "closure")
    if schema == 2:
        require(encode(attempt["packing"]) == encode(dict(status=incumbent["status"], base_tokens=base, cap=cap)),
                "packing outcome differs from complete prompt budget")
        if base > cap:
            require(attempt["candidates"] == [], "base prompt overflow has candidates")
            return []
    expected = []
    wires = []
    key_sets = [incumbent["selected"], *(sorted(closure({atom.key}, graph)) for atom in atoms)]
    for index, keys in enumerate(key_sets):
        visible = [spans[k] for k in keys]
        cost = count(prompt(question, visible))
        value, citations = visible_join(question, visible, False)
        if index and (cost > cap or value == "UNKNOWN"):
            continue
        wire = answer(demand["id"], attempt["snapshot"], value, citations)
        if wire not in wires:
            wires.append(wire)
            # Schema 1 represents an unaffordable base as a synthetic empty candidate.
            expected.append(dict(keys=keys, tokens=0 if base > cap else cost, wire=wire.decode()))
    require(encode(attempt["candidates"]) == encode(expected), "candidates differ from complete rendered prompts")
    return wires


def confirmation_costs(demand, remaining, wires, report, schema):
    """Reconstruct the fixture's serialized operations and admissions from its task and observations."""
    proposals, setup = confirmation_setup(wires)
    texts = [wire.decode() for wire in wires]
    used = dict.fromkeys(Usage.keys, 0)
    observed = iter(report["observations"])
    reason = ""
    rejected = set()
    applications = []

    def spend(**cost):
        nonlocal reason
        for key, label in zip(Usage.keys, ("work", "actions", "verifiers", "primitives", "bytes")):
            if cost.get(key, 0) > remaining[key] - used[key]:
                reason = label
                return False
        for key, amount in cost.items():
            used[key] += amount
        return True

    def reserve(size):
        nonlocal reason
        if size > remaining["bytes"] - used["bytes"]:
            reason = "bytes_reservation"
            return False
        return True

    def check(candidate, final):
        suite = FINALS if final else DIAGNOSTICS
        n = len(suite)
        request = len(encode(dict(source=texts[candidate], tests=suite)))
        bound = 1 + 6 * n if final else max(64, 8 * n)
        if not reserve(request + bound) or not spend(work=1 + n, verifications=1, primitives=n):
            return None
        artifact = read_json(wires[candidate])
        citations = artifact["citations"]
        value, supporting = visible_join(demand["question"], citations, True)
        authoritative = value != "UNKNOWN" and value == artifact["answer"] and supporting == citations
        statuses = []
        for obligation in suite:
            passed = (len(citations) == 2 if obligation == "verbatim-citations" else
                      obligation == "canonical-identity" or authoritative)
            expected = dict(candidate=candidate, channel="final" if final else "diagnostic",
                            obligation=obligation, passed=passed)
            observation = next(observed, None)
            if observation is not None:
                key = observation["candidate"]
                require(type(key) is int and 0 <= key < len(wires), "invalid verifier candidate")
            require(observation is not None and encode(observation) == encode(expected),
                    "verifier operation differs from task and evidence")
            statuses.append(passed)
        require(spend(bytes=request + len(encode(statuses))), "verifier response exceeds reserved bytes")
        return all(statuses)

    def visit(parent, passed, depth):
        if passed and parent not in rejected:
            final = check(parent, True)
            if final is None:
                return None
            if final:
                return parent
            rejected.add(parent)
        if depth == 2:
            return None
        # Every fixture proposal targets the single public diagnostic, so its priority is stable.
        for child, proposal in enumerate(proposals, 1):
            if child == parent:
                continue
            action = dict(name=proposal["name"], target=proposal["target"], source=texts[child])
            request = len(encode(dict(proposal=action, source=texts[parent])))
            response = len(encode(texts[child]))
            if not reserve(request + response + 64) or not spend(work=2, applications=1, bytes=request + response):
                return None
            applications.append(dict(parent=parent, candidate=child, observation_index=used["primitives"]))
            diagnostic = check(child, False)
            if diagnostic is None:
                return None
            selected = visit(child, diagnostic, depth + 1)
            if selected is not None or reason:
                return selected
        return None

    selected = None
    if spend(bytes=len(setup)):
        passed = check(0, False)
        if passed is False and demand["recheck"]:
            passed = check(0, False)
        if passed is not None:
            selected = visit(0, passed, 0)
    require(next(observed, _TRACE_END) is _TRACE_END, "unexpected verifier operation")
    if schema == 2:
        require(encode(report["applied_proposals"]) == encode(applications), "paid proposal trace differs from search")
    require(encode(report["used"]) == encode(used) and type(report["setup_bytes"]) is int
            and report["setup_bytes"] == len(setup),
            "confirmation charges differ from serialized operations")
    require(report["approved"] is (selected is not None) and report["exhausted"] is bool(reason)
            and report["reason"] == reason and type(report["selected"]) is int
            and report["selected"] == (selected if selected is not None else 0),
            "confirmation verdict differs from verified operations")
    return used, selected, reason


def check_costs(demand, remaining, attempt, snapshot, overrides, schema):
    retrieval = attempt["retrieval"]
    batches = retrieval["batches"]
    probe = demand["policy"] == "probe68"
    if probe:
        require(schema == 2, "probe68 requires a schema 2 bundle")
        tail = tuple(IDS[position] for position in probe_tail(snapshot, demand["question"]))
        require(encode(retrieval["tail_ids"]) == encode(list(tail)), "incorrect lexical tail selection")
        scoring_order = IDS[:64] + tail
    else:
        scoring_order = IDS
    paid = []
    for batch in batches:
        start = len(paid)
        length = min(32, len(scoring_order) - start)
        require(length > 0 and type(batch["begin"]) is int and batch["begin"] == start
                and len(batch["pairs"]) == length,
                "invalid physical batch")
        for i, (corpus_id, logit) in enumerate(batch["pairs"], start):
            require(type(corpus_id) is int and corpus_id == scoring_order[i] and type(logit) in (int, float)
                    and logit == overrides.get(corpus_id, 1.0 + (corpus_id % 5) / 10),
                    "incorrect physical pair")
        paid.extend(batch["pairs"])
    ranking = [pair[0] for pair in sorted(paid, key=lambda pair: (-pair[1], pair[0]))[:10]]
    total = len(paid)
    require(type(retrieval["paid"]) is int and retrieval["paid"] == total <= remaining["pairs"]
            and encode(ranking) == encode(retrieval["ranking"]) and retrieval["pool_complete"] is (total == 100),
            "incorrect paid ranking")
    target = retrieval["target"]
    full100 = demand["policy"] == "full100"
    require(type(target) is int and target in ((68,) if probe else DEPTHS), "invalid retrieval target")
    if not probe:
        threshold = -1 if full100 else 0.30
        require(type(retrieval["threshold"]) in (int, float) and retrieval["threshold"] == threshold,
                "wrong declared policy")
        expected_target, expected_paid, incomplete = prefix_exit(
            DENSE, [logit for _, logit in paid], threshold, remaining["pairs"])
        require((target, total) == (expected_target, expected_paid) and retrieval["incomplete"] is incomplete,
                f"wrong PrefixRisk stage decision at depth {expected_paid}: "
                f"expected target {expected_target}, {expected_paid} paid pairs, incomplete={incomplete}")
    else:
        expected_paid = max(depth for depth in (0, 32, 64, 68) if depth <= remaining["pairs"])
        require(total == expected_paid and retrieval["incomplete"] is (expected_paid < 68),
                "incorrect Probe68 budget exit")
    used = dict.fromkeys(Usage.keys, 0) | {"pairs": total}
    if retrieval["incomplete"]:
        require(attempt["decision"] == ("probe_incomplete" if probe else "prefix_incomplete")
                and not {"confirmation", "packing", "candidates", "evidence", "artifact_sha256"} & attempt.keys(),
                "incorrect budget-incomplete exit")
        return used, None
    wires = candidate_wires(demand, snapshot, attempt, ranking, schema)
    if not wires:
        require(attempt["decision"] == "base_prompt_overflow" and "confirmation" not in attempt
                and "artifact_sha256" not in attempt, "overflow performed confirmation")
        return used, None
    charges, selected, denial = confirmation_costs(demand, remaining, wires, attempt["confirmation"], schema)
    decision = "approved" if selected is not None else "confirmation_budget" if denial else "proposal_exhaustion"
    selected_sha = None if selected is None else digest(wires[selected])
    require(attempt["decision"] == decision and attempt.get("artifact_sha256") == selected_sha,
            "attempt differs from confirmation result")
    used.update(charges)
    return used, selected_sha


def replay(name, initial, demands, events, logits, data, schema):
    require(data["name"] == name and len(data["attempts"]) == len(demands), "scenario mismatch")
    require(len(data["terminals"]) == len(demands) and len({t["request"] for t in data["terminals"]}) ==
            len(demands), "missing or duplicate terminal key")
    attempts = data["attempts"]
    counts = [0] * len(demands)
    totals = [dict.fromkeys(("pairs", *Usage.keys), 0) for _ in demands]
    snapshot = initial.copy()
    history = iter(data["history"])
    queue = []
    applied = time = next_reader = 0
    finished = {}
    overrides = {2: 12.0, 1: 11.0, 3: 10.0} | logits

    def event(kind, **fields):
        entry = next(history, None)
        require(entry is not None and encode(entry) == encode(dict(kind=kind, time=time, **fields)),
                f"scheduler expected {kind} at tick {time}")

    def offer(hook):
        for identity, record, trigger in events:
            if trigger == hook:
                event("offered", event=identity)
                queue.append((identity, record))
                event("accepted", event=identity, sequence=len(queue))

    def expire():
        for reader, demand in enumerate(demands):
            if reader not in finished and time >= demand["deadline"]:
                finished[reader] = "deadline", time, applied, None

    offer(None)
    while len(finished) < len(demands):
        expire()
        while len(finished) < len(demands) and applied < len(queue):
            identity, record = queue[applied]
            time += 1
            applied += 1
            event("applied", event=identity, sequence=applied)
            require(record.revision > snapshot[record.id].revision, "applied revision did not increase")
            snapshot[record.id] = record
            expire()
        if len(finished) == len(demands):
            break
        order = [(next_reader + offset) % len(demands) for offset in range(len(demands))]
        pending = [reader for reader in order if reader not in finished]
        reader = next((i for i in pending if demands[i]["arrival"] <= time), None)
        if reader is None:
            time = min(demands[i]["arrival"] for i in pending)
            continue
        next_reader = (reader + 1) % len(demands)
        demand = demands[reader]
        if counts[reader] == 8:
            finished[reader] = "retry_limit", time, applied, None
            continue
        number = counts[reader] + 1
        event("query", reader=reader, attempt=number, frontier=applied)
        require(number <= len(attempts[reader]), "scheduler attempt record missing")
        counts[reader] = number
        attempt = attempts[reader][number - 1]
        remaining = {key: demand["caps"][key] - totals[reader][key] for key in totals[reader]}
        require(encode([attempt["snapshot"], attempt["number"], attempt["query_at"], attempt["remaining_before"]])
                == encode([applied, number, time, remaining]),
                "incorrect snapshot or remaining caps")
        used, sha = check_costs(demand, remaining, attempt, snapshot, overrides, schema)
        for key, amount in used.items():
            require(type(amount) is int and 0 <= amount <= remaining[key], "resource cap exceeded")
            totals[reader][key] += amount
        time += 2
        if sha:
            time += 1
            event("encoding", reader=reader, attempt=number)
            offer((demand["id"], number))
            time += 1
        event("check", reader=reader, attempt=number)
        reason = ("deadline" if time >= demand["deadline"] else attempt["decision"] if not sha else
                  "stale_frontier" if len(queue) != applied else "certified")
        require(encode([attempt["check_at"], attempt["encoded"], attempt["applied"], attempt["accepted"],
                        attempt["result"]]) == encode([time, bool(sha), applied, len(queue), reason]),
                "strict publication check differs from history")
        if reason != "stale_frontier":
            finished[reader] = reason, time, applied, sha
        expire()
        if not sha:
            # Release Fresh idles once when an incomplete candidate skips encoding.
            time += 1

    require(next(history, _TRACE_END) is _TRACE_END and counts == [len(rows) for rows in attempts],
            "unexpected scheduler events or attempts")
    for reader, (terminal, demand) in enumerate(zip(data["terminals"], demands)):
        require(encode([terminal["request"], terminal["offered_at"], terminal["deadline"], terminal["used"],
                        terminal["attempts"]])
                == encode([demand["id"], demand["arrival"], demand["deadline"], totals[reader], counts[reader]]),
                "invalid terminal demand or ledger")
        reason, checked, frontier, sha = finished[reader]
        require(encode([terminal["reason"], terminal["checked_at"], terminal["frontier"]])
                == encode([reason, checked, frontier]),
                "terminal differs from scheduler outcome")
        require(terminal["served"] is (reason == "certified"), "invalid terminal publication status")
        if terminal["served"]:
            require(terminal["sha256"] == sha, "terminal hash differs from approved artifact")
            yield reader, terminal, attempts[reader][-1]
        else:
            require("file" not in terminal and "sha256" not in terminal, "miss references published bytes")


def audit(path):
    return audit_bundle(*read_bundle(path))


def audit_bundle(schema, config, contents):
    contents = contents.copy()
    initial, plan = load_plan(config)
    totals = dict(scenarios=len(plan), demands=0, published=0, missed=0, schema=schema,
                  verification="fixture_replay" if schema == 2 else "legacy_fixture_replay")
    for i, (name, demands, events, logits) in enumerate(plan):
        filename = f"scenario-{i}.json"
        require(filename in contents, f"bundle is missing scenario record: {filename}")
        data = read_json(contents.pop(filename))
        totals["demands"] += len(demands)
        for reader, terminal, attempt in replay(name, initial, demands, events, logits, data, schema):
            filename = f"answer-{i}-{reader}.json"
            require(terminal["file"] == filename, "incorrect publication identity")
            require(filename in contents, f"bundle is missing published answer: {filename}")
            wire = contents.pop(filename)
            selected = attempt["confirmation"]["selected"]
            require(wire == attempt["candidates"][selected]["wire"].encode() and
                    digest(wire) == terminal["sha256"], "published bytes differ from approved artifact")
            totals["published"] += 1
    require(not contents, "unexpected records in run")
    totals["missed"] = totals["demands"] - totals["published"]
    return totals
